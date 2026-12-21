#!/usr/bin/env python3
"""Streaming archive receiver; retains v1 tm_app image API compatibility."""
import argparse
import hmac
import os
from pathlib import Path
import re
import ssl
import threading
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs

HERE = Path(__file__).resolve().parent
if (HERE / 'pc_storage_server_v1.py').is_file():
    import pc_storage_server_v1 as legacy
elif (HERE / '_ve_receiver').is_dir():
    from _ve_receiver import legacy
else:
    raise SystemExit('Missing pc_storage_server_v1.py')
if not hasattr(legacy, 'Handler'):
    raise SystemExit('This receiver uses a different service. Keep using its original launcher.')
if (HERE / '_ve_receiver').is_dir():
    from _ve_receiver.archive_storage import atomic_receive
    from _ve_receiver.security_common import private_write, protect_secret, reveal_secret
else:
    from archive_storage import atomic_receive
    from security_common import private_write, protect_secret, reveal_secret

PUBLISH_LOCK = threading.Lock()
MAX_BYTES = 16 * 1024 ** 3


class Handler(legacy.Handler):
    def _check_token(self):
        if not legacy.TOKEN and getattr(self.server, 'v1_anonymous', False):
            return True
        got = self.headers.get('X-Storage-Token', '')
        if legacy.TOKEN and hmac.compare_digest(got.encode(), legacy.TOKEN.encode()):
            return True
        self._send_json(401, {'ok': False, 'error': 'invalid token'})
        return False

    def do_POST(self):
        # The old cleanup endpoint can remove every file under a shared root.
        if self.path.startswith('/cleanup') and getattr(self.server, 'v1_anonymous', False):
            self.close_connection = True
            self._send_json(403, {'ok': False, 'error': 'Anonymous cleanup disabled'})
            return
        super().do_POST()

    def do_PUT(self):
        self.connection.settimeout(60)
        self.close_connection = True
        if not self._check_token():
            return
        url = urlsplit(self.path)
        if url.path != '/archive/file':
            self._send_json(404, {'ok': False, 'error': 'not found'})
            return
        try:
            relative = parse_qs(url.query).get('path', [''])[0]
            if getattr(self.server, 'v1_anonymous', False):
                path = Path(relative)
                if len(path.parts) < 2 or (path.suffix.lower() not in ('.jpg', '.mp4', '.json')
                                           and path.name != '_connection_test.txt'):
                    raise ValueError('Unsupported archive file')
            size = int(self.headers.get('Content-Length', '-1'))
            checksum = self.headers.get('X-Content-SHA256', '')
            if not 0 <= size <= MAX_BYTES or not re.fullmatch('[a-f0-9]{64}', checksum):
                raise ValueError('Invalid size or SHA256')
            if self.headers.get('Transfer-Encoding'):
                raise ValueError('Content-Length required')
            # Serialize publication so duplicate requests cannot race on a key.
            with PUBLISH_LOCK:
                result = atomic_receive(legacy.ROOT, relative, self.rfile, size, checksum)
            self._send_json(200, result)
        except (ValueError, OSError) as exc:
            self._send_json(400, {'ok': False, 'error': str(exc)})


SETTINGS = Path(__file__).resolve().with_name('storage_config.ini')


