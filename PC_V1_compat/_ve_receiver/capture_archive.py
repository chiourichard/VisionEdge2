"""Immutable capture-time metadata; never consult the currently selected product on retry."""
import json
import os
from pathlib import Path
import time
from .station_archive import product_folder, archive_stem


def save_capture(folder, prefix, product, verdict='UNKNOWN', captured_at=None):
    product=dict(product or {})
    serial=product.get('serial') or ('id-'+str(product['id']) if product.get('id') else '')
    data=dict(product_serial=serial, product_name=product.get('name') or serial,
              captured_at=time.time() if captured_at is None else captured_at, verdict=verdict)
    path=Path(folder)/(prefix+'.archive.json')
    with path.open('x',encoding='utf-8') as stream:
        json.dump(data,stream,ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())


# Only finalized files are announced. Recovery scans cover crashes and queue overflow.
on_publish = None

def published(path):
    callback = on_publish
    if callback is not None:
        try:
            callback(Path(path))
        except Exception:
            # A notification must never turn a completed recording into a failure.
            pass


def media_snapshot(path):
    # Try exact stem, then successively shorter underscore-delimited session names.
    # Avoid listing the entire archive for every single file.
    prefix=path.stem
    while prefix:
        try:
            return json.loads(path.with_name(prefix+'.archive.json').read_text(encoding='utf-8'))
        except FileNotFoundError:
            prefix=prefix.rpartition('_')[0]
    return None


def calendar_relative(device, metadata, created, event, filename, sequence=0):
    import datetime
    serial=metadata.get('product_serial') or ('id-'+str(metadata['product_id']) if metadata.get('product_id') else '')
    if not serial:
        return None
    product=product_folder(metadata.get('product_name'),serial)
    label=str(metadata.get('verdict') or metadata.get('archive_verdict') or '').upper()
    verdict={'OK':'PASS','PASS':'PASS','NG':'FAIL','FAIL':'FAIL'}.get(label,'UNKNOWN')
    date=datetime.datetime.fromtimestamp(created).strftime('%Y/%m/%d')
    if Path(filename).suffix.lower() in ('.jpg', '.json'):
        import uuid
        category=Path(filename).stem
        is_evidence=filename in ('raw.jpg','result.jpg','metadata.json')
        identity=f'{device}/{event}' if is_evidence else f'{device}/{event}/{filename}'
        ident=uuid.uuid5(uuid.NAMESPACE_URL,identity).hex
        if not is_evidence:
            category='raw' if filename.startswith('raw_') else 'result' if filename.startswith('result_') else 'photo'
        stem=archive_stem(metadata.get('product_name') or serial,
                          datetime.datetime.fromtimestamp(created),verdict,sequence,ident)
        filename=f'{stem}_{category}{Path(filename).suffix.lower()}'
    return f'{device}/products/{product}/{date}/{verdict}/{event}/{filename}'
