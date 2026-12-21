"""Verified database snapshots and audit checkpoints; no deletion or live restore."""
import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import uuid
from security_common import Audit, database, private_write


def snapshot(source,output):
    source=Path(source).resolve();output=Path(output).resolve()
    if output==source or source in output.parents:raise ValueError('Backup directory must be outside the source installation')
    destination=output/('visionedge-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8])
    destination.mkdir(parents=True)
    manifest={}
    # Deliberately exclude passwords, token registries, session databases and secret keys.
    locations=['db/inspection.db','runtime_data/inspection_history.sqlite3','runtime_data/edge/packaging_history.sqlite3']
    for relative in locations:
        path=source/relative
        if not path.exists():continue
        target=destination/relative;target.parent.mkdir(parents=True,exist_ok=True)
        with database(path) as src, database(target) as dst:src.backup(dst)
        with database(target) as db:
            if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('Backup integrity check failed')
        h=hashlib.sha256()
        with target.open('rb') as stream:
            for data in iter(lambda:stream.read(1024**2),b''):h.update(data)
        manifest[relative]={'size':target.stat().st_size,'sha256':h.hexdigest()}
    private_write(destination/'manifest.json',json.dumps(manifest,indent=2).encode())
    return destination


def verify(folder):
    folder=Path(folder).resolve();manifest=json.loads((folder/'manifest.json').read_text())
    for relative,expected in manifest.items():
        path=(folder/relative).resolve()
        if folder not in path.parents:raise ValueError('Invalid backup path')
        h=hashlib.sha256()
        with path.open('rb') as stream:
            for data in iter(lambda:stream.read(1024**2),b''):h.update(data)
        if path.stat().st_size!=expected['size'] or h.hexdigest()!=expected['sha256']:raise ValueError('Backup checksum mismatch')
        with database(path) as db:
            if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('Invalid database')
    return len(manifest)


def main():
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='command',required=True)
    backup=sub.add_parser('backup');backup.add_argument('--source',required=True);backup.add_argument('--output',required=True)
    check=sub.add_parser('verify-backup');check.add_argument('folder')
    audit=sub.add_parser('audit-checkpoint');audit.add_argument('--state',required=True);audit.add_argument('--output',required=True)
    args=p.parse_args()
    if args.command=='backup':print(snapshot(args.source,args.output))
    elif args.command=='verify-backup':print('Verified databases:',verify(args.folder))
    else:
        state=Path(args.state)
        if not (state/'audit.sqlite3').is_file() or not (state/'audit.key').is_file():raise SystemExit('Audit state missing')
        head=Audit(state).verify();head['exported_at']=time.time()
        target=Path(args.output)/('audit-'+str(time.time_ns())+'.json')
        private_write(target,json.dumps(head).encode());print(target)

if __name__=='__main__':main()
