"""Capture at accepted output boundaries. No encoding, disk or network in inference."""
import os
import sys
import json
import queue
import shutil
import threading
import time
import uuid

import cv2
from capture_archive import calendar_relative


class Automatic:
    def __init__(self, archive):
        self.archive = archive
        self.queue = queue.Queue(5)
        self.key = self.sample_key = None
        self.done = self.count = 0
        self.thread = None
        self.closed = False
        self.buffer = []
        self.last_valid = None

    def prepare(self, cfg):
        if cfg['enabled'] and cfg['auto_policy'] != 'off' and self.thread is None:
            worker = threading.Thread(target=self.run, name='auto-jpeg', daemon=True)
            worker.start()
            self.thread = worker

    def capture(self, rt, frame, result, final):
        cfg = self.archive.cfg
        policy = cfg['auto_policy']
        if self.closed or not cfg['enabled'] or policy == 'off':
            return
        trigger = rt.trigger_io
        vis, passed, _, rules, sop = result
        sop = sop or {}
        key = (id(trigger), getattr(trigger, 'sequence', None), getattr(trigger, 'number', None), id(cfg))
        if self.key != key:
            self.key, self.done = key, 0
            self.last_valid = None
            self.event = uuid.uuid4().hex
        if trigger.mode == 'feature':
            # A release, manual end or timeout may return a blank frame.
            if final:
                if not rules and self.last_valid is not None:
                    frame, vis, rules, sop = self.last_valid
                self.last_valid = None
            elif rules:
                self.last_valid = (frame, vis, rules, sop)
        done = sop.get('done_count', 0)
        if not final and (not cfg['auto_steps'] or done <= self.done):
            return
        self.done = done
        verdict = None
        if final:
            self.key = None
            route = sop.get('routing') or next((r['routing'] for r in rules if r.get('routing')), {})
            bypass = passed and route.get('action') == 'bypass'
            if bypass:
                keep = cfg['auto_bypass']
            elif passed and policy == 'sample':
                if self.sample_key != (id(cfg), id(trigger)):
                    self.count, self.sample_key = 0, (id(cfg), id(trigger))
                self.count += 1
                keep = self.count % int(cfg['auto_every']) == 0
            else:
                keep = policy in (('pass', 'both') if passed else ('fail', 'both', 'sample'))
            if not keep:
                if cfg['auto_steps'] and self.thread:
                    try:
                        self.queue.put_nowait((self.event, None))
                    except queue.Full:
                        pass
                return
            verdict = 'PASS' if passed else 'FAIL'
        product = rt.product or {}
        meta = dict(product_serial=product.get('serial'), product_id=rt.cfg.product_id,
                    product_name=product.get('name'), verdict=verdict)
        try:
            self.queue.put_nowait((self.event, (cfg, meta, time.time(), frame, vis,
                                               max(64, rt.cfg.min_free_mb))))
        except queue.Full:
            self.archive.auto_error = '自動存圖佇列已滿，部分圖片未儲存'

    def run(self):
        if sys.platform.startswith('linux'):
            try:
                # Linux nice values are per thread. Preserve inference and I/O priority.
                tid = threading.get_native_id()
                os.setpriority(os.PRIO_PROCESS, tid, max(8, os.getpriority(os.PRIO_PROCESS, tid)))
            except (OSError, AttributeError):
                pass
        current = None
        while True:
            try:
                task = self.queue.get(timeout=1)
            except queue.Empty:
                if self.closed:
                    return
                continue
            try:
                event, item = task
                if event != current or item is None:
                    self.buffer.clear()
                    current = event
                if item is None:
                    continue
                cfg, meta, stamp, raw, vis, reserve = item
                images = {}
                for kind, frame in (('raw', raw), ('result', vis)):
                    if cfg['auto_format'] in ('both', kind):
                        ok, data = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
                        if not ok:
                            raise ValueError('JPEG')
                        images[kind] = data.tobytes()
                if not meta['verdict']:
                    used = sum(len(b) for _, group in self.buffer for b in group.values())
                    if used + sum(map(len, images.values())) <= 24*1024**2:
                        self.buffer.append((stamp, images))
                    else:
                        self.archive.auto_error = '自動存圖佇列已滿，部分圖片未儲存'
                    continue
                self.buffer.append((stamp, images))
                self.persist(event, cfg, meta, reserve)
                self.buffer.clear()
            except Exception as exc:
                self.archive.auto_error = '自動存圖失敗' + ' ' + str(exc)
            finally:
                task = item = raw = vis = frame = images = data = None
                self.queue.task_done()

    def persist(self, event, cfg, meta, reserve):
        archive = self.archive
        size = sum(len(b) for _, group in self.buffer for b in group.values())
        if shutil.disk_usage(archive.root).free < reserve*1024**2 + 2*size:
            raise OSError('Disk space')
        with archive.lock, archive.db() as db:
            if any(cfg[k] != archive.cfg[k] for k in ('mode','device','http_url','smb_share','smb_version')):
                raise ValueError('Archive destination changed')
            for index, (stamp, images) in enumerate(self.buffer, 1):
                for kind, jpeg in images.items():
                    path = calendar_relative(cfg['device'], meta, stamp, event + '-' + str(index),
                                             kind+'.jpg', sequence=index)
                    if not path:
                        raise ValueError('Product ID')
                    uid = uuid.uuid4().hex
                    db.execute('INSERT INTO auto_images VALUES(?,?)', (uid, jpeg))
                    db.execute('INSERT INTO jobs(id,source,relative,created) VALUES(?,?,?,?)',
                               (uid, json.dumps({'automatic':uid}), path, time.time()))
        archive.wake.set()

    def close(self):
        self.closed = True
        if self.thread:
            self.thread.join(timeout=5)

