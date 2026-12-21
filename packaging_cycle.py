"""Image-gated packaging cycles. No absence-by-mismatch, no timed auto-rearm."""
import copy
import json
import math
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path


DEFAULTS = dict(ng_policy='legacy', step_defaults=None, use_step_order=False, feature=None, enabled=False, mode='box', vacant_region_id=0, ready_region_id=0,
                presence_region_id=0, stable_sec=0.8, final_sec=1.0, margin=8,
                final_step_numbers=[], ng_scope="global", global_ng_step_numbers=[], workflow_recording={}, workflow_io={})


def ensure_schema(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS packaging_settings(product_id INTEGER PRIMARY KEY, config TEXT NOT NULL)')


def load_settings(conn, pid):
    exists = conn.execute("SELECT 1 FROM sqlite_master WHERE name='packaging_settings'").fetchone()
    row = conn.execute('SELECT config FROM packaging_settings WHERE product_id=?', (pid,)).fetchone() if exists else None
    return {**DEFAULTS, **(json.loads(row[0]) if row else {})}


def prepare_label_deletion(conn, pid, deleted):
    """Check live references and clear dormant ones in the caller's transaction."""
    if not deleted:
        return None
    row = conn.execute('SELECT config FROM packaging_settings WHERE product_id=?', (pid,)).fetchone()
    if not row:
        return None
    cfg = json.loads(row[0])
    feature = cfg.get('feature') or {}
    if deleted.intersection((feature.get('start_id'), feature.get('end_id'))):
        return '樣板仍用於觸發或結束條件'
    stale = []
    for key in ('vacant_region_id', 'ready_region_id', 'presence_region_id'):
        if cfg.get(key) not in deleted:
            continue
        if cfg.get('enabled') and not (key == 'ready_region_id' and cfg.get('mode') == 'fixture'):
            return '樣板仍被規則或包裝條件引用，請先移除引用'
        stale.append(key)
    if stale:
        cfg.update(dict.fromkeys(stale, 0))
        save_settings(conn, pid, cfg)
    return None


def validate_settings(conn, pid, cfg, steps, sop_enabled):
    if not isinstance(cfg, dict):
        raise ValueError('檢測循環設定格式錯誤')
    c = {**DEFAULTS, **{k: v for k, v in cfg.items() if k in DEFAULTS}}
    if c['ng_policy'] not in ('legacy','auto','manual','fail'):
        raise ValueError('NG 處理方式無效')
    if type(c['use_step_order']) is not bool:
        raise ValueError('流程設定格式錯誤')
    if not isinstance(c['enabled'], bool):
        raise ValueError('檢測循環開關格式錯誤')
    if c['ng_scope'] not in ('global', 'active_step'):
        raise ValueError('NG 規則作用範圍無效')
    recording = c['workflow_recording']
    io = c['workflow_io']
    if not isinstance(recording, dict) or not isinstance(io, dict):
        raise ValueError('錄影與外部 I/O 設定須為物件')
    for group, keys in ((recording, ('enabled', 'pass', 'fail')), (io, ('enabled', 'invert'))):
        if any(type(group.get(key, False)) is not bool for key in keys):
            raise ValueError('錄影與外部 I/O 開關格式錯誤')
    if recording.get('enabled'):
        if (recording.get('mode') not in ('seconds', 'end', 'next_start')
                or type(recording.get('seconds')) is not int or not 1 <= recording['seconds'] <= 3600
                or not (recording.get('pass') or recording.get('fail'))):
            raise ValueError('請設定錄影終點、1 至 3600 秒及至少一種保留結果')
    if c.get('feature') is not None:
        from feature_cycle import validate
        if c['enabled'] or io.get('enabled') or io.get('trigger','visual')!='visual':
            raise ValueError('觸發設定無效')
        f = c['feature'] = validate(conn,pid,c['feature'],steps,sop_enabled)
        if f['output'] or f['start']=='di':
            from external_devices import DEVICE_PATH, resolve_device
            resolve_device(DEVICE_PATH,io)
    single = io.get('trigger', 'visual')
    if single not in ('visual', 'polling', 'free', 'sequence'):
        raise ValueError('ZLAN 觸發方式無效')
    if single != 'visual':
        if single == 'sequence':
            if (not sop_enabled or c['enabled'] or not io.get('enabled') or
                    not any(step.get('enabled',True) and step.get('required',True) for step in steps)):
                raise ValueError('ZLAN 順序檢測需要順序模式及至少一個必要檢查')
            limit = io.get('cycle_timeout_sec', 0)
            if type(limit) not in (int, float) or not 0 <= limit <= 86400:
                raise ValueError('整輪逾時須介於 0 到 86400 秒')
        elif c['enabled'] or sop_enabled or not io.get('enabled'):
            raise ValueError('ZLAN 單張觸發須使用單張檢查並關閉視覺循環')
        seconds = io.get('delay_sec', 2) if single == 'polling' else io.get('repeat_sec', 0)
        if single != 'sequence' and (type(seconds) not in (int, float) or not 0 <= seconds <= 60):
            raise ValueError('ZLAN 秒數須介於 0 到 60')
        from external_devices import DEVICE_PATH, resolve_device
        resolve_device(DEVICE_PATH, io)
    if io.get('enabled'):
        if io.get('result_at', 'removed') not in ('final_verified', 'removed'):
            raise ValueError('ZLAN 回傳時點無效')
        if c['enabled']:
            from external_devices import DEVICE_PATH, resolve_device
            resolve_device(DEVICE_PATH, io)
    if not c['enabled']:
        return c
    if not sop_enabled or not any(s.get('enabled', True) and s.get('required', True) for s in steps):
        raise ValueError('影像觸發循環需要啟用依序檢測，且至少有一個必要步驟')
    if c['mode'] not in ('box', 'fixture'):
        raise ValueError('循環方式無效')
    for field in ('stable_sec', 'final_sec'):
        value = float(c[field])
        if not math.isfinite(value) or not .3 <= value <= 10:
            raise ValueError('穩定時間必須介於 0.3 到 10 秒')
        c[field] = value
    margin = int(c['margin'])
    if not 1 <= margin <= 100:
        raise ValueError('位置容許偏移必須介於 1 到 100 像素')
    c['margin'] = margin
    roles = ['vacant_region_id', 'presence_region_id']
    if c['mode'] == 'box':
        roles.append('ready_region_id')
    for key in roles:
        c[key] = int(c[key])
        row = conn.execute('SELECT template_b64 FROM regions WHERE id=? AND product_id=?', (c[key], pid)).fetchone()
        if not row or not row[0]:
            raise ValueError('請先設定檢測區清空、承載物就位與定位特徵所需的樣板')
    if len({c[k] for k in roles}) != len(roles):
        raise ValueError('不同觸發條件請使用不同樣板，避免條件衝突')
    if not isinstance(c['final_step_numbers'], list):
        raise ValueError('最終確認步驟格式錯誤')
    numbers = sorted(set(int(x) for x in c['final_step_numbers']))
    valid = {int(s.get('step_no') or i+1) for i, s in enumerate(steps) if s.get('enabled', True)}
    if not numbers or any(n not in valid for n in numbers):
        raise ValueError('至少選擇一個啟用步驟作為最後可見的確認條件')
    global_numbers = c['global_ng_step_numbers']
    if (not isinstance(global_numbers, list)
            or any(type(n) is not int or n not in valid for n in global_numbers)):
        raise ValueError('全域 NG 只能指定啟用的步驟')
    c['global_ng_step_numbers'] = sorted(set(global_numbers))
    c['final_step_numbers'] = numbers
    return c


def save_settings(conn, pid, cfg):
    ensure_schema(conn)
    conn.execute('INSERT INTO packaging_settings VALUES (?,?) ON CONFLICT(product_id) DO UPDATE SET config=excluded.config',
                 (pid, json.dumps(cfg, ensure_ascii=False)))


class CycleJournal:
    """Each event, its evidence, and cycle status commit together."""
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS cycles(
                id TEXT PRIMARY KEY, product_id INTEGER, created REAL, updated REAL,
                status TEXT, metadata TEXT);
                CREATE TABLE IF NOT EXISTS events(
                id TEXT PRIMARY KEY, cycle_id TEXT, created REAL, kind TEXT,
                metadata TEXT, raw BLOB, result BLOB);
                CREATE INDEX IF NOT EXISTS event_cycle ON events(cycle_id,created);''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA synchronous=FULL')
        try:
            with db:
                yield db
        finally:
            db.close()

    def recover(self, pid):
        with self.connect() as db:
            db.execute("UPDATE cycles SET status='INTERRUPTED',updated=? WHERE product_id=? AND status IN ('IN_PROGRESS','READY')", (time.time(), pid))

    def record(self, cycle_id, pid, status, event, metadata, raw=b'', result=b''):
        now = time.time()
        payload = json.dumps(metadata, ensure_ascii=False, default=str)
        with self.connect() as db:
            db.execute('INSERT INTO cycles VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET updated=excluded.updated,status=excluded.status,metadata=excluded.metadata',
                       (cycle_id, pid, now, now, status, payload))
            db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?)',
                       (uuid.uuid4().hex, cycle_id, now, event, payload, raw, result))


