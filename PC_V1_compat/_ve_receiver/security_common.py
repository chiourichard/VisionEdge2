"""Shared security primitives: bounded throttling, audit chain, private files."""
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import threading
import time


@contextmanager
def database(path, timeout=10):
    db=sqlite3.connect(path,timeout=timeout)
    try:
        with db:
            yield db
    finally:
        db.close()


def private_write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.' + secrets.token_hex(6) + '.tmp')
    try:
        with tmp.open('xb') as f:
            os.chmod(tmp, 0o600)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


class Audit:
    """HMAC chain detects edits; independent exported checkpoints detect rollback."""
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.path = self.folder / 'audit.sqlite3'
        keypath = self.folder / 'audit.key'
        if not keypath.exists():
            private_write(keypath, secrets.token_bytes(32))
        self.key = keypath.read_bytes()
        self.lock = threading.RLock()
        with database(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY, payload TEXT, previous TEXT, mac TEXT)')
        os.chmod(self.path, 0o600)

    def record(self, event, actor='', result='', **details):
        # Callers supply allowlisted metadata, never request bodies or credentials.
        payload = json.dumps(dict(time=time.time(), event=event, actor=actor, result=result, details=details), sort_keys=True, separators=(',', ':'), ensure_ascii=False)
        with self.lock, database(self.path, timeout=10) as db:
            db.execute('BEGIN IMMEDIATE')
            last = db.execute('SELECT seq,mac FROM audit ORDER BY seq DESC LIMIT 1').fetchone()
            seq, previous = (last[0]+1,last[1]) if last else (1,'0'*64)
            mac = hmac.new(self.key, (str(seq)+'\n'+previous+'\n'+payload).encode(), hashlib.sha256).hexdigest()
            db.execute('INSERT INTO audit VALUES(?,?,?,?)',(seq,payload,previous,mac))

    def verify(self):
        previous = '0'*64
        seq = 0
        with database(self.path) as db:
            for n,payload,prev,mac in db.execute('SELECT * FROM audit ORDER BY seq'):
                expected = hmac.new(self.key,(str(n)+'\n'+previous+'\n'+payload).encode(),hashlib.sha256).hexdigest()
                if n != seq+1 or prev != previous or not hmac.compare_digest(mac, expected):
                    raise ValueError('Audit chain verification failed')
                seq,previous = n,mac
        return dict(seq=seq, mac=previous)


class Throttle:
    def __init__(self, count=30, window=60, max_keys=4096):
        self.count,self.window,self.max_keys = count,window,max_keys
        self.items = {}
        self.lock = threading.Lock()

    def allow(self, key):
        now = time.monotonic()
        with self.lock:
            if len(self.items) >= self.max_keys:
                self.items = {k:v for k,v in self.items.items() if v[0]+self.window>now}
                if key not in self.items and len(self.items)>=self.max_keys:
                    return False
            start,n = self.items.get(key,(now,0))
            if now-start>=self.window:
                start,n=now,0
            self.items[key]=(start,n+1)
            return n<self.count


def protect_secret(value):
    """Windows DPAPI is bound to the service user; Linux relies on OS credentials."""
    if not value or os.name != 'nt':
        return value
    import ctypes, base64
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_char))]
    raw=value.encode(); buf=ctypes.create_string_buffer(raw)
    source=Blob(len(raw),ctypes.cast(buf,ctypes.POINTER(ctypes.c_char))); target=Blob()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(source),None,None,None,None,1,ctypes.byref(target)):
        raise OSError('DPAPI protection failed')
    try:
        return 'dpapi:'+base64.b64encode(ctypes.string_at(target.data,target.size)).decode()
    finally:
        ctypes.windll.kernel32.LocalFree(target.data)


def reveal_secret(value):
    if not value.startswith('dpapi:'):
        return value
    if os.name!='nt':
        raise ValueError('Windows protected credential cannot be used on Linux')
    import ctypes,base64
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_char))]
    raw=base64.b64decode(value[6:]);buf=ctypes.create_string_buffer(raw)
    source=Blob(len(raw),ctypes.cast(buf,ctypes.POINTER(ctypes.c_char))); target=Blob()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(source),None,None,None,None,1,ctypes.byref(target)):
        raise OSError('Cannot decrypt credential under this Windows user')
    try:
        return ctypes.string_at(target.data,target.size).decode()
    finally:
        ctypes.windll.kernel32.LocalFree(target.data)
