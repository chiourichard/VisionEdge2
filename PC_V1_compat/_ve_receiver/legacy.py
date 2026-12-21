#!/usr/bin/env python3
"""
pc_storage_server_v1.py — TM-Inspect PC 端 HTTP 圖片接收服務
================================================================
用途：讓 AI Camera 不需要 Samba/CIFS/mount，也能把檢測圖片上傳到 PC/NAS。

Windows 範例：
  python pc_storage_server_v1.py --root D:\\AI_Camera_Logs --host 0.0.0.0 --port 9000

Linux 範例：
  python3 pc_storage_server_v1.py --root /data/AI_Camera_Logs --host 0.0.0.0 --port 9000

可選 token：
  python pc_storage_server_v1.py --root D:\\AI_Camera_Logs --token 123456
  AI Camera 前端 HTTP Token 也填 123456。

API:
  GET  /health
  GET  /status
  POST /test
  POST /upload
  POST /cleanup
  GET  /files/<relative-path>
"""

import argparse
import base64
import json
import mimetypes
import os
import posixpath
import re
import shutil
import sys
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, quote

ROOT = Path.cwd() / 'AI_Camera_Logs'
TOKEN = ''
BASE_URL = ''


def safe_component(s: str) -> str:
    s = str(s or '').strip().replace('\\', '/')
    parts = []
    for part in s.split('/'):
        part = part.strip()
        if not part or part in ('.', '..'):
            continue
        part = re.sub(r'[<>:"|?*\x00-\x1f]', '_', part)
        parts.append(part[:80])
    return '/'.join(parts)


def safe_filename(s: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(s or 'UNKNOWN'))
    return s[:120] or 'UNKNOWN'


def human_bytes(n: int) -> str:
    n = float(n or 0)
    units = ['B', 'KB', 'MB', 'GB', 'TB']
    i = 0
    while n >= 1024 and i < len(units) - 1:
        n /= 1024.0
        i += 1
    return f'{int(n)} {units[i]}' if i == 0 else f'{n:.1f} {units[i]}'


def folder_usage(root: Path) -> dict:
    total = 0
    files = 0
    dirs = 0
    errors = []
    if not root.exists():
        return {'bytes': 0, 'files': 0, 'dirs': 0, 'human': '0 B', 'errors': []}
    for dirpath, dirnames, filenames in os.walk(root):
        dirs += len(dirnames)
        for name in filenames:
            p = Path(dirpath) / name
            try:
                st = p.stat()
                total += st.st_size
                files += 1
            except Exception as e:
                if len(errors) < 5:
                    errors.append(f'{p}: {e}')
    return {'bytes': total, 'files': files, 'dirs': dirs, 'human': human_bytes(total), 'errors': errors}


def fs_usage(path: Path) -> dict:
    path.mkdir(parents=True, exist_ok=True)
    total, used, free = shutil.disk_usage(str(path))
    pct = (used / total * 100.0) if total else 0.0
    return {
        'total_bytes': int(total), 'free_bytes': int(free), 'used_bytes': int(used),
        'total_human': human_bytes(total), 'free_human': human_bytes(free), 'used_human': human_bytes(used),
        'used_percent': round(pct, 1),
    }


def public_file_url(handler, rel_path: str) -> str:
    base = BASE_URL.strip().rstrip('/')
    if not base:
        host = handler.headers.get('Host') or f'{handler.server.server_address[0]}:{handler.server.server_address[1]}'
        base = f'http://{host}'
    rel = quote(rel_path.replace('\\', '/'))
    return f'{base}/files/{rel}'


def cleanup_files(root: Path, retain_days: int = 0, max_gb: float = 0) -> dict:
    result = {'ok': True, 'root_path': str(root), 'deleted_files': 0, 'freed_bytes': 0, 'errors': []}
    if not root.exists():
        return result
    now = time.time()
    files = []
    for dirpath, _, names in os.walk(root):
        for name in names:
            p = Path(dirpath) / name
            try:
                st = p.stat()
                files.append((p, st.st_mtime, st.st_size))
            except Exception as e:
                result['errors'].append(str(e))

    def delete(p: Path, size: int) -> bool:
        try:
            p.unlink()
            result['deleted_files'] += 1
            result['freed_bytes'] += int(size)
            return True
        except Exception as e:
            result['errors'].append(f'{p}: {e}')
            return False

    if retain_days and retain_days > 0:
        cutoff = now - int(retain_days) * 86400
        keep = []
        for p, mtime, size in files:
            if mtime < cutoff:
                delete(p, size)
            else:
                keep.append((p, mtime, size))
        files = keep

    if max_gb and max_gb > 0:
        max_bytes = int(float(max_gb) * 1024 * 1024 * 1024)
        total = sum(size for _, _, size in files)
        if total > max_bytes:
            # 先刪 PASS，再刪 FAIL；同類別先刪最舊。
            files.sort(key=lambda x: (0 if '/PASS/' in x[0].as_posix() else 1, x[1]))
            for p, mtime, size in files:
                if total <= max_bytes:
                    break
                if delete(p, size):
                    total -= size
    # 清空資料夾
    for dirpath, dirnames, _ in os.walk(root, topdown=False):
        for name in dirnames:
            p = Path(dirpath) / name
            try:
                p.rmdir()
            except OSError:
                pass
    result['freed_human'] = human_bytes(result['freed_bytes'])
    return result


