"""Optional, single-level visual routing. Unknown and ambiguous never bypass.

Conditions reference local labels; paths reference persisted step numbers. A
sequence locks its path until an explicit reset or a visual-cycle boundary.
"""
import copy
import json
import math
import re
import sqlite3
from contextlib import closing

import cv2


def ensure_schema(db):
    db.execute('CREATE TABLE IF NOT EXISTS conditional_flows(product_id INTEGER PRIMARY KEY, config TEXT NOT NULL)')


def load(db, pid):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='conditional_flows'").fetchone():
        return {'enabled': False, 'branches': []}
    row = db.execute('SELECT config FROM conditional_flows WHERE product_id=?', (pid,)).fetchone()
    return json.loads(row[0]) if row else {'enabled': False, 'branches': []}


def attach(cache, db_path, pid):
    with closing(sqlite3.connect(db_path)) as db:
        cache.routing = load(db, pid)
    cache.route_locked = None


def references(db, pid, rid):
    config = load(db, pid)
    if config.get('schema') == 2:
        from structured_flow import region_references
        return config['enabled'] and rid in region_references(config)
    return config['enabled'] and any(rid in b.get('region_ids', []) for b in config.get('branches', []))


def validate(db, pid, raw, steps, sop, packaging):
    if isinstance(raw, dict) and raw.get('schema') == 2:
        raise ValueError('結構化流程請使用新版流程編輯器儲存')
    if not isinstance(raw, dict) or type(raw.get('enabled', False)) is not bool:
        raise ValueError('條件分流設定格式錯誤')
    branches = raw.get('branches', [])
    if not isinstance(branches, list) or len(branches) > 24:
        raise ValueError('條件分支必須為清單，最多 24 條')
    enabled = raw.get('enabled', False)
    if enabled and not branches:
        raise ValueError('啟用分流前，至少新增一條有外觀條件的分支')
    if enabled and sop.get('enabled') and sop.get('auto_reset_mode', 'MANUAL') != 'MANUAL':
        raise ValueError('條件分流須使用人工重置或視覺自動循環，避免同一物件重複放行')
    keys, normalized, used = set(), [], set()
    valid = {i+1 for i, s in enumerate(steps) if s.get('enabled', True)}
    for b in branches:
        if not isinstance(b, dict):
            raise ValueError('分支格式錯誤')
        key, name = b.get('key', ''), str(b.get('name', '')).strip()
        if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', key) or key in keys:
            raise ValueError('分支識別碼無效或重複')
        keys.add(key)
        if not name or len(name) > 120:
            raise ValueError('請填寫 120 字以內的分支名稱')
        ids, numbers = b.get('region_ids', []), b.get('step_numbers', [])
        if (not isinstance(ids, list) or (enabled and not ids) or len(ids) > 32
                or any(type(n) is not int or n <= 0 for n in ids) or len(set(ids)) != len(ids)):
            raise ValueError('每條分支須選擇不重複的外觀辨識樣板')
        for rid in ids:
            row = db.execute('SELECT template_b64 FROM regions WHERE product_id=? AND id=?', (pid, rid)).fetchone()
            if enabled and (not row or not row[0]):
                raise ValueError('分支外觀樣板不存在或不屬於目前設定')
        if b.get('logic', 'ALL') not in ('ALL', 'ANY') or b.get('action') not in ('inspect', 'bypass'):
            raise ValueError('分支條件或動作無效')
        if (not isinstance(numbers, list) or any(type(n) is not int or n <= 0 or (enabled and n not in valid) for n in numbers)
                or len(set(numbers)) != len(numbers)):
            raise ValueError('分支引用的檢查步驟不存在、停用或重複')
        if enabled and b['action'] == 'inspect' and not numbers:
            raise ValueError('檢測分支至少須選擇一個步驟')
        if b['action'] == 'bypass' and numbers:
            raise ValueError('免檢分支不可同時設定細節檢查')
        if enabled and b['action'] == 'inspect' and sop.get('enabled') and not any(steps[n-1].get('required', True) for n in numbers):
            raise ValueError('順序檢測分支至少需要一個必要步驟')
        if enabled and packaging.get('enabled') and b['action'] == 'inspect' and not set(numbers).intersection(packaging.get('final_step_numbers', [])):
            raise ValueError('每個檢測分支至少須包含一個最終可見確認步驟')
        used.update(numbers)
        normalized.append(dict(key=key, name=name, region_ids=ids, logic=b.get('logic', 'ALL'),
                               action=b['action'], step_numbers=sorted(numbers)))
    if enabled and valid - used:
        raise ValueError('有啟用的檢查未分配到任何分支，請分配或停用該檢查')
    return {'enabled': enabled, 'branches': normalized}