class PackagingCycle:
    def __init__(self, engine, cfg, record, now_fn=time.monotonic, external_start=None):
        self.external_start = external_start
        self.external_start_until = 0
        self.waiting_for = ''
        self.engine = engine
        self.cfg = copy.deepcopy(cfg)
        self.engine.final_checks = frozenset(cfg.get('final_step_numbers',()))
        # Old packaging recipes always enforced strict ordering, even with stale UI flags.
        self.engine.config.update(auto_reset_mode='MANUAL', alarm_latch=True)
        if not cfg.get('use_step_order'):
            self.engine.config.update(strict_order=True, alarm_on_skip=True)
        for step in list(getattr(self.engine, 'all_steps', [])) + list(self.engine.steps_cfg):
            step['allow_out_of_order'] = False
        self.record = record
        self.now_fn = now_fn
        self.lock = threading.RLock()
        self.state = 'WAIT_CLEAR'
        self.cycle_id = None
        self.holds = {}
        self.last_ts = None
        self.active_clock = 0.0
        self.last_valid = False
        self.done_saved = set()
        self.last_result = ''
        self.pause_reason = ''
        self.evidence = {}
        self.error = ''
        self.final_generation = 0
        self.alarm_saved = None

    def stable(self, key, condition, now, seconds):
        if not condition:
            self.holds.pop(key, None)
            return False
        start, count = self.holds.get(key, (now, 0))
        self.holds[key] = (start, count+1)
        return count+1 >= 3 and now - start >= seconds

    def emit(self, event, status, evidence):
        self.record(self.cycle_id, status, event, {'settings': self.cfg, 'sop': self.engine.summary(),
                    'signals': self.evidence, 'cycle_state': self.state}, evidence)

    def interrupt(self, reason='影像中斷，請清空檢測區後重新開始'):
        with self.lock:
            self.holds.clear()
            self.external_start_until = 0
            self.last_valid = False
            self.last_ts = None
            if self.cycle_id:
                try:
                    self.emit('INTERRUPTED', 'INTERRUPTED', None)
                except Exception as exc:
                    self.error = str(exc)
                    self.state = 'FAULT'
                    return
            self.cycle_id = None
            self.state = 'WAIT_CLEAR'
            self.pause_reason = reason
            self.engine.reset(reason='PACKAGING_INTERRUPTED')

    def cancel(self):
        self.interrupt('已中止本輪，請清空檢測區後重新開始')

    def acknowledge(self):
        with self.lock:
            if self.state in ('FAULT','REJECTED') or self.pause_reason:
                return
            self.engine.acknowledge_alarm()
            self.holds.clear()

    def update(self, signals, rules, evidence=None, now=None):
        with self.lock:
            now = self.now_fn() if now is None else now
            try:
                return self._update(signals, rules, evidence, now)
            except Exception as exc:
                self.state = 'FAULT'
                self.error = str(exc)
                self.pause_reason = '紀錄保存失敗，循環已停止；請處理儲存問題後重新啟動相機'
                return self.summary()

    def _update(self, signals, rules, evidence, now):
        if self.state == 'FAULT':
            return self.summary()
        if self.last_ts is not None and now - self.last_ts > 3:
            self.interrupt('影像間隔過長，請清空檢測區後重新開始')
            if self.state == 'FAULT':
                return self.summary()
        delta = max(0, now - self.last_ts) if self.last_ts is not None else 0
        self.last_ts = now
        self.evidence = dict(signals)
        # Only the declared final checks can re-open a locked step for verification.
        if self.engine.steps:
            rules = self.engine.scoped_rules(rules)
        route = next((r['routing'] for r in rules if r.get('group_type') == 'routing'), None)
        passed = {int(r['id']) for r in rules if r.get('id') is not None and r.get('pass') and not r.get('hard_reject')}
        ng = any(r.get('hard_reject') for r in rules)
        vacant = bool(signals.get('vacant')) and not passed and not ng
        if self.cfg['mode'] == 'box':
            vacant = vacant and not signals.get('presence') and not signals.get('ready')
        present = bool(signals.get('presence')) and not vacant
        ready = present and not signals.get('vacant') and bool(signals.get('ready')) and not passed and not ng
        # Contradictory or unknown signals never advance the cycle or clear it.
        if signals.get('vacant') and (passed or ng or (self.cfg['mode'] == 'box' and signals.get('presence'))):
            present = ready = vacant = False
        clear = self.stable('clear', vacant, now, self.cfg['stable_sec'])
        self.pause_reason = ''
        requested = self.external_start() if self.external_start else False
        self.waiting_for = ''
        if self.state == 'WAIT_CLEAR':
            self.waiting_for = 'clear'
            if clear:
                self.state = 'WAIT_READY'
                self.holds.clear()
                self.engine.reset(reason='PACKAGING_CLEAR')
            return self.summary()
        if self.state == 'WAIT_READY':
            if requested:
                self.external_start_until = now + self.cfg['stable_sec'] + 3
            trigger = ready if self.cfg['mode'] == 'box' else (present and (bool(passed) or ng or bool(route and route.get('state') == 'SELECTED')))
            if self.external_start and now >= self.external_start_until:
                self.waiting_for = 'external_start'
                trigger = False
            else:
                self.waiting_for = 'vision_ready' if not trigger else 'stabilizing'
            if self.stable('start', trigger, now, self.cfg['stable_sec']):
                self.external_start_until = 0
                self.waiting_for = ''
                self.cycle_id = uuid.uuid4().hex
                self.state = 'ACTIVE'
                self.active_clock = time.time()
                self.engine.reset(reason='PACKAGING_START', now_ts=self.active_clock)
                self.engine.started_ts = self.engine.expected_since_ts = self.active_clock
                self.last_valid = False
                self.done_saved = set()
                self.alarm_saved = None
                self.holds.clear()
                self.emit('START', 'IN_PROGRESS', evidence)
            else:
                return self.summary()
        if clear:
            outcome = ('OK' if self.state=='READY_TO_REMOVE' else
                       'FAIL' if self.state=='REJECTED' else 'INCOMPLETE')
            self.emit('REMOVED', outcome, evidence)
            self.last_result = outcome
            self.cycle_id = None
            self.state = 'WAIT_READY'
            self.holds.clear()
            self.last_valid = False
            self.engine.reset(reason='PACKAGING_REMOVED')
            return self.summary()
        if self.state=='REJECTED':
            return self.summary()
        if not present:
            if ng and self.state == 'READY_TO_REMOVE':
                self.state = 'ACTIVE'
                self.emit('FINAL_REVOKED', 'IN_PROGRESS', evidence)
            self.pause_reason = '畫面遮擋或定位特徵不明，等待清楚畫面'
            self.engine.interrupt(reason='PACKAGING_OCCLUDED')
            self.last_valid = False
            self.holds.pop('final', None)
            return self.summary()
        if self.last_valid:
            self.active_clock += delta
        self.last_valid = True
        summary = self.engine.update(rules, now_ts=self.active_clock)
        if summary['alarm'].get('terminal'):
            self.state='REJECTED'
            self.emit('NG_REJECTED','FAIL',evidence)
            return self.summary()
        if summary.get('correction'):
            if self.state=='READY_TO_REMOVE':
                self.emit('FINAL_REVOKED','IN_PROGRESS',evidence)
            self.state='ACTIVE'
            self.holds.pop('final',None)
            return self.summary()
        if summary['alarm']['active'] and summary['alarm']['seq'] != self.alarm_saved:
            self.emit('ALARM', 'IN_PROGRESS', evidence)
            self.alarm_saved = summary['alarm']['seq']
        for step in summary['steps']:
            if step['status'] == 'DONE' and step['id'] not in self.done_saved:
                self.emit('STEP_'+str(step['step_no']), 'IN_PROGRESS', evidence)
                self.done_saved.add(step['id'])
        final_ids = {s['id'] for s in self.engine.steps_cfg if s['step_no'] in self.cfg['final_step_numbers']}
        final_ok = summary['complete'] and bool(final_ids) and final_ids.issubset(passed) and not ng
        if (summary.get('routing') or {}).get('action') == 'bypass':
            final_ok = summary['complete'] and not ng
        if self.state == 'READY_TO_REMOVE' and not final_ok:
            self.state = 'ACTIVE'
            self.holds.pop('final', None)
            self.emit('FINAL_REVOKED', 'IN_PROGRESS', evidence)
        if self.stable('final', final_ok, now, self.cfg['final_sec']) and self.state != 'READY_TO_REMOVE':
            self.state = 'READY_TO_REMOVE'
            self.emit('FINAL_VERIFIED', 'READY', evidence)
        elif summary['steps_complete'] and not final_ok and not summary['alarm']['active']:
            self.pause_reason = '步驟已完成，請確認最後應可見的物品仍在正確位置'
        return self.summary()

    def summary(self):
        with self.lock:
            sop = self.engine.summary()
            result = dict(enabled=True, mode=self.cfg['mode'], state=self.state,
                          live_until_removal=self.cfg.get('ng_policy') in ('auto','manual') or any(c.get('ng_policy') in ('auto','manual') for c in self.engine.steps_cfg),
                          cycle_id=self.cycle_id, last_result=self.last_result, waiting_for=self.waiting_for,
                          pause_reason=self.pause_reason, error=self.error, signals=dict(self.evidence))
            sop['complete'] = self.state == 'READY_TO_REMOVE' and not self.pause_reason
            sop['packaging'] = result
            return sop