class Handler(BaseHTTPRequestHandler):
    server_version = 'TMStorageHTTP/1.0'

    def log_message(self, fmt, *args):
        sys.stderr.write('%s - - [%s] %s\n' % (self.client_address[0], self.log_date_time_string(), fmt % args))

    def _send_json(self, status: int, data: dict):
        raw = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Access-Control-Allow-Origin', '*')
        self.end_headers()
        self.wfile.write(raw)

    def _check_token(self) -> bool:
        if not TOKEN:
            return True
        got = self.headers.get('X-Storage-Token') or ''
        if got == TOKEN:
            return True
        self._send_json(401, {'ok': False, 'error': 'invalid token'})
        return False

    def _read_json(self) -> dict:
        length = int(self.headers.get('Content-Length') or '0')
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode('utf-8'))

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, X-Storage-Token')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.end_headers()

    def do_GET(self):
        if self.path.startswith('/health'):
            if not self._check_token():
                return
            ROOT.mkdir(parents=True, exist_ok=True)
            self._send_json(200, {'ok': True, 'message': 'HTTP storage ready', 'root_path': str(ROOT)})
            return
        if self.path.startswith('/status'):
            if not self._check_token():
                return
            ROOT.mkdir(parents=True, exist_ok=True)
            self._send_json(200, {'ok': True, 'root_path': str(ROOT), 'archive_usage': folder_usage(ROOT), 'fs_usage': fs_usage(ROOT)})
            return
        if self.path.startswith('/files/'):
            rel = unquote(self.path[len('/files/'):].split('?', 1)[0])
            rel = safe_component(rel)
            p = (ROOT / rel).resolve()
            if not str(p).startswith(str(ROOT.resolve())) or not p.exists() or not p.is_file():
                self._send_json(404, {'ok': False, 'error': 'file not found'})
                return
            ctype = mimetypes.guess_type(str(p))[0] or 'application/octet-stream'
            data = p.read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            self.wfile.write(data)
            return
        self._send_json(404, {'ok': False, 'error': 'not found'})

    def do_POST(self):
        if not self._check_token():
            return
        try:
            data = self._read_json()
            if self.path.startswith('/test'):
                subdir = safe_component(data.get('subdir') or '')
                folder = ROOT / subdir if subdir else ROOT
                folder.mkdir(parents=True, exist_ok=True)
                probe = folder / f'.tm_storage_test_{int(time.time())}.txt'
                probe.write_text('ok', encoding='utf-8')
                txt = probe.read_text(encoding='utf-8')
                probe.unlink(missing_ok=True)
                self._send_json(200, {'ok': txt == 'ok', 'root_path': str(folder)})
                return
            if self.path.startswith('/cleanup'):
                retain_days = int(data.get('retain_days') or 0)
                max_gb = float(data.get('max_gb') or 0)
                self._send_json(200, cleanup_files(ROOT, retain_days=retain_days, max_gb=max_gb))
                return
            if self.path.startswith('/upload'):
                subdir = safe_component(data.get('subdir') or '')
                serial = safe_filename(data.get('product_serial') or 'UNKNOWN')
                stamp = safe_filename(data.get('stamp') or 'UNKNOWN').upper()
                if stamp not in ('PASS', 'FAIL'):
                    stamp = 'UNKNOWN'
                seq = int(data.get('seq') or 0)
                ts_raw = str(data.get('timestamp') or datetime.now().isoformat(timespec='milliseconds'))
                try:
                    dt = datetime.fromisoformat(ts_raw.replace('Z', '+00:00'))
                except Exception:
                    dt = datetime.now()
                day = dt.strftime('%Y-%m-%d')
                ts = dt.strftime('%Y%m%d_%H%M%S_%f')[:-3]
                folder = ROOT / subdir / day / serial / stamp if subdir else ROOT / day / serial / stamp
                folder.mkdir(parents=True, exist_ok=True)
                raw_url = ''
                result_url = ''

                def save_b64(field: str, suffix: str) -> str:
                    b64 = data.get(field) or ''
                    if not b64:
                        return ''
                    if ',' in b64:
                        b64 = b64.split(',', 1)[1]
                    img = base64.b64decode(b64)
                    fname = f'{ts}_{serial}_{stamp}_{seq:08d}_{suffix}.jpg'
                    p = folder / fname
                    p.write_bytes(img)
                    rel = p.relative_to(ROOT).as_posix()
                    return public_file_url(self, rel)

                raw_url = save_b64('raw_jpeg_b64', 'raw')
                result_url = save_b64('result_jpeg_b64', 'result')
                self._send_json(200, {'ok': True, 'raw_url': raw_url, 'result_url': result_url, 'root_path': str(ROOT)})
                return
            self._send_json(404, {'ok': False, 'error': 'not found'})
        except Exception as e:
            self._send_json(500, {'ok': False, 'error': str(e)})


def main():
    global ROOT, TOKEN, BASE_URL
    ap = argparse.ArgumentParser()
    ap.add_argument('--root', default=os.environ.get('TM_STORAGE_ROOT', str(ROOT)), help='圖片保存根目錄')
    ap.add_argument('--host', default=os.environ.get('TM_STORAGE_HOST', '0.0.0.0'))
    ap.add_argument('--port', type=int, default=int(os.environ.get('TM_STORAGE_PORT', '9000')))
    ap.add_argument('--token', default=os.environ.get('TM_STORAGE_TOKEN', ''))
    ap.add_argument('--base-url', default=os.environ.get('TM_STORAGE_BASE_URL', ''), help='回傳給相機/前端使用的 URL，例如 http://PC_IP:9000')
    args = ap.parse_args()
    ROOT = Path(args.root).expanduser().resolve()
    TOKEN = args.token or ''
    BASE_URL = args.base_url or ''
    ROOT.mkdir(parents=True, exist_ok=True)
    print(f'[TM Storage] root={ROOT}')
    print(f'[TM Storage] listen=http://{args.host}:{args.port}')
    if TOKEN:
        print('[TM Storage] token=enabled')
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == '__main__':
    main()
