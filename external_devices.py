"""Machine-level external I/O settings and a read-only DI diagnostic."""
import ipaddress
import json
import os
import re
import tempfile
from pathlib import Path

from flask import jsonify, request
from workflow_zlan import Zlan6042Tcp

DEVICE_PATH = Path(__file__).resolve().parent / "config" / "zlan_device.json"

DEFAULTS = dict(host='', port=502, unit_id=1, start_di=1, pass_do=1,
                fail_do=2, pulse_ms=300, fail_seconds=0, invert=True)


def validate_device(data):
    if not isinstance(data, dict):
        raise ValueError('外部設備設定須為 JSON 物件')
    settings = {key: data.get(key, value) for key, value in DEFAULTS.items()}
    host = settings['host']
    if not isinstance(host, str) or not host.strip() or len(host) > 253:
        raise ValueError('請填寫 ZLAN IP 或主機名稱')
    host = host.strip()
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not all(re.fullmatch(r'[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?', label)
                   for label in host.split('.')):
            raise ValueError('ZLAN IP 或主機名稱格式無效')
    settings['host'] = host
    for key, low, high in (('port', 1, 65535), ('unit_id', 1, 247), ('start_di', 1, 3),
                           ('pass_do', 1, 4), ('fail_do', 1, 4), ('pulse_ms', 50, 2000)):
        if type(settings[key]) is not int or not low <= settings[key] <= high:
            raise ValueError(f'{key} 必須介於 {low} 與 {high}')
    duration = settings['fail_seconds']
    if type(duration) not in (int, float) or not (duration == 0 or .05 <= duration <= 60):
        raise ValueError('FAIL 秒數須為 0 或 0.05 至 60')
    if type(settings['invert']) is not bool or settings['pass_do'] == settings['fail_do']:
        raise ValueError('請檢查 DI 極性，PASS 與 FAIL 須使用不同 DO')
    return settings


def read_device(path):
    try:
        with Path(path).open(encoding='utf-8-sig') as stream:
            return validate_device(json.load(stream))
    except FileNotFoundError:
        return None


def save_device(path, data):
    settings = validate_device(data)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         delete=False) as stream:
            tmp = Path(stream.name)
            json.dump(settings, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return settings


def resolve_device(path, legacy):
    return read_device(path) or validate_device(legacy)


def make_client(settings):
    return Zlan6042Tcp(settings['host'], port=settings['port'], unit_id=settings['unit_id'],
                       invert_low_active=settings['invert'], retries=0)


def register_external_devices(app, edge, path):
    @app.get('/api/edge/external-devices/zlan')
    def read_zlan():
        try:
            config = read_device(path)
        except (ValueError, OSError) as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, configured=config is not None, config=config or DEFAULTS)

    @app.post('/api/edge/external-devices/zlan')
    def write_zlan():
        with edge.control_lock:
            if edge.status().get('running'):
                return jsonify(ok=False, error='請先停止相機，再修改外部設備設定'), 409
            try:
                config = save_device(path, request.get_json(silent=True))
            except (ValueError, OSError) as exc:
                return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, config=config)

    @app.post('/api/edge/external-devices/zlan/test')
    def test_zlan():
        with edge.control_lock:
            if edge.status().get('running'):
                worker = edge.workflow_io
                status = worker.status() if worker else None
                if not status or not status['connected']:
                    return jsonify(ok=False, error='目前沒有可用的 DI 讀值，請查看相機的外部 I/O 狀態'), 409
                return jsonify(ok=True, inputs=status['inputs'], from_active=True)
            client = None
            try:
                settings = read_device(path)
                if settings is None:
                    raise ValueError('請先儲存 ZLAN 設定')
                client = make_client(settings)
                bits = client.read_di1_3_raw()
                if len(bits) != 3:
                    raise ValueError('裝置未回傳三個 DI 狀態')
                return jsonify(ok=True, inputs=[bool(bit) != settings['invert'] for bit in bits])
            except Exception as exc:
                return jsonify(ok=False, error=str(exc)), 400
            finally:
                if client is not None:
                    client.close()
