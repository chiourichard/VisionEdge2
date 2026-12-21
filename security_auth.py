"""Local users, revocable server-side sessions and default-deny write permissions."""
import argparse
import getpass
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time
from urllib.parse import urlsplit
from security_common import Audit, Throttle, database


class Accounts:
    def __init__(self, root):
        self.root=Path(root); self.root.mkdir(parents=True,exist_ok=True)
        self.path=self.root/'accounts.sqlite3';self.audit=Audit(self.root)
        self.throttle=Throttle(10,300)
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY, salt TEXT, digest TEXT, role TEXT, enabled INTEGER);
              CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, name TEXT, csrf TEXT, created REAL, seen REAL);''')
        os.chmod(self.path,0o600)

    def db(self):
        return database(self.path,timeout=10)

    def user(self,name,password,role):
        import re
        if not re.fullmatch('[A-Za-z0-9_.-]{1,64}',name) or role not in ('admin','operator'):
            raise ValueError('Invalid username or role')
        if len(password)<14 or len(password)>256:
            raise ValueError('Password must contain 14–256 characters')
        salt=secrets.token_hex(16)
        digest=hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),600000).hex()
        with self.db() as db:
            db.execute('INSERT OR REPLACE INTO users VALUES(?,?,?,?,1)',(name,salt,digest,role))
            db.execute('DELETE FROM sessions WHERE name=?',(name,))
        self.audit.record('user_set','local-console','ok',user=name,role=role)

    def disable(self,name):
        with self.db() as db:
            db.execute('UPDATE users SET enabled=0 WHERE name=?',(name,))
            db.execute('DELETE FROM sessions WHERE name=?',(name,))
        self.audit.record('user_disabled','local-console','ok',user=name)

    def login(self,name,password,ip):
        if not self.throttle.allow('ip:'+ip) or not self.throttle.allow('user:'+name):
            return None,429
        with self.db() as db:
            row=db.execute('SELECT salt,digest,role,enabled FROM users WHERE name=?',(name,)).fetchone()
        salt=row[0] if row else '00'*16
        actual=hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),600000).hex()
        if not row or not row[3] or not hmac.compare_digest(actual,row[1]):
            self.audit.record('login',name,'denied',ip=ip)
            return None,401
        token=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(32);now=time.time()
        with self.db() as db:
            db.execute('DELETE FROM sessions WHERE created<? OR seen<?',(now-28800,now-1800))
            db.execute('INSERT INTO sessions VALUES(?,?,?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),name,csrf,now,now))
        self.audit.record('login',name,'ok',ip=ip)
        return dict(token=token,csrf=csrf,user=name,role=row[2]),200

    def session(self,token):
        if not token or len(token)>256:return None
        key=hashlib.sha256(token.encode()).hexdigest();now=time.time()
        with self.db() as db:
            row=db.execute('SELECT s.name,u.role,s.csrf,s.created,s.seen,u.enabled FROM sessions s JOIN users u ON u.name=s.name WHERE s.id=?',(key,)).fetchone()
            if not row or not row[5] or now-row[3]>28800 or now-row[4]>1800:
                db.execute('DELETE FROM sessions WHERE id=?',(key,));return None
            if now-row[4]>30:
                db.execute('UPDATE sessions SET seen=? WHERE id=?',(now,key))
        return dict(user=row[0],role=row[1],csrf=row[2])


OPERATOR_WRITES={
 '/api/edge/start','/api/edge/stop','/api/edge/restart','/api/edge/snapshot',
 '/api/edge/record/start','/api/edge/record/stop','/api/edge/inspection',
 '/api/edge/sop/reset','/api/edge/sop/finish','/api/edge/sop/ack',
 '/api/edge/packaging/cancel','/api/edge/packaging/ack'}


def register_security(app,folder):
    from flask import request,jsonify,g,redirect,send_from_directory
    accounts=Accounts(folder)
    allow_http=os.environ.get('VISIONEDGE_ALLOW_HTTP')=='1'
    # Only an explicitly configured loopback proxy may supply the scheme.
    proxy=os.environ.get('VISIONEDGE_TLS_PROXY')=='1'
    def secure():
        return request.is_secure or (proxy and request.remote_addr in ('127.0.0.1','::1') and request.headers.get('X-Forwarded-Proto')=='https')

    @app.before_request
    def security_gate():
        g.security_user=None
        if request.path.startswith('/static/') or request.path=='/login':return None
        if not allow_http and not secure():return jsonify(error='HTTPS required'),426
        if request.method in ('GET', 'HEAD') and request.path in (
            '/', '/edge', '/visionedge', '/api/edge/public-status', '/api/edge/public-frame.jpg',
        ):
            g.security_user = accounts.session(request.cookies.get('ve_session', ''))
            return None
        if request.path=='/auth/login':return None
        user=accounts.session(request.cookies.get('ve_session',''))
        if not user:
            if request.path.startswith(('/api/','/auth/')):return jsonify(error='請先登入',login_required=True),401
            return redirect('/login')
        g.security_user=user
        if request.method not in ('GET','HEAD','OPTIONS'):
            origin=request.headers.get('Origin')
            if origin and urlsplit(origin).netloc!=request.host:return jsonify(error='Invalid origin'),403
            if not hmac.compare_digest(request.headers.get('X-CSRF-Token',''),user['csrf']):
                return jsonify(error='Invalid CSRF token'),403
            if user['role']!='admin' and request.path not in OPERATOR_WRITES|{'/auth/logout'}:
                accounts.audit.record('permission_denied',user['user'],'denied',path=request.path)
                return jsonify(error='此操作需要管理員權限'),403

    @app.route('/login')
    def security_login_page():
        return send_from_directory('static','security_login.html')

    @app.route('/auth/login',methods=['POST'])
    def security_login():
        origin=request.headers.get('Origin')
        if (origin and urlsplit(origin).netloc!=request.host) or request.headers.get('X-VisionEdge-Login')!='1':
            return jsonify(error='Invalid login request'),403
        if not request.is_json or request.content_length is None or request.content_length>4096:return jsonify(error='Invalid request'),400
        data=request.get_json(silent=True) or {}
        if not isinstance(data,dict):return jsonify(error='Invalid request'),400
        name=str(data.get('username',''))[:64];password=str(data.get('password',''))
        if len(password)>256:return jsonify(error='Invalid credentials'),400
        result,status=accounts.login(name,password,request.remote_addr or '')
        if not result:return jsonify(error='登入失敗，或嘗試過於頻繁，請稍後再試'),status
        response=jsonify(user=result['user'],role=result['role'],csrf=result['csrf'])
        response.set_cookie('ve_session',result['token'],secure=not allow_http,httponly=True,samesite='Strict',max_age=28800,path='/')
        return response

    @app.route('/auth/me')
    def security_me():return jsonify(g.security_user)

    @app.route('/auth/logout',methods=['POST'])
    def security_logout():
        with accounts.db() as db:
            db.execute('DELETE FROM sessions WHERE id=?',(hashlib.sha256(request.cookies.get('ve_session','').encode()).hexdigest(),))
        accounts.audit.record('logout',g.security_user['user'],'ok')
        response=jsonify(ok=True);response.delete_cookie('ve_session',path='/');return response

    @app.after_request
    def security_headers(response):
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['X-Frame-Options']='SAMEORIGIN'
        response.headers['Referrer-Policy']='same-origin'
        response.headers['Content-Security-Policy']="frame-ancestors 'self'; object-src 'none'; base-uri 'self'"
        if secure():response.headers['Strict-Transport-Security']='max-age=31536000'
        if not request.path.startswith('/static/'):response.headers['Cache-Control']='no-store'
        if response.mimetype=='text/html' and not response.direct_passthrough and request.path!='/login' and getattr(g,'security_user',None):
            text=response.get_data(as_text=True)
            if '<head>' in text:response.set_data(text.replace('<head>','<head><script src="/static/security_session.js"></script>',1))
        # send_from_directory is a passthrough: HTML pages get the script at packaging time.
        user=getattr(g,'security_user',None)
        if user and request.method not in ('GET','HEAD','OPTIONS') and not request.path.startswith('/auth/'):
            payload=request.get_json(silent=True) if request.is_json else None
            fields=sorted(str(k)[:64] for k in payload)[:50] if isinstance(payload,dict) else []
            accounts.audit.record('api_write',user['user'],str(response.status_code),path=request.path,fields=fields)
        return response
    return accounts


def main():
    p=argparse.ArgumentParser();p.add_argument('--directory',default='runtime_data/security')
    sub=p.add_subparsers(dest='action',required=True)
    user=sub.add_parser('user');user.add_argument('name');user.add_argument('--role',choices=['admin','operator'],required=True)
    off=sub.add_parser('disable');off.add_argument('name')
    sub.add_parser('verify-audit')
    args=p.parse_args();store=Accounts(args.directory)
    if args.action=='user':
        first=getpass.getpass('Password (14+ characters): ')
        if first!=getpass.getpass('Repeat password: '):raise SystemExit('Passwords differ')
        store.user(args.name,first,args.role)
    elif args.action=='disable':store.disable(args.name)
    else:print(json.dumps(store.audit.verify()))

if __name__=='__main__':main()
