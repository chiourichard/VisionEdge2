"""Scoped archive receiver. Run behind an IT-managed TLS reverse proxy."""
import argparse
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import threading
import time
from flask import Flask, request, jsonify, send_file, g
from archive_storage import atomic_receive, safe_relative
from security_common import Audit, Throttle, database


class TokenStore:
    def __init__(self,folder):
        self.folder=Path(folder);self.folder.mkdir(parents=True,exist_ok=True)
        self.path=self.folder/'tokens.sqlite3';self.audit=Audit(self.folder)
        with database(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS tokens(id TEXT PRIMARY KEY,digest TEXT,device TEXT,scope TEXT,quota INTEGER,enabled INTEGER,expires REAL)')
        os.chmod(self.path,0o600)

    def issue(self,device,scope='upload',quota=100*1024**3,days=90):
        if not re.fullmatch('[A-Za-z0-9_-]{1,64}',device):raise ValueError('Invalid device')
        if scope not in ('upload','read'):raise ValueError('Invalid scope')
        if quota<=0 or not 1<=days<=365:raise ValueError('Quota and expiry must be bounded')
        ident=secrets.token_hex(8);token=ident+'.'+secrets.token_urlsafe(32)
        with database(self.path) as db:
            # Quota is device-wide, including during token rotation.
            row=db.execute('SELECT quota FROM tokens WHERE device=? AND enabled=1 LIMIT 1',(device,)).fetchone()
            if row and row[0]!=quota:raise ValueError('Active tokens for a device must use the same quota')
            db.execute('INSERT INTO tokens VALUES(?,?,?,?,?,1,?)',(ident,hashlib.sha256(token.encode()).hexdigest(),device,scope,quota,time.time()+days*86400))
        self.audit.record('token_issued','local-console','ok',id=ident,device=device,scope=scope)
        return token

    def revoke(self,ident):
        with database(self.path) as db:db.execute('UPDATE tokens SET enabled=0 WHERE id=?',(ident,))
        self.audit.record('token_revoked','local-console','ok',id=ident)

    def validate(self,token):
        if len(token)>256 or '.' not in token:return None
        ident=token.split('.')[0]
        with database(self.path) as db:
            row=db.execute('SELECT digest,device,scope,quota,enabled,expires FROM tokens WHERE id=?',(ident,)).fetchone()
        if not row or not row[4] or row[5]<time.time() or not hmac.compare_digest(row[0],hashlib.sha256(token.encode()).hexdigest()):return None
        return dict(id=ident,device=row[1],scope=row[2],quota=row[3])


class PrefixedStream:
    def __init__(self,head,stream,deadline):self.head=io.BytesIO(head);self.stream=stream;self.deadline=deadline
    def read(self,n):
        if time.monotonic()>self.deadline:raise ValueError('Upload deadline exceeded')
        block=self.head.read(n)
        return block+self.stream.read(n-len(block)) if len(block)<n else block


def create_app(root,state,max_bytes=2*1024**3,min_free=5*1024**3,allow_http=False,proxy=False,mtls=False):
    app=Flask(__name__);app.config['MAX_CONTENT_LENGTH']=max_bytes
    root=Path(root).resolve();root.mkdir(parents=True,exist_ok=True)
    tokens=TokenStore(state);audit=tokens.audit
    ingress=Throttle(120,60);per_token=Throttle(60,60);lock=threading.Lock();active=threading.BoundedSemaphore(2)
    app.extensions['archive_tokens']=tokens

    @app.before_request
    def gate():
        if not allow_http:
            trusted_proxy=proxy and request.remote_addr in ('127.0.0.1','::1')
            if not request.is_secure and not (trusted_proxy and request.headers.get('X-Forwarded-Proto')=='https'):
                return jsonify(ok=False,error='HTTPS required'),426
            if mtls and not (trusted_proxy and request.headers.get('X-Client-Verified')=='SUCCESS'):
                return jsonify(ok=False,error='Client certificate required'),403
        if not ingress.allow(request.remote_addr or ''):return jsonify(ok=False,error='Rate limit'),429
        info=tokens.validate(request.headers.get('X-Storage-Token',''))
        if not info:
            audit.record('authentication','unknown','denied',ip=request.remote_addr)
            return jsonify(ok=False,error='Invalid token'),401
        if not per_token.allow(info['id']):return jsonify(ok=False,error='Rate limit'),429
        g.device_token=info

    @app.after_request
    def headers(response):
        response.headers['Cache-Control']='no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Content-Security-Policy']="default-src 'none'; frame-ancestors 'none'"
        if not allow_http:response.headers['Strict-Transport-Security']='max-age=31536000'
        return response

    def target_path():
        rel=str(safe_relative(request.args.get('path','')))
        parts=rel.split('/')
        if parts[0]!=g.device_token['device'] or len(parts)<2:raise PermissionError('Device scope mismatch')
        for part in parts:
            if re.fullmatch(r'(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?',part,re.I):raise ValueError('Reserved filename')
        dest=(root/rel).resolve()
        if root not in dest.parents:raise ValueError('Invalid path')
        suffix=dest.suffix.lower()
        if suffix not in ('.jpg','.mp4','.json') and parts[-1]!='_connection_test.txt':raise ValueError('File type not allowed')
        return rel,dest

    @app.route('/health')
    def health():return jsonify(ok=True,protocol=3,device=g.device_token['device'])

    @app.route('/archive/file',methods=['PUT','GET'])
    def file():
        info=g.device_token
        wanted='read' if request.method=='GET' else 'upload'
        if info['scope']!=wanted:
            audit.record('access',info['id'],'denied',scope=wanted)
            return jsonify(ok=False,error='Scope denied'),403
        try:relative,target=target_path()
        except PermissionError:return jsonify(ok=False,error='Device scope denied'),403
        except ValueError:return jsonify(ok=False,error='Invalid archive path or type'),400
        if request.method=='GET':
            if not target.is_file():return jsonify(ok=False,error='Not found'),404
            audit.record('download',info['id'],'ok',path=relative)
            return send_file(target,as_attachment=True,download_name=target.name)
        if not active.acquire(blocking=False):return jsonify(ok=False,error='Upload slots busy'),429
        try:
            size=request.content_length;checksum=request.headers.get('X-Content-SHA256','')
            if size is None or not 0<size<=max_bytes:return jsonify(ok=False,error='Invalid upload size'),413
            if not re.fullmatch('[a-f0-9]{64}',checksum):return jsonify(ok=False,error='SHA256 required'),400
            if target.suffix in ('.json','.txt') and size>1024**2:return jsonify(ok=False,error='Metadata too large'),413
            with lock:
                # Recheck after queuing: a token may have been revoked in the meantime.
                if not tokens.validate(request.headers.get('X-Storage-Token','')):return jsonify(ok=False,error='Revoked token'),401
                used=sum(p.stat().st_size for p in (root/info['device']).rglob('*') if p.is_file())
                additional=0 if target.exists() else size
                if used+additional>info['quota'] or shutil.disk_usage(root).free<size+min_free:
                    audit.record('upload',info['id'],'capacity_denied',path=relative,size=size)
                    return jsonify(ok=False,error='Archive quota or free-space reserve reached'),507
                head=request.stream.read(min(size,32))
                suffix=target.suffix.lower()
                if suffix=='.jpg' and not head.startswith(b'\xff\xd8\xff'):raise ValueError('Invalid JPEG')
                if suffix=='.mp4' and head[4:8]!=b'ftyp':raise ValueError('Invalid MP4')
                stream=PrefixedStream(head,request.stream,time.monotonic()+1800)
                if suffix in ('.json','.txt'):
                    content=stream.read(size)
                    if suffix=='.json':
                        obj=json.loads(content)
                        if not isinstance(obj,dict):raise ValueError('Metadata must be an object')
                    elif content!=b'VisionEdge archive write test\n':raise ValueError('Invalid connection test')
                    stream=io.BytesIO(content)
                result=atomic_receive(root,relative,stream,size,checksum)
            audit.record('upload',info['id'],'ok',path=relative,size=size,sha256=checksum)
            return jsonify(result)
        except (ValueError,OSError):
            audit.record('upload',info['id'],'failed',path=relative)
            return jsonify(ok=False,error='Upload validation or storage failed'),400
        finally:active.release()

    # There are deliberately no legacy upload, public files, or cleanup routes.
    return app


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--state',default='archive_security')
    sub=parser.add_subparsers(dest='command',required=True)
    issue=sub.add_parser('issue');issue.add_argument('--device',required=True);issue.add_argument('--scope',choices=['upload','read'],default='upload');issue.add_argument('--quota-gb',type=int,default=100);issue.add_argument('--days',type=int,default=90)
    revoke=sub.add_parser('revoke');revoke.add_argument('id')
    sub.add_parser('verify-audit')
    serve=sub.add_parser('serve');serve.add_argument('--root',required=True);serve.add_argument('--port',type=int,default=9000);serve.add_argument('--host',default='127.0.0.1');serve.add_argument('--allow-http',action='store_true');serve.add_argument('--tls-proxy',action='store_true');serve.add_argument('--require-mtls',action='store_true');serve.add_argument('--max-file-gb',type=int,default=2);serve.add_argument('--reserve-gb',type=int,default=5)
    args=parser.parse_args()
    if args.command=='issue':print(TokenStore(args.state).issue(args.device,args.scope,args.quota_gb*1024**3,args.days));return
    if args.command=='revoke':TokenStore(args.state).revoke(args.id);return
    if args.command=='verify-audit':print(json.dumps(TokenStore(args.state).audit.verify()));return
    if args.tls_proxy and args.host!='127.0.0.1':parser.error('TLS proxy mode must bind to 127.0.0.1')
    if not args.allow_http and not args.tls_proxy:parser.error('Use --tls-proxy, or explicitly enable --allow-http for approved isolated networks')
    if args.require_mtls and (not args.tls_proxy or args.allow_http):parser.error('mTLS requires TLS proxy and forbids allow-http')
    if not 1<=args.max_file_gb<=16 or args.reserve_gb<1:parser.error('Invalid capacity limits')
    try:from waitress import serve as run
    except ImportError:raise SystemExit('Install runtime: python -m pip install Flask waitress')
    app=create_app(args.root,args.state,args.max_file_gb*1024**3,args.reserve_gb*1024**3,args.allow_http,args.tls_proxy,args.require_mtls)
    run(app,host=args.host,port=args.port,threads=4,connection_limit=16,channel_timeout=60,max_request_body_size=args.max_file_gb*1024**3,max_request_header_size=16384,clear_untrusted_proxy_headers=False)

if __name__=='__main__':main()