def save(db, pid, config):
    ensure_schema(db)
    db.execute('INSERT INTO conditional_flows VALUES (?,?) ON CONFLICT(product_id) DO UPDATE SET config=excluded.config',
               (pid, json.dumps(config, ensure_ascii=False)))


def infer(frame, cache, method, draw_vis, draw_verdict):
    if cache.routing.get('schema') == 2:
        from structured_flow import infer as structured_infer
        return structured_infer(frame, cache, method, draw_vis, draw_verdict)
    import vision_core as vc
    branches = cache.routing['branches']
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    regs = {r['id']: r for r in cache.regions}
    observations, errors, matches = [], [], []
    # Missing/invalid data invalidates the entire decision, including ANY groups.
    for b in branches:
        evidence = []
        for rid in b['region_ids']:
            reg = regs.get(rid)
            if reg is None or (method == cv2.TM_CCOEFF_NORMED and float(reg['tpl_gray'].std()) < 1e-6):
                r = {'id': rid, 'pass': False, 'error': '外觀樣板不存在或無明暗特徵'}
            else:
                r = vc._match_one_template(gray, *gray.shape, reg, method)
            if r.get('error') or (r.get('score') is not None and not math.isfinite(r['score'])):
                errors.append(str(r.get('error') or '比對分數無效'))
            evidence.append(r)
        matched = bool(evidence) and (all(r.get('pass') for r in evidence) if b['logic'] == 'ALL' else any(r.get('pass') for r in evidence))
        if matched:
            matches.append(b)
        observations.append({'key': b['key'], 'name': b['name'], 'matched': matched, 'samples': evidence})
    locked = getattr(cache, 'route_locked', None)
    selected = next((b for b in branches if b['key'] == locked), None) if locked else (matches[0] if len(matches) == 1 else None)
    state = 'INVALID' if errors else 'CONFLICT' if not locked and len(matches) > 1 else 'UNKNOWN' if selected is None else 'SELECTED'
    if state != 'SELECTED':
        selected = None
    route = dict(state=state, branch_key=selected['key'] if selected else None,
                 branch_name=selected['name'] if selected else '', action=selected['action'] if selected else None,
                 locked=bool(locked), observations=observations, errors=errors)
    vis = frame.copy() if draw_vis else None
    passed, results, rules = False, [], []
    if selected and selected['action'] == 'bypass':
        # Even a locked bypass must have fresh positive evidence; never pass empty frames.
        passed = any(b['key'] == selected['key'] for b in matches) and len(matches) == 1
        route['disposition'] = 'BYPASS' if passed else 'WAIT'
    elif selected:
        sub = copy.copy(cache)
        sub.inspection_items = [s for s in cache.inspection_items if s['step_no'] in selected['step_numbers']]
        if len(sub.inspection_items) != len(selected['step_numbers']):
            route.update(state='INVALID', errors=['分支沒有有效檢查步驟'])
        else:
            passed, results, vis = vc._run_multi_sample_inference(frame, sub, method, draw_vis, False)
            rules = sub.last_rule_results
        route['disposition'] = 'INSPECTED' if passed else 'WAIT'
    cache.last_route = route
    cache.last_rule_results = [dict(name='條件分流', group_type='routing', routing=route, **{'pass': bool(passed)})] + rules
    if vis is not None and draw_verdict:
        stamp = 'BYPASS PASS' if passed and route.get('action') == 'bypass' else 'PASS' if passed else 'FAIL' if any(r.get('hard_reject') for r in rules) else 'WAIT'
        vc.draw_result_stamp(vis, stamp, (0, 180, 70) if passed else (0, 160, 220))
    return bool(passed), results, vis