def options():
    import configparser
    import getpass
    import io
    import sys

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--v1-compat', action='store_true',
                   help='Use V1 defaults and allow anonymous storage only when no Token is configured')
    p.add_argument('--root', help='Dedicated archive directory, local or UNC')
    p.add_argument('--host')
    p.add_argument('--port', type=int)
    p.add_argument('--token')
    p.add_argument('--base-url')
    p.add_argument('--cert')
    p.add_argument('--key')
    args = p.parse_args()
    ini = configparser.ConfigParser(interpolation=None)
    if SETTINGS.exists():
        try:
            with SETTINGS.open(encoding='utf-8-sig') as f:
                ini.read_file(f)
            if not ini.has_section('storage'):
                p.error('storage_config.ini needs a [storage] section')
        except (configparser.Error, UnicodeError):
            p.error('Invalid storage_config.ini. Check UTF-8 encoding and [storage] settings.')
    else:
        ini.add_section('storage')
    cfg = ini['storage']
    interactive = sys.stdin.isatty()
    save = False
    for name, default in dict(root='', host='0.0.0.0', port='9000', base_url='', cert='', key='').items():
        if getattr(args, name) is None:
            env = os.environ.get('TM_STORAGE_' + name.upper()) if name not in ('cert','key') else None
            setattr(args, name, env if env is not None else cfg.get(name, default))
    try:
        args.port = int(args.port)
    except ValueError:
        p.error('Invalid port')
    if not 0 <= args.port <= 65535 or not args.host.strip():
        p.error('Invalid host or port')
    if bool(args.cert) != bool(args.key):
        p.error('--cert and --key must be supplied together')
    if args.v1_compat and not args.root:
        args.root = str(Path.cwd() / 'AI_Camera_Logs')
    if not args.root:
        if not interactive:
            p.error('Set root in storage_config.ini, TM_STORAGE_ROOT or --root')
        folder = SETTINGS.parent / 'AI_Camera_Logs'
        if not folder.exists() and os.name == 'nt' and Path('D:/').is_dir():
            folder = Path('D:/AI_Camera_Logs')
        raw = input(f'儲存目錄（Enter 使用 {folder}）> ').strip().strip('"')
        args.root = str(Path(raw or folder).expanduser().resolve())
        cfg['root'] = args.root
        save = True
    if args.token is None or (args.v1_compat and args.token == ''):
        args.token = os.environ.get('TM_STORAGE_TOKEN') or None
    supplied_token = args.token is not None
    if args.token is None:
        args.token = cfg.get('token', '')
        if not args.token and cfg.get('protected_token'):
            try:
                args.token = reveal_secret(cfg['protected_token'])
            except (ValueError, OSError):
                p.error('Cannot read saved token. Use the original Windows account or set TM_STORAGE_TOKEN.')
    if args.v1_compat and not args.token:
        if 'protected_token' in cfg or (SETTINGS.exists() and 'token' not in cfg):
            p.error('Missing Token for an existing V2 config. Supply the original Token.')
        return args
    if not args.token:
        if not interactive or supplied_token:
            p.error('Set a non-empty Token in storage_config.ini, TM_STORAGE_TOKEN or --token')
        args.token = getpass.getpass('請輸入相機使用的 Token（輸入時不顯示）> ')
        if not args.token or args.token != getpass.getpass('再次輸入相同 Token > '):
            p.error('Token is empty or does not match')
        cfg['protected_token' if os.name == 'nt' else 'token'] = protect_secret(args.token)
        save = True
    if any(ch in args.token for ch in '\r\n') or not args.token.strip():
        p.error('Invalid Token')
    if save:
        for name, value in [('host','0.0.0.0'),('port','9000'),('base_url','')]:
            cfg.setdefault(name, value)
        buf = io.StringIO()
        ini.write(buf)
        private_write(SETTINGS, buf.getvalue().encode('utf-8'))
        print('設定已保存於', SETTINGS)
    return args


def main():
    args = options()
    legacy.ROOT = Path(args.root).expanduser().resolve()
    legacy.ROOT.mkdir(parents=True, exist_ok=True)
    legacy.TOKEN = args.token
    legacy.BASE_URL = args.base_url
    if os.name == 'nt' and 'statvfs' in legacy.fs_usage.__code__.co_names:
        # Some standalone V1 releases used a Unix-only disk query for /status.
        import shutil
        def windows_usage(path):
            total, used, free = shutil.disk_usage(path)
            return dict(total_bytes=total, used_bytes=used, free_bytes=free,
                        total_human=legacy.human_bytes(total), used_human=legacy.human_bytes(used),
                        free_human=legacy.human_bytes(free), used_percent=round(100*used/total, 1) if total else 0)
        legacy.fs_usage = windows_usage
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.v1_anonymous = args.v1_compat and not args.token
    if args.cert:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(args.cert, args.key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
    print(f'Archive root: {legacy.ROOT}')
    auth = 'token enabled' if args.token else 'V1 NO TOKEN - isolated network only; remote cleanup disabled'
    print(f'Listening: {"https" if args.cert else "http"}://{args.host}:{server.server_port}; {auth}')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
