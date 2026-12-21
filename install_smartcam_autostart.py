"""Install from the SmartCam project using its existing Python interpreter."""
import configparser
import datetime
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys


def unit_text(root, python):
    for value in (str(root), str(python)):
        if not re.fullmatch(r'/[A-Za-z0-9_./-]+', value):
            raise ValueError('Use an absolute path without spaces or special characters: ' + value)
    return '''[Unit]
Description=VisionEdge SmartCam Web and Inspection
After=network.target cam-server.service
RequiresMountsFor={root}
StartLimitIntervalSec=120
StartLimitBurst=5

[Service]
Type=simple
User=root
WorkingDirectory={root}
ExecStart={python} -u {root}/visionedge_boot.py
Environment=PYTHONUNBUFFERED=1
Environment=PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
Restart=on-failure
RestartSec=10
# Let the parent finalize MP4 before systemd kills remaining encoder processes.
KillMode=mixed
TimeoutStopSec=60
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
'''.format(root=root, python=python)


def main():
    root = Path(__file__).resolve().parent
    if not sys.platform.startswith('linux') or os.geteuid() != 0:
        raise RuntimeError('Run on the OELinux camera as root with the existing VisionEdge Python.')
    if not Path('/run/systemd/system').exists():
        raise RuntimeError('systemd is not running on this device.')
    for name in ('visionedge_server.py', 'visionedge_boot.py', 'config/edge.ini'):
        if not (root / name).is_file():
            raise RuntimeError('Extract into the existing VisionEdge project; missing ' + name)
    for old in ('visionedge.service', 'live-flow-edge.service', 'visionedge-smartcam.service'):
        status = subprocess.run(['systemctl', 'is-active', old], stdout=subprocess.PIPE, text=True).stdout.strip()
        if status in ('active', 'activating', 'deactivating', 'reloading'):
            raise RuntimeError('First stop the existing service: systemctl stop ' + old)
    for old in ('live-flow-edge.service', 'visionedge-smartcam.service'):
        if subprocess.run(['systemctl', 'is-enabled', '--quiet', old]).returncode == 0:
            raise RuntimeError('Disable the old VisionEdge boot service first: systemctl disable ' + old)
    # Do not silently replace custom overrides or aliases.
    overrides = subprocess.check_output(['systemctl', 'show', 'visionedge.service',
                                        '-p', 'DropInPaths', '--value'], text=True).strip()
    if overrides:
        raise RuntimeError('Existing service overrides need review: ' + overrides)
    cp = configparser.ConfigParser()
    cp.read(root / 'config/edge.ini', encoding='utf-8-sig')
    host = cp.get('server', 'host', fallback='0.0.0.0')
    port = cp.getint('server', 'port', fallback=8080)
    with socket.socket(socket.AF_INET6 if ':' in host else socket.AF_INET) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
    text = unit_text(root, os.path.abspath(sys.executable))
    target = Path('/etc/systemd/system/visionedge.service')
    if target.is_symlink():
        raise RuntimeError('Existing visionedge.service is a symlink; review it before installing.')
    backup_dir = root / 'runtime_data' / ('autostart_backup_' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    backup_dir.mkdir(parents=True)
    if target.exists():
        shutil.copy2(target, backup_dir / 'visionedge.service')
    else:
        (backup_dir / 'NO_PREVIOUS_ETC_UNIT.txt').write_text('No previous /etc unit.\n')
    candidate = backup_dir / 'visionedge.service.new'
    candidate.write_text(text, encoding='utf-8')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding='utf-8')
    subprocess.run(['systemctl', 'daemon-reload'], check=True)
    subprocess.run(['systemctl', 'enable', 'visionedge.service'], check=True)
    subprocess.run(['systemctl', 'start', 'visionedge.service'], check=True)
    print('Installed and enabled visionedge.service. Backup:', backup_dir)
    print('Service start is not camera readiness; check Web preview and:')
    print('systemctl status visionedge.service --no-pager')
    print('journalctl -u visionedge.service -n 80 --no-pager')
    print('Camera auto_start:', cp.getboolean('edge', 'auto_start', fallback=True))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('FAIL:', exc, file=sys.stderr)
        sys.exit(1)