def make_engine(cache, steps, config):
    if cache.routing.get('schema') == 2:
        from structured_flow import make_engine as make_structured_engine
        return make_structured_engine(cache, steps, config)
    import vision_core as vc

    class BranchEngine(vc.SopFlowEngine):
        def __init__(self):
            self.all_steps = steps
            self.cache = cache
            cache.sequence_engine = self
            super().__init__([], {**config, 'enabled': True, 'auto_reset_mode': 'MANUAL'})

        def reset(self, reason='MANUAL', now_ts=None):
            self.cache.route_locked = None
            self.route = {'state': 'UNKNOWN', 'branch_key': None, 'branch_name': '', 'action': None}
            self.bypass_pass = False
            self.steps_cfg = []
            return super().reset(reason, now_ts)

        def update(self, rules, now_ts=None):
            route = next((r['routing'] for r in rules if r.get('group_type') == 'routing'), None)
            if route is None:
                self.route = {'state': 'INVALID', 'errors': ['缺少分流結果']}
                return self.summary(now_ts)
            if route.get('state') != 'SELECTED':
                self.route = route
                return self.summary(now_ts)
            if self.cache.route_locked is None:
                key = route['branch_key']
                branch = next(b for b in cache.routing['branches'] if b['key'] == key)
                self.steps_cfg = [copy.deepcopy(s) for s in self.all_steps if s['step_no'] in branch['step_numbers']]
                # Call base reset: do not discard the freshly chosen path.
                super().reset('BRANCH_SELECTED', now_ts)
                self.cache.route_locked = key
            self.route = dict(route, locked=True)
            if route['action'] == 'bypass':
                self.bypass_pass = bool(rules[0].get('pass'))
                return self.summary(now_ts)
            return super().update([r for r in rules if r.get('group_type') != 'routing'], now_ts)

        def summary(self, now_ts=None):
            result = super().summary(now_ts)
            result['routing'] = copy.deepcopy(self.route)
            if self.route.get('state') != 'SELECTED':
                result.update(complete=False, steps_complete=False, current_step_name='等待明確的外觀條件')
            elif self.route.get('action') == 'bypass':
                result.update(complete=self.bypass_pass and not result['alarm']['active'], steps_complete=self.bypass_pass,
                              state='COMPLETE' if self.bypass_pass else 'WAITING',
                              progress_pct=100 if self.bypass_pass else 0,
                              current_step_name='免檢放行' if self.bypass_pass else '等待免檢外觀確認')
            return result

        def finish(self, now_ts=None):
            if self.route.get('action') == 'bypass' and self.bypass_pass:
                return self.summary(now_ts)
            return super().finish(now_ts)

        def interrupt(self, reason='SOURCE_INTERRUPTED'):
            if reason == 'SOURCE_INTERRUPTED':
                return self.reset(reason)
            self.bypass_pass = False
            return super().interrupt(reason)

    return BranchEngine()


def register(app, base, edge):
    from flask import jsonify, request

    @app.before_request
    def protect_routing():
        if request.method not in ('POST', 'PUT', 'DELETE'):
            return
        match = re.fullmatch(r'/api/products/(\d+)/(.*)', request.path)
        if not match:
            return
        pid, suffix = int(match[1]), match[2]
        with closing(base.get_db()) as db:
            cfg = load(db, pid)
        if cfg.get('schema') == 2 and suffix in ('sop-definition','sop-config','inspection-items','rule-groups','rules','regions'):
            return jsonify(error='此設定使用結構化流程，請在新版流程編輯器修改'),409
        if not cfg['enabled']:
            return
        # Old bulk editors cannot silently renumber or remove routed steps/labels.
        if suffix in ('inspection-items', 'rules', 'rule-groups', 'sop-config', 'regions') or suffix.startswith('regions/') and suffix != 'regions/append':
            return jsonify(error='此設定已啟用條件分流，請使用流程設定與樣板庫編輯'), 409
        if suffix == 'sop-definition' and edge.cfg.product_id == pid and edge.inspection_active():
            return jsonify(error='請先結束目前檢測，再修改分流'), 409

    @app.post('/api/products/<int:pid>/routing-image-test')
    def image_test(pid):
        body = request.get_json(silent=True) or {}
        encoded = body.get('image_b64') if isinstance(body, dict) else None
        if not isinstance(encoded, str) or len(encoded) > 28_000_000:
            return jsonify(error='請提供 20 MB 以下的 PNG 或 JPEG 圖片'), 400
        try:
            frame = base.b64_to_cv2(encoded)
        except Exception:
            frame = None
        if frame is None or frame.shape[0]*frame.shape[1] > 25_000_000:
            return jsonify(error='圖片無法讀取或超過 2500 萬像素'), 400
        product = base._load_product_dict(pid)
        if not product:
            return jsonify(error='找不到設定'), 404
        mgr = base.vc.CacheManager(base.DB_PATH, pid)
        if not mgr.initial_load():
            return jsonify(error='樣板設定無法讀取'), 400
        frame = base._prepare_frame(frame, product)
        passed, results, vis = base.vc.run_inference(frame, mgr.get(), method=edge._method(), draw_vis=True)
        if mgr._db_version() != mgr._version:
            return jsonify(error='試跑期間設定已變更，請重新載入'), 409
        return jsonify(pass_result=passed, routing=getattr(mgr.get(), 'last_route', None),
                       rules=mgr.get().last_rule_results, results=results,
                       image_b64=base.cv2_to_b64(vis), scope='saved_definition_single_frame', revision=mgr._version)
