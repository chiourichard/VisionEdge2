"""Durable background archive. Local evidence remains the source of truth."""
import contextlib
import queue
import datetime
import hashlib
import http.client
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import ssl
import subprocess
import threading
import time
import uuid
from urllib.parse import urlsplit, quote

from capture_archive import calendar_relative, media_snapshot
from security_common import private_write, protect_secret, reveal_secret

CHUNK = 1024 * 1024
DEFAULTS = dict(enabled=False, mode='http', device='Camera_01', http_url='', allow_plain_http=False, token='',
                smb_share='', username='', password='', domain='', smb_version='3.0',
                photos=True, recordings=True, evidence=True, snapshot_pass=True,
                snapshot_fail=True, snapshot_unknown=True, since=0,
                auto_policy='off', auto_format='both', auto_steps=False,
                auto_bypass=False, auto_every='10' )


def safe_relative(value):
    value = str(value)
    parts = value.split('/')
    if not parts or any(not p or p in ('.', '..') or
                        re.search(r'[\\:\x00-\x1f<>"|?*]', p) or p.endswith((' ', '.')) for p in parts):
        raise ValueError('Invalid archive path')
    return PurePosixPath(value)


def digest(stream):
    h = hashlib.sha256()
    size = 0
    while True:
        block = stream.read(CHUNK)
        if not block:
            break
        h.update(block)
        size += len(block)
    stream.seek(0)
    return size, h.hexdigest()


def atomic_receive(root, relative, stream, size, expected):
    """Publish only a complete, checksum-verified object; retry uses same key."""
    relative = safe_relative(relative)
    root = Path(root).resolve()
    target = root.joinpath(*relative.parts).resolve()
    if root not in target.parents:
        raise ValueError('Archive path escapes root')
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name('.' + target.name + '.' + uuid.uuid4().hex + '.part')
    h = hashlib.sha256()
    remaining = size
    try:
        with temp.open('xb') as out:
            while remaining:
                block = stream.read(min(CHUNK, remaining))
                if not block:
                    raise ValueError('Incomplete upload')
                remaining -= len(block)
                h.update(block)
                out.write(block)
            out.flush()
            os.fsync(out.fileno())
        if h.hexdigest() != expected:
            raise ValueError('SHA256 mismatch')
        with temp.open('rb') as verify:
            if digest(verify) != (size, expected):
                raise ValueError('Stored file verification failed')
        if target.exists():
            with target.open('rb') as existing:
                old_size, old_hash = digest(existing)
            if (old_size, old_hash) != (size, expected):
                raise ValueError('Archive name conflict; existing file preserved')
        else:
            os.replace(temp, target)
        return {'ok': True, 'size': size, 'sha256': expected}
    finally:
        temp.unlink(missing_ok=True)


