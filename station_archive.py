"""Shared tm_app archive naming for camera-local/SMB and HTTP receiver."""
from datetime import datetime
from pathlib import Path
import re
import uuid

LAYOUTS = ('product_calendar',)


def station_name(value):
    name = str(value or '').strip()
    if not name or name in ('.', '..') or re.search(r'[\\/<>:"|?*\x00-\x1f]', name) or name.endswith('.'):
        raise ValueError('站點資料夾不可空白或包含 / \\ : * ? 等路徑符號')
    if re.fullmatch(r'(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', name, re.I):
        raise ValueError('站點名稱不可使用 Windows 保留名稱')
    return name


def image_location(root, layout, serial, stamp, seq, when=None, capture_id=None, product_name=None):
    if layout not in LAYOUTS:
        raise ValueError('不支援的存圖目錄規則')
    when = when or datetime.now()
    serial = station_name(serial)
    if len(serial) > 100:
        raise ValueError('Product identifier exceeds 100 characters')
    if stamp not in ('PASS', 'FAIL'):
        raise ValueError('Result must be PASS or FAIL')
    folder = Path(root) / serial / when.strftime('%Y') / when.strftime('%m') / when.strftime('%d') / stamp
    if Path(root).resolve() not in folder.resolve().parents:
        raise ValueError('Archive path escapes configured root')
    ident = capture_id or uuid.uuid4().hex
    if not re.fullmatch('[a-f0-9]{32}', ident):
        raise ValueError('Invalid capture ID')
    stem = archive_stem(product_name or serial, when, stamp, seq, ident)
    return folder, stem


def archive_stem(name, when, stamp, seq, ident):
    """Shared filename contract; original product label comes from the capture."""
    if stamp not in ('PASS', 'FAIL', 'UNKNOWN'):
        raise ValueError('Invalid result')
    if not re.fullmatch('[a-f0-9]{32}', ident) or int(seq) < 0:
        raise ValueError('Invalid capture identifier or sequence')
    name = product_folder(name, name)
    return f'{name}_{when.strftime("%Y%m%d_%H%M%S_%f")}_{stamp}_{int(seq):08d}_{ident}'


def is_pass_image(path):
    path = Path(path)
    return 'PASS' in path.parts or bool(re.match(r'^\d{8}_\d{6}_\d{6}_PASS_\d+_[a-f0-9]{32}_(raw|result)\.jpg$', path.name))


def product_folder(name, serial):
    """Capture-time display name plus stable serial; safe and collision resistant."""
    import hashlib
    serial = str(serial or '').strip()
    if not serial:
        raise ValueError('Capture product serial is required')
    name = str(name or serial).strip()
    original = name if name == serial else f'{name} [{serial}]'
    cleaned = re.sub(r'[\\/<>:"|?*\x00-\x1f]', '_', original).rstrip(' .')
    try:
        station_name(cleaned)
    except ValueError:
        cleaned = 'Product_' + cleaned
    if cleaned != original or len(cleaned) > 90:
        cleaned = cleaned[:70] + '_' + hashlib.sha256(original.encode()).hexdigest()[:16]
    return station_name(cleaned)