class ArchiveManager:
    def __init__(self, base, start=True):
        self.base = Path(base).resolve()
        self.root = self.base / 'runtime_data' / 'archive'
        self.root.mkdir(parents=True, exist_ok=True)
        self.config_path = self.root / 'config.json'
        self.db_path = self.root / 'queue.sqlite3'
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.error = ''
        self.test_result = None
        self.test_requested = False
        self.cfg = dict(DEFAULTS)
        if self.config_path.exists():
            saved = json.loads(self.config_path.read_text(encoding='utf-8'))
            self.cfg.update(saved)
            if 'allow_plain_http' not in saved and saved.get('http_url','').startswith('http://'):
                self.cfg['allow_plain_http'] = os.environ.get('VISIONEDGE_ALLOW_HTTP') == '1'
        for secret in ('token', 'password'):
            external = os.environ.get('VISIONEDGE_ARCHIVE_' + secret.upper() + '_FILE')
            path = Path(external) if external else self.root / (secret + '.secret')
            if path.exists():
                self.cfg[secret] = reveal_secret(path.read_text(encoding='utf-8'))
            elif self.cfg[secret]:
                private_write(path, protect_secret(self.cfg[secret]).encode())
        if self.config_path.exists():
            private_write(self.config_path, json.dumps({k:v for k,v in self.cfg.items() if k not in ('token','password')}).encode())
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, source TEXT NOT NULL, relative TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER DEFAULT 0,
                next_try REAL DEFAULT 0, error TEXT DEFAULT '', created REAL,
                completed REAL, size INTEGER DEFAULT 0);
                CREATE INDEX IF NOT EXISTS jobs_by_source ON jobs(source);
                CREATE INDEX IF NOT EXISTS jobs_by_state ON jobs(state,next_try);
                CREATE TABLE IF NOT EXISTS auto_images(id TEXT PRIMARY KEY, jpeg BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS cursors(name TEXT PRIMARY KEY, value INTEGER);''')
            db.execute("UPDATE jobs SET state='pending' WHERE state='sending'")
        from auto_evidence import Automatic
        self.auto_error = ''
        self.automatic = Automatic(self)
        self.automatic.prepare(self.cfg)
        self._incoming = queue.Queue(maxsize=512)
        self._scan = None
        self._scan_due = 0
        self.thread = None
        if start:
            self.thread = threading.Thread(target=self.run, name='archive-worker', daemon=True)
            self.thread.start()

    @contextlib.contextmanager
    def db(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def public_config(self):
        with self.lock:
            c = dict(self.cfg)
        for key in ('password', 'token'):
            c[key + '_saved'] = bool(c.pop(key))
        return c

    def configure(self, data):
        with self.lock:
            cfg = dict(self.cfg)
            for key in DEFAULTS:
                if key in data and key != 'since':
                    if key in ('password', 'token') and data[key] == '':
                        continue
                    if isinstance(DEFAULTS[key], bool):
                        if not isinstance(data[key], bool):
                            raise ValueError('開關必須是布林值')
                        cfg[key] = data[key]
                    else:
                        cfg[key] = str(data[key]) if key in ('password', 'token') else str(data[key]).strip()
            if (cfg['auto_policy'] not in ('off','pass','fail','both','sample')
                    or cfg['auto_format'] not in ('raw','result','both')
                    or not re.fullmatch(r'[1-9][0-9]{0,3}', str(cfg['auto_every']))):
                raise ValueError('自動存圖設定無效')
            if cfg['mode'] not in ('http', 'smb'):
                raise ValueError('請選 HTTP 或 SMB')
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', cfg['device']):
                raise ValueError('相機資料夾限英文、數字、底線及連字號，最多 64 字')
            for key in ('username', 'password', 'domain'):
                if '\n' in cfg[key] or '\r' in cfg[key]:
                    raise ValueError('帳號、密碼與網域不可包含換行')
            cfg['http_url'] = cfg['http_url'].rstrip('/')
            plain = cfg['mode']=='http' and urlsplit(cfg['http_url']).scheme=='http'
            if not plain:
                cfg['allow_plain_http'] = False
            elif not cfg['allow_plain_http'] or (cfg['http_url'] != self.cfg['http_url'] and data.get('allow_plain_http') is not True):
                raise ValueError('使用 HTTP 前請勾選允許明文歸檔')
            allowed = os.environ.get('VISIONEDGE_ARCHIVE_HOSTS', '').split(',')
            if cfg['mode']=='http' and cfg['http_url'] and allowed != [''] and urlsplit(cfg['http_url']).hostname not in allowed:
                raise ValueError('接收服務不在系統允許的主機名單')
            cfg['smb_share'] = cfg['smb_share'].replace('\\', '/').rstrip('/')
            if cfg['enabled'] or cfg['http_url']:
                if cfg['mode'] == 'http':
                    url = urlsplit(cfg['http_url'])
                    if url.scheme not in ('http', 'https') or not url.hostname or url.username or url.query or url.fragment:
                        raise ValueError('請輸入有效的 HTTP(S) 接收服務網址，不含帳密或查詢參數')
            if cfg['mode'] == 'smb' and (cfg['enabled'] or cfg['smb_share']):
                if not re.fullmatch(r'//[^/\s]+/[^/\r\n]+', cfg['smb_share']):
                    raise ValueError('SMB 路徑需為 //伺服器/共享名稱；專用目錄由程式建立')
                if cfg['smb_version'] not in ('3.0', '3.1.1', '2.1'):
                    raise ValueError('SMB 版本需為 3.0、3.1.1 或 2.1')
            destination = ('mode', 'device', 'http_url', 'smb_share', 'smb_version')
            with self.db() as db:
                pending = db.execute("SELECT COUNT(*) FROM jobs WHERE state!='done'").fetchone()[0]
            if pending and any(cfg[k] != self.cfg[k] for k in destination):
                raise ValueError('尚有待傳資料，請先完成歸檔再更換目的地或相機資料夾')
            if cfg['enabled'] and not cfg['since']:
                cfg['since'] = time.time()
            for secret in ('token', 'password'):
                if cfg[secret] != self.cfg[secret] or not (self.root / (secret + '.secret')).exists():
                    external = os.environ.get('VISIONEDGE_ARCHIVE_' + secret.upper() + '_FILE')
                    if external:
                        if cfg[secret] != self.cfg[secret]:
                            raise ValueError('此憑證由系統管理，請由 IT 更新憑證檔後重新啟動')
                    else:
                        private_write(self.root / (secret + '.secret'), protect_secret(cfg[secret]).encode())
            self.automatic.prepare(cfg)
            temp = self.config_path.with_suffix('.tmp')
            with temp.open('w', encoding='utf-8') as f:
                os.chmod(temp, 0o600)
                json.dump({k:v for k,v in cfg.items() if k not in ('token','password')}, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, self.config_path)
            self.cfg = cfg
            self._scan = None
            self._scan_due = 0
        self.wake.set()
        return self.public_config()

    def enqueue(self, source, relative):
        key = hashlib.sha256(relative.encode()).hexdigest()
        with self.db() as db:
            # Existing media jobs retain their original destination after a naming upgrade.
            if 'file' in source and db.execute('SELECT 1 FROM jobs WHERE source=? LIMIT 1', (json.dumps(source),)).fetchone():
                return
            db.execute('INSERT OR IGNORE INTO jobs(id,source,relative,created) VALUES(?,?,?,?)',
                       (key, json.dumps(source), relative, time.time()))

    def notify_media(self, path):
        if not self.cfg.get('enabled'):
            return
        try:
            self._incoming.put_nowait(path)
        except queue.Full:
            self._scan_due = 0
        self.wake.set()

    def _files(self,cfg):
        for kind, suffix in (('photos','.jpg'),('recordings','.mp4')):
            if not cfg[kind]:
                continue
            folder = self.base / 'runtime_data' / 'edge' / kind
            if not folder.is_dir():
                continue
            with os.scandir(folder) as files:
                for entry in files:
                    yield Path(entry.path) if entry.name.endswith(suffix) else None

    def _add_file(self,db,cfg,path):
        kind=path.parent.name
        if kind not in ('photos','recordings') or not cfg[kind] or path.parent != self.base/'runtime_data'/'edge'/kind:
            return
        if path.suffix != ('.jpg' if kind=='photos' else '.mp4'):
            return
        source=json.dumps({'file':str(path)})
        if db.execute('SELECT 1 FROM jobs WHERE source=? LIMIT 1',(source,)).fetchone():
            return
        try:
            stamp=path.stat().st_mtime
        except FileNotFoundError:
            return
        if stamp<cfg['since']:
            return
        day=datetime.datetime.fromtimestamp(stamp).strftime('%Y-%m-%d')
        snapshot=media_snapshot(path)
        prefix=cfg['device']
        relative=calendar_relative(prefix,snapshot,snapshot['captured_at'],kind,path.name) if snapshot else None
        relative=relative or f'{prefix}/{day}/{kind}/{path.name}'
        db.execute('INSERT OR IGNORE INTO jobs(id,source,relative,created) VALUES(?,?,?,?)',
                   (hashlib.sha256(relative.encode()).hexdigest(),source,relative,time.time()))

    def _batch(self,cfg,files,limit=128):
        failure=None
        with self.db() as db:
            for _ in range(limit):
                try:
                    path=next(files)
                except StopIteration:
                    break
                if path:
                    try:
                        self._add_file(db,cfg,path)
                    except (OSError, ValueError, KeyError, TypeError) as exc:
                        # One broken metadata file must not roll back other files.
                        failure=exc
            else:
                if failure is None:
                    return True
        if failure is not None:
            raise failure
        return False

    def _new_files(self):
        while True:
            try:
                yield self._incoming.get_nowait()
            except queue.Empty:
                return

    def discover(self,cfg):
        files=self._files(cfg)
        while self._batch(cfg,files):
            pass
        self._evidence(cfg)

    def _evidence(self,cfg):
        prefix=cfg['device']
        if not cfg['evidence']:
            return
        for name, location, table in (
            ('inspection', 'runtime_data/inspection_history.sqlite3', 'attempts'),
            ('cycle', 'runtime_data/edge/packaging_history.sqlite3', 'events')):
            path = self.base / location
            if not path.exists():
                continue
            with self.db() as db:
                cursor = db.execute('SELECT value FROM cursors WHERE name=?', (name,)).fetchone()
            last = cursor[0] if cursor else 0
            with contextlib.closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)) as source:
                rows = source.execute(f'SELECT rowid,id,created,length(raw),length(result),metadata FROM {table} WHERE rowid>? ORDER BY rowid LIMIT 100', (last,)).fetchall()
            for rowid, event_id, created, raw_len, result_len, metadata_json in rows:
                if created >= cfg['since']:
                    day = datetime.datetime.fromtimestamp(created).strftime('%Y-%m-%d')
                    snapshot = json.loads(metadata_json or '{}')
                    keep_images = True
                    if table == 'attempts':
                        label = str(snapshot.get('verdict', '')).upper()
                        key = {'OK': 'snapshot_pass', 'PASS': 'snapshot_pass',
                               'NG': 'snapshot_fail', 'FAIL': 'snapshot_fail'}.get(label, 'snapshot_unknown')
                        keep_images = cfg.get(key, True)
                    for column, present, extension in (('raw', raw_len, 'jpg'), ('result', result_len, 'jpg'), ('metadata', True, 'json')):
                        if present and (keep_images or column == 'metadata'):
                            relative=calendar_relative(prefix,snapshot,created,event_id,f'{column}.{extension}', sequence=rowid)
                            self.enqueue({'db': str(path), 'table': table, 'id': event_id, 'column': column},
                                         relative or f'{prefix}/{day}/{name}/{event_id}/{column}.{extension}')
                with self.db() as db:
                    db.execute('INSERT OR REPLACE INTO cursors VALUES(?,?)', (name, rowid))

    @contextlib.contextmanager
    def source_stream(self, source):
        if 'automatic' in source:
            with self.db() as db:
                data = db.execute('SELECT jpeg FROM auto_images WHERE id=?', (source['automatic'],)).fetchone()[0]
            with io.BytesIO(data) as stream:
                yield stream
        elif 'file' in source:
            with open(source['file'], 'rb') as stream:
                yield stream
        else:
            with contextlib.closing(sqlite3.connect(Path(source['db']).as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
                if source['column'] == 'metadata':
                    label = 'verdict' if source['table'] == 'attempts' else 'kind'
                    row = db.execute(f"SELECT metadata,id,cycle_id,created,{label} FROM {source['table']} WHERE id=?", (source['id'],)).fetchone()
                    if row:
                        metadata = json.loads(row[0])
                        metadata['_archive'] = dict(source=source['table'], id=row[1], cycle_id=row[2], created=row[3], **{label: row[4]})
                        row = (json.dumps(metadata, ensure_ascii=False),)
                else:
                    row = db.execute(f"SELECT {source['column']} FROM {source['table']} WHERE id=?", (source['id'],)).fetchone()
            if row is None:
                raise FileNotFoundError('本機存證已不存在')
            value = row[0]
            with io.BytesIO(value.encode('utf-8') if isinstance(value, str) else value) as stream:
                yield stream

    def smb_root(self, cfg):
        share = cfg['smb_share']
        if os.name == 'nt':
            # Uses the Windows service account's existing SMB credentials.
            return Path(share.replace('/', '\\')) / 'VisionEdge_Archive'
        # Mounting is a system-administration action, not an HTTP-triggered root action.
        mount = Path(os.environ.get('VISIONEDGE_SMB_MOUNT', '/mnt/visionedge_archive'))
        if not mount.is_absolute() or not os.path.ismount(mount):
            raise RuntimeError('請由 IT 預先掛載 SMB，再設定 VISIONEDGE_SMB_MOUNT；程式不以 root 自行掛載')
        matches = []
        for line in Path('/proc/mounts').read_text().splitlines():
            fields=line.split()
            if len(fields)>=4 and Path(fields[1].replace('\\040',' ')).resolve()==mount.resolve():
                matches.append(fields)
        if not matches or matches[-1][2]!='cifs' or matches[-1][0].rstrip('/').lower()!=share.lower():
            raise RuntimeError('掛載來源與設定的 SMB 共享不符')
        if 'seal' not in matches[-1][3].split(','):
            raise RuntimeError('SMB 掛載需啟用 seal 加密')
        return mount / 'VisionEdge_Archive'

    def transfer(self, cfg, relative, stream):
        size, checksum = digest(stream)
        if cfg['mode'] == 'smb':
            return atomic_receive(self.smb_root(cfg), relative, stream, size, checksum)
        url = urlsplit(cfg['http_url'])
        if url.scheme not in ('http','https') or (url.scheme=='http' and cfg.get('allow_plain_http') is not True):
            raise RuntimeError('使用 HTTP 前請勾選允許明文歸檔')
        cls = http.client.HTTPSConnection if url.scheme == 'https' else http.client.HTTPConnection
        tls = {}
        if url.scheme=='https':
            context = ssl.create_default_context(cafile=os.environ.get('VISIONEDGE_ARCHIVE_CA') or None)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            cert = os.environ.get('VISIONEDGE_ARCHIVE_CLIENT_CERT')
            key = os.environ.get('VISIONEDGE_ARCHIVE_CLIENT_KEY')
            if cert or key:
                if not cert or not key: raise ValueError('mTLS requires both client certificate and key')
                context.load_cert_chain(cert,key)
            tls['context'] = context
        conn = cls(url.hostname, url.port, timeout=60, **tls)
        try:
            path = url.path.rstrip('/') + '/archive/file?path=' + quote(relative, safe='')
            conn.putrequest('PUT', path)
            conn.putheader('Content-Length', str(size))
            conn.putheader('Content-Type', 'application/octet-stream')
            conn.putheader('X-Storage-Token', cfg['token'])
            conn.putheader('X-Content-SHA256', checksum)
            conn.endheaders()
            while True:
                block = stream.read(CHUNK)
                if not block:
                    break
                conn.send(block)
            response = conn.getresponse()
            data = response.read(65536)
            if response.status != 200:
                raise RuntimeError(f'HTTP {response.status}：請確認新版接收服務、Token、容量與寫入權限')
            result = json.loads(data)
            if not result.get('ok') or result.get('sha256') != checksum or result.get('size') != size:
                raise RuntimeError('接收端未確認正確檔案大小與 SHA256')
            return result
        finally:
            conn.close()

    def process_one(self, cfg):
        with self.lock, self.db() as db:
            if not self.cfg['enabled'] or cfg != self.cfg:
                return False
            row = db.execute("SELECT * FROM jobs WHERE state='pending' AND next_try<=? ORDER BY created LIMIT 1", (time.time(),)).fetchone()
            if row is None:
                return False
            db.execute("UPDATE jobs SET state='sending' WHERE id=?", (row['id'],))
        try:
            with self.source_stream(json.loads(row['source'])) as stream:
                result = self.transfer(cfg, row['relative'], stream)
            with self.db() as db:
                if 'automatic' in json.loads(row['source']):
                    db.execute('DELETE FROM auto_images WHERE id=?', (row['id'],))
                db.execute("UPDATE jobs SET state='done',completed=?,size=?,error='' WHERE id=?", (time.time(), result['size'], row['id']))
        except Exception as exc:
            message = str(exc)
            for secret in (cfg['password'], cfg['token']):
                if secret:
                    message = message.replace(secret, '***')
            with self.db() as db:
                db.execute("UPDATE jobs SET state='pending',attempts=attempts+1,next_try=?,error=? WHERE id=?",
                           (time.time() + min(300, 2 ** min(row['attempts'] + 1, 8)), message[:300], row['id']))
        return True

    def status(self):
        with self.db() as db:
            counts = {r['state']: r['n'] for r in db.execute('SELECT state,count(*) n FROM jobs GROUP BY state')}
            errors = [dict(r) for r in db.execute("SELECT relative,error,attempts FROM jobs WHERE error!='' ORDER BY created LIMIT 5")]
            last = db.execute("SELECT MAX(completed) FROM jobs WHERE state='done'").fetchone()[0]
        return dict(config=self.public_config(), counts=counts, errors=errors, last_completed=last,
                    error=self.auto_error or self.error, test=self.test_result, worker_alive=bool(self.thread and self.thread.is_alive()))

    def retry(self):
        with self.db() as db:
            db.execute("UPDATE jobs SET next_try=0 WHERE state='pending'")
        self.wake.set()

    def deletion_blocked(self, path):
        path = Path(path).resolve()
        with self.lock:
            cfg = dict(self.cfg)
            # Also protect new files not yet discovered, including while paused.
            if not cfg['since'] or not path.exists():
                return False
            kind = path.parent.name
            if kind not in ('photos', 'recordings') or not cfg[kind] or path.suffix not in ('.jpg', '.mp4'):
                return False
            if path.stat().st_mtime < cfg['since']:
                return False
            with self.db() as db:
                rows = db.execute('SELECT state,source FROM jobs WHERE source=?',
                                  (json.dumps({'file':str(path)}),)).fetchall()
            for row in rows:
                if json.loads(row['source']).get('file') == str(path):
                    return row['state'] != 'done'
            return True

    def request_test(self):
        with self.lock:
            self.test_result = {'running': True}
            self.test_requested = True
        self.wake.set()

    def run(self):
        next_discovery = 0
        while not self.stop_event.is_set():
            with self.lock:
                cfg = dict(self.cfg)
                test = self.test_requested
                self.test_requested = False
            try:
                if test:
                    with io.BytesIO(b'VisionEdge archive write test\n') as stream:
                        self.transfer(cfg, cfg['device'] + '/_connection_test.txt', stream)
                    self.test_result = {'running': False, 'ok': True}
                if cfg['enabled']:
                    with self.lock:
                        cfg = dict(self.cfg)
                        if not cfg['enabled']:
                            continue
                        if not self._incoming.empty():
                            self._batch(cfg,self._new_files(),32)
                        now=time.monotonic()
                        if self._scan is None and now>=self._scan_due:
                            self._scan=self._files(cfg)
                            self._scan_due=now+60
                        if self._scan is not None and not self._batch(cfg,self._scan):
                            self._scan=None
                            self._scan_due=time.monotonic()+60
                        if now>=next_discovery:
                            self._evidence(cfg)
                            next_discovery=now+5
                    self.error = ''
                    if self.process_one(cfg):
                        continue
            except Exception as exc:
                message = str(exc)
                for secret in (cfg['password'], cfg['token']):
                    if secret:
                        message = message.replace(secret, '***')
                self.error = message[:300]
                if test:
                    self.test_result = {'running': False, 'ok': False, 'error': self.error}
            self.wake.wait(.25 if cfg['enabled'] and (self._scan is not None or not self._incoming.empty()) else 2)
            self.wake.clear()

    def close(self):
        self.automatic.close()
        self.stop_event.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=2)
        if self._scan is not None and not (self.thread and self.thread.is_alive()):
            self._scan.close()
            self._scan=None


def register_archive(app, manager):
    from flask import jsonify, request, g

    @app.route('/api/edge/archive', methods=['GET', 'POST'])
    def archive_config():
        if request.method == 'GET':
            status = manager.status()
            user = getattr(g, 'security_user', None)
            if user and user['role'] != 'admin':
                status['config'] = {k:status['config'][k] for k in ('enabled','mode','device')}
                status['errors'] = [{'error':'歸檔遇到問題，請聯絡管理員'}] if status['errors'] else []
                status['error'] = '請聯絡管理員查看詳細資訊' if status['error'] else ''
                status['test'] = None
            return jsonify(status)
        try:
            return jsonify(ok=True, config=manager.configure(request.get_json() or {}))
        except (ValueError, TypeError) as exc:
            return jsonify(ok=False, error=str(exc)), 400

    @app.route('/api/edge/archive/test', methods=['POST'])
    def archive_test():
        manager.request_test()
        return jsonify(ok=True, running=True), 202

    @app.route('/api/edge/archive/retry', methods=['POST'])
    def archive_retry():
        manager.retry()
        return jsonify(ok=True)
