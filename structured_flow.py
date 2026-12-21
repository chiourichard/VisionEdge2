"""Owned checks and bounded structured switches with explicit fallback.

The persisted tree uses stable node IDs; step_no is only the storage adapter to
the existing inspection tables. Check ordering/references are never user input.
"""
import copy
import math
import re
import time
from contextlib import closing

import cv2

BYPASS_ACTIONS = ('bypass', 'direct_bypass')
DIRECT_BYPASS_NAME = '其他產品（直接免檢）'
DEFAULT_BYPASS_ID = ':default-bypass'
DEFAULT_BYPASS_NAME = '其他產品（預設免檢）'


FAIL_ID = ':unmatched-fail'
SKIP_ID = ':unmatched-skip'


def branches(node):
    yield from node['cases']
    if node.get('no_match_action') == 'else':
        yield node['fallback_case']


def walk(nodes):
    for node in nodes:
        yield node
        if node['type'] == 'switch':
            for case in branches(node):
                yield from walk(case['nodes'])


def region_references(config):
    references = set()
    for node in walk(config.get('nodes', [])):
        if node['type'] == 'switch':
            references.update(rid for case in node['cases'] for rid in case['region_ids'])
            if node.get('fallback_presence_id'):
                references.add(node['fallback_presence_id'])
    return references


def compile_tree(db, pid, raw_nodes, config, pack):
    """Validate owned input and flatten checks, keeping stable IDs in the tree."""
    seen, steps = set(), []
    switches = [0]

    defaults = pack.get('step_defaults') or {}
    if not isinstance(defaults,dict):
        raise ValueError('流程設定格式錯誤')
    policy=pack.get('ng_policy','legacy')
    if policy not in ('legacy','auto','manual','fail'):
        raise ValueError('NG 處理方式無效')
    default_limit = defaults.get('miss_limit',0)
    default_timeout = defaults.get('timeout_sec',0)
    if (type(default_limit) is not int or not 0 <= default_limit <= 120 or
            type(default_timeout) not in (int,float) or not 0 <= default_timeout <= 86400):
        raise ValueError('步驟預設值超出範圍')

    def identity(value):
        if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', value) or value in seen:
            raise ValueError('流程節點識別碼無效或重複；請複製建立獨立步驟')
        seen.add(value)
        if len(seen) > 400:
            raise ValueError('流程最多 400 個節點與分支')
        return value

    def number(obj, key, default, low, high, integer=False):
        value = obj.get(key, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high or integer and int(value) != value:
            raise ValueError(f'{key} 數值無效')
        return int(value) if integer else float(value)

    def visit(nodes, depth=0):
        if not isinstance(nodes, list) or len(nodes) > 300:
            raise ValueError('流程節點須為清單，最多 300 項')
        out = []
        for idx, raw in enumerate(nodes):
            if not isinstance(raw, dict):
                raise ValueError('流程節點格式錯誤')
            node = dict(id=identity(raw.get('id')), type=raw.get('type'))
            if node['type'] == 'check':
                step = copy.deepcopy(raw.get('step'))
                if not isinstance(step, dict):
                    raise ValueError('檢查節點必須包含自己的設定')
                step['name'] = str(step.get('name', '')).strip()
                if not step['name'] or len(step['name']) > 120:
                    raise ValueError('每個檢查須有 120 字以內的名稱')
                if type(raw.get('final_visible', True)) is not bool or type(raw.get('global_ng', False)) is not bool:
                    raise ValueError('最終確認與 NG 範圍格式錯誤')
                # Storage normalizes the rest with the existing atomic validator.
                for field, value in [('inherit_miss',raw.get('miss_limit')),('inherit_timeout',step.get('timeout_sec'))]:
                    inherit=raw.get(field,not bool(value))
                    if type(inherit) is not bool:
                        raise ValueError('流程設定格式錯誤')
                    node[field]=inherit
                override=raw.get('ng_override','inherit')
                if override not in ('inherit','auto','manual','fail'):
                    raise ValueError('NG 處理方式無效')
                node['ng_policy']=policy if override=='inherit' else override
                if override!='inherit':
                    node['ng_override']=override
                limit=default_limit if node['inherit_miss'] else raw.get('miss_limit',0)
                if node['inherit_timeout']:
                    step['timeout_sec']=default_timeout
                if type(limit) is not int or not 0<=limit<=120:
                    raise ValueError('未符合影格數須為 1 至 120')
                if limit:
                    node['miss_limit']=limit
                steps.append(step)
                if len(steps) > 300:
                    raise ValueError('最多 300 個檢查')
                node.update(step_no=len(steps), final_visible=raw.get('final_visible', True), global_ng=raw.get('global_ng', False))
            elif node['type'] == 'switch':
                switches[0] += 1
                if depth >= 3:
                    raise ValueError('最多三層條件分流')
                node['name'] = str(raw.get('name', '')).strip()
                if not node['name'] or len(node['name']) > 120:
                    raise ValueError('請命名條件分流')
                node['min_consecutive_hits'] = number(raw, 'min_consecutive_hits', 2, 1, 120, True)
                node['hold_ms'] = number(raw, 'hold_ms', 0, 0, 600000, True)
                node['timeout_sec'] = number(raw, 'timeout_sec', 0, 0, 86400)
                cases = raw.get('cases')
                if not isinstance(cases, list) or not 1 <= len(cases) <= 8:
                    raise ValueError('每個分流須有 1 至 8 條明確條件分支')
                node['cases'] = []
                for case in cases:
                    if not isinstance(case, dict):
                        raise ValueError('分支格式錯誤')
                    c = dict(id=identity(case.get('id')), name=str(case.get('name', '')).strip(), logic=case.get('logic', 'ALL'))
                    if not c['name'] or len(c['name']) > 120 or c['logic'] not in ('ALL', 'ANY'):
                        raise ValueError('分支名稱或條件邏輯無效')
                    ids = case.get('region_ids')
                    if not isinstance(ids, list) or not 1 <= len(ids) <= 32 or any(type(i) is not int or i <= 0 for i in ids) or len(set(ids)) != len(ids):
                        raise ValueError('每條分支須選擇 1 至 32 個不重複的外觀樣板')
                    for rid in ids:
                        row = db.execute('SELECT template_b64 FROM regions WHERE product_id=? AND id=?', (pid, rid)).fetchone()
                        if not row or not row[0]:
                            raise ValueError('條件樣板不存在或不屬於目前設定')
                    c.update(region_ids=ids, nodes=visit(case.get('nodes'), depth+1))
                    node['cases'].append(c)
                fallback = raw.get('no_match_action', 'wait')
                if fallback not in ('wait','fail','skip','else') and fallback not in BYPASS_ACTIONS:
                    raise ValueError('都不符合時的處理方式無效')
                if fallback != 'else' and 'fallback_case' in raw:
                    raise ValueError('請先確認其他分支的處理方式')
                if fallback == 'else':
                    other = raw.get('fallback_case')
                    if not isinstance(other, dict) or not other.get('nodes') or other.get('region_ids'):
                        raise ValueError('請在其他分支加入檢查或分流')
                    children = visit(other['nodes'],depth+1)
                    if any(child['type']=='bypass' for child in children):
                        raise ValueError('其他分支不可直接免檢')
                    node.update(no_match_action='else', fallback_case=dict(
                        id=identity(other.get('id')),name='Else',nodes=children))
                elif fallback in ('fail','skip','direct_bypass'):
                    node['no_match_action'] = fallback
                elif fallback == 'bypass':
                    presence = raw.get('fallback_presence_id')
                    if type(presence) is not int or presence <= 0:
                        raise ValueError('預設免檢須選擇共用的產品就位樣板')
                    if presence == pack.get('vacant_region_id') or any(presence in c['region_ids'] for c in node['cases']):
                        raise ValueError('產品就位樣板須與清空、分支辨識樣板不同')
                    row = db.execute('SELECT template_b64 FROM regions WHERE product_id=? AND id=?', (pid, presence)).fetchone()
                    if not row or not row[0]:
                        raise ValueError('產品就位樣板不存在或不屬於目前設定')
                    node.update(no_match_action=fallback, fallback_presence_id=presence)
            elif node['type'] == 'bypass':
                if idx != len(nodes)-1 or depth == 0:
                    raise ValueError('免檢放行只能放在有明確外觀條件的分支末端')
            else:
                raise ValueError('不支援的節點類型')
            out.append(node)
        return out

    tree = visit(raw_nodes)
    if switches[0]:
        if config.get('enabled') and config.get('auto_reset_mode', 'MANUAL') != 'MANUAL':
            raise ValueError('分流須使用人工重置或視覺循環，不使用延遲自動重置')
        if any(not s.get('enabled', True) or not s.get('required', True) for s in steps):
            raise ValueError('分流內檢查須為啟用且必要；不需執行的檢查請從路徑移除')
        if any(not s.get('latch_when_done', True) for s in steps) and config.get('enabled'):
            raise ValueError('跨分流的完成步驟須鎖定；最後仍需看見的部位請勾選最終確認')

    # Enumerate only bounded legal paths for semantic validation, never a loop.
    def paths(nodes, states):
        for n in nodes:
            next_states = []
            for used, terminal in states:
                if terminal:
                    next_states.append((used, terminal)); continue
                if n['type'] == 'check':
                    next_states.append((used+[n], False))
                elif n['type'] == 'bypass':
                    if used:
                        raise ValueError('已有檢查的路徑不可改為免檢，避免掩蓋前面的異常')
                    next_states.append((used, True))
                else:
                    if n.get('no_match_action') in BYPASS_ACTIONS:
                        if used:
                            raise ValueError('預設免檢只能用在尚未執行檢查的路徑')
                        next_states.append((used, True))
                    if n.get('no_match_action') == 'skip':
                        next_states.append((used, False))
                    elif n.get('no_match_action') == 'fail':
                        next_states.append((used, True))
                    for c in branches(n):
                        next_states.extend(paths(c['nodes'], [(used, False)]))
                if len(next_states) > 256:
                    raise ValueError('流程最多 256 條完整路徑，請簡化分流')
            states = next_states
        return states
    alternatives = paths(tree, [([], False)])
    if switches[0]:
        for checks, bypass in alternatives:
            if not bypass and not checks:
                raise ValueError('非免檢路徑至少需要一個檢查；空分支可接到外層共同檢查')
            if pack.get('enabled') and not bypass and not any(c['final_visible'] for c in checks):
                raise ValueError('每條檢測路徑至少需要一個最終可見確認檢查')
    return dict(schema=2, enabled=bool(switches[0]), nodes=tree), steps


def hydrate(routing, steps, pack):
    """GET is a preview only; does not migrate existing recipes or revisions."""
    by_no = {int(s.get('step_no') or i+1): s for i, s in enumerate(steps)}
    def check(no, key):
        step = copy.deepcopy(by_no[no])
        for sample in step.get('samples', []):
            sample['existing_sample_id'] = sample.get('id') or sample.get('existing_sample_id')
        return dict(id=key, type='check', step=step,
                    final_visible=no in pack.get('final_step_numbers', []) if pack.get('enabled') else True,
                    global_ng=no in pack.get('global_ng_step_numbers', []))
    if routing.get('schema') == 2:
        def visit(nodes):
            result = []
            for n in nodes:
                if n['type'] == 'check':
                    if n['step_no'] not in by_no:
                        raise ValueError('流程引用的檢查已不存在，請恢復設定備份')
                    r = check(n['step_no'], n['id'])
                    if n.get('miss_limit'):r['miss_limit']=n['miss_limit']
                    for field in ('inherit_miss','inherit_timeout','ng_override'):
                        if field in n:r[field]=n[field]
                    r.update(final_visible=n['final_visible'], global_ng=n.get('global_ng', False))
                else:
                    r = copy.deepcopy(n)
                    if n['type'] == 'switch':
                        for c in branches(r): c['nodes'] = visit(c['nodes'])
                result.append(r)
            return result
        return visit(routing['nodes']), 'structured'
    if routing.get('enabled'):
        node = dict(id='converted_switch', type='switch', name='外觀條件', min_consecutive_hits=1, hold_ms=0, timeout_sec=0, cases=[])
        for i, b in enumerate(routing['branches']):
            case = dict(id='converted_case_'+str(i), name=b['name'], region_ids=b['region_ids'], logic=b['logic'], nodes=[])
            case['nodes'] = [dict(id='converted_bypass_'+str(i), type='bypass')] if b['action']=='bypass' else [check(no, f'converted_{i}_{j}') for j, no in enumerate(b['step_numbers'])]
            node['cases'].append(case)
        return [node], 'legacy_branches'
    return [check(no, 'check_'+str(s['id'])) for no, s in by_no.items()], 'legacy_linear'


def resolve(nodes, decisions):
    """Return chosen prefix and the first unresolved switch; joins are structural."""
    checks, trace = [], []
    def visit(seq, path):
        for index, n in enumerate(seq):
            here = path+[n.get('name') or str(index+1)]
            if n['type'] == 'check':
                checks.append((n, path, index+1))
            elif n['type'] == 'bypass':
                return {'bypass': True, 'frontier': None}
            else:
                cid = decisions.get(n['id'])
                if cid == DEFAULT_BYPASS_ID and n.get('no_match_action') in BYPASS_ACTIONS:
                    label = DIRECT_BYPASS_NAME if n['no_match_action'] == 'direct_bypass' else DEFAULT_BYPASS_NAME
                    trace.append(dict(switch_id=n['id'], switch_name=n['name'], case_id=cid,
                                      case_name=label, path=here+[label]))
                    return {'bypass': True, 'frontier': None}
                if cid == SKIP_ID and n.get('no_match_action') == 'skip':
                    trace.append(dict(switch_id=n['id'],switch_name=n['name'],case_id=cid,
                                      case_name='SKIP',path=here+['SKIP']))
                    continue
                case = next((c for c in branches(n) if c['id']==cid), None)
                if case is None:
                    return {'bypass': False, 'frontier': (n, here)}
                trace.append(dict(switch_id=n['id'], switch_name=n['name'], case_id=case['id'], case_name=case['name'], path=here+[case['name']]))
                stop = visit(case['nodes'], here+[case['name']])
                if stop: return stop
        return None
    end = visit(nodes, []) or {'bypass': False, 'frontier': None}
    return dict(checks=checks, trace=trace, **end)


def observe(frame, cache, switch, method):
    import vision_core as vc
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    regs = {r['id']:r for r in cache.regions}
    observations, errors, matched = [], [], []

    def match(rid):
        reg = regs.get(rid)
        if reg is None or method == cv2.TM_CCOEFF_NORMED and float(reg['tpl_gray'].std()) < 1e-6:
            result = {'id': rid, 'pass': False, 'error': '條件樣板缺失或沒有明暗特徵'}
        else:
            try:
                result = vc._match_one_template(gray, *gray.shape, reg, method)
            except cv2.error:
                result = {'id': rid, 'pass': False, 'error': '條件樣板比對失敗'}
        score = result.get('score')
        if result.get('error') or score is None or not math.isfinite(score):
            errors.append(result.get('error') or '比對分數無效')
            return {**result, 'score': None, 'pass': False}
        return result

    # Repeated appearance features in different cases share the same measurement.
    measured = {}
    for case in switch['cases']:
        evidence = []
        for rid in case['region_ids']:
            if rid not in measured:
                result = match(rid)
                if not result.get('error') and result.get('score') is not None:
                    measured[rid] = result
            else:
                result = measured[rid]
            evidence.append(result)
        hit = (all if case['logic']=='ALL' else any)(r.get('pass', False) for r in evidence)
        if hit: matched.append(case['id'])
        observations.append(dict(logic=case['logic'],key=case['id'], name=case['name'], matched=hit, samples=evidence))
    if (not errors and not matched and switch.get('no_match_action') == 'direct_bypass'
            and observations and all(item['samples'] for item in observations)):
        matched.append(DEFAULT_BYPASS_ID)
        observations.append(dict(key=DEFAULT_BYPASS_ID, name=DIRECT_BYPASS_NAME,
                                 matched=True, samples=[]))
    elif not errors and not matched and switch.get('no_match_action') == 'bypass':
        presence = match(switch.get('fallback_presence_id'))
        if presence['pass']:
            matched.append(DEFAULT_BYPASS_ID)
        observations.append(dict(key=DEFAULT_BYPASS_ID, name=DEFAULT_BYPASS_NAME,
                                 matched=presence['pass'], samples=[presence]))
    elif not errors and not matched and observations and all(o['samples'] for o in observations):
        action = switch.get('no_match_action')
        if action == 'else':
            matched.append(switch['fallback_case']['id'])
        elif action in ('fail','skip'):
            matched.append(FAIL_ID if action=='fail' else SKIP_ID)
    state = 'INVALID' if errors else 'CONFLICT' if len(matched)>1 else 'UNKNOWN' if not matched else 'SELECTED'
    return dict(switch_id=switch['id'],switch_name=switch['name'], state=state, case_id=matched[0] if state=='SELECTED' else None, observations=observations, errors=errors)


def infer(frame, cache, method, draw_vis, draw_verdict):
    import vision_core as vc
    engine = getattr(cache, 'structured_engine', None)
    decisions = dict(engine.decisions) if engine else {}
    observation = None
    observed = []
    plan = resolve(cache.routing['nodes'], decisions)
    if engine:
        if plan['frontier'] and engine.prefix_complete():
            observation = observe(frame, cache, plan['frontier'][0], method)
            observed.append(observation)
    else:
        # A still-image diagnostic can traverse all decisions on the same image.
        while plan['frontier']:
            observation = observe(frame, cache, plan['frontier'][0], method)
            observed.append(observation)
            if observation['state']!='SELECTED' or observation['case_id']==FAIL_ID:break
            decisions[observation['switch_id']] = observation['case_id']
            plan = resolve(cache.routing['nodes'], decisions)
    bypass_ok = plan['bypass']
    if plan['bypass']:
        by_id = {n['id']:n for n in walk(cache.routing['nodes'])}
        for decision in plan['trace']:
            o = observe(frame, cache, by_id[decision['switch_id']], method)
            observed.append(o)
            if o['state']!='SELECTED' or o['case_id']!=decision['case_id']:bypass_ok=False
    nums = [n['step_no'] for n,_,_ in plan['checks']]
    selected = [s for s in cache.inspection_items if s['step_no'] in nums]
    sub = copy.copy(cache);sub.inspection_items=selected
    vis=frame.copy() if draw_vis else None
    passed, results, rules = False, [], []
    missing_steps = len(selected)!=len(nums)
    invalid = missing_steps or any(o['state']=='INVALID' for o in observed)
    if selected and not invalid:
        passed, results, vis=vc._run_multi_sample_inference(frame,sub,method,draw_vis,False)
        rules=sub.last_rule_results
    if plan['bypass']:passed=bypass_ok
    if plan['frontier'] or invalid:passed=False
    state = 'INVALID' if invalid else observation['state'] if observation and plan['frontier'] else 'SELECTED' if decisions or plan['bypass'] else 'RUNNING'
    last=plan['trace'][-1] if plan['trace'] else {}
    route=dict(analysis_observations=observed if not engine and len(observed)>1 else [],schema=2,state=state,branch_key=last.get('case_id'),branch_name=last.get('case_name',''),
               action='bypass' if plan['bypass'] else 'inspect',locked=bool(engine and decisions),
               trace=plan['trace'], observations=[v for o in observed for v in o['observations']],
               switch_observation=observation, current_switch_id=plan['frontier'][0]['id'] if plan['frontier'] else None,
               errors=['檢查設定缺失'] if missing_steps else [e for o in observed for e in o['errors']],
               disposition='BYPASS' if passed and plan['bypass'] else 'INSPECTED' if passed else 'WAIT')
    if not engine and observation and observation['case_id']==FAIL_ID and not invalid:
        n,here=plan['frontier']
        route['trace'].append(dict(switch_id=n['id'],switch_name=n['name'],case_id=FAIL_ID,
                                    case_name='FAIL',path=here+['FAIL']))
        route.update(state='REJECTED',action='fail',branch_key=FAIL_ID,branch_name='FAIL',
                     disposition='FAIL',current_switch_id=None,reason='NO_MATCH')
    cache.last_route=route
    cache.last_rule_results=[{'name':'結構化流程','group_type':'routing','routing':route,'pass':bool(passed)}]+rules
    if vis is not None and draw_verdict:
        vc.draw_result_stamp(vis,'BYPASS PASS' if passed and plan['bypass'] else 'PASS' if passed else 'FAIL' if route['action']=='fail' else 'WAIT',(0,180,70) if passed else (0,160,220))
    return bool(passed),results,vis


def make_engine(cache, steps, config):
    import vision_core as vc

    class StructuredEngine(vc.SopFlowEngine):
        def __init__(self):
            self.cache=cache;self.all_steps=steps
            cache.structured_engine=self
            cache.sequence_engine=self
            super().__init__([],{**config,'enabled':True,'auto_reset_mode':'MANUAL'})

        def selected_steps(self):
            by_no={s['step_no']:s for s in self.all_steps}
            out=[]
            for n,path,index in self.plan['checks']:
                if n['step_no'] not in by_no:continue
                s=copy.deepcopy(by_no[n['step_no']]);s['node_id']=n['id'];s['path']=path+[s['name']];s['display_no']=index
                out.append(s)
            return out

        def reset(self,reason='MANUAL',now_ts=None):
            self.decisions={};self.plan=resolve(self.cache.routing['nodes'],{})
            self.steps_cfg=self.selected_steps();self.switch_since=None;self.candidate=None;self.candidate_count=0;self.candidate_since=None
            self.bypass_pass=False;self.route={'schema':2,'state':'UNKNOWN','action':'inspect','trace':[]}
            return super().reset(reason,now_ts)

        def prefix_complete(self):
            return all(not s['required'] or s['status']=='DONE' for s in self.steps)

        def _is_complete(self):
            return self.prefix_complete() and not self.plan['frontier'] and (not self.plan['bypass'] or self.bypass_pass)

        def extend_path(self, now):
            new=self.selected_steps()
            seed=vc.SopFlowEngine(new,self.config)
            previous={s['id']:s for s in self.steps}
            self.steps_cfg=new;self.steps=[previous.get(s['id'],s) for s in seed.steps]
            self.completed_ts=None;self.expected_since_ts=now
            self.switch_since=None;self.candidate=None;self.candidate_count=0;self.candidate_since=None

        def update(self,rules,now_ts=None):
            with self._lock:
                now=time.time() if now_ts is None else float(now_ts)
                route=next((r['routing'] for r in rules if r.get('group_type')=='routing'),None)
                self.route=copy.deepcopy(route or {'schema':2,'state':'INVALID','errors':['缺少流程比對結果']})
                if not route or route.get('state')=='INVALID':
                    self._raise_alarm('FLOW_INVALID','流程設定或樣板異常',now_ts=now)
                    return self.summary(now)
                self.bypass_pass=bool(self.plan['bypass'] and rules[0].get('pass'))
                super().update([r for r in rules if r.get('group_type')!='routing'],now_ts)
                if self.plan['frontier'] and self.prefix_complete() and not self.alarm['active'] and not self.correction:
                    switch,path=self.plan['frontier']
                    if self.switch_since is None:self.switch_since=now
                    o=route.get('switch_observation')
                    if o and o['switch_id']==switch['id'] and o['state']=='SELECTED':
                        if self.candidate!=o['case_id']:
                            self.candidate=o['case_id'];self.candidate_count=0;self.candidate_since=now
                        self.candidate_count+=1
                        if self.candidate_count>=switch['min_consecutive_hits'] and (now-self.candidate_since)*1000>=switch['hold_ms']:
                            if self.candidate == FAIL_ID:
                                self._raise_alarm('NO_MATCH','未符合任何分支',now_ts=now)
                                return self.summary(now)
                            self.decisions[switch['id']]=self.candidate
                            self.plan=resolve(self.cache.routing['nodes'],self.decisions)
                            self.extend_path(now)
                            self._set_state('RUNNING')
                    else:
                        self.candidate=None;self.candidate_count=0;self.candidate_since=None
                    if self.plan['frontier'] and self.switch_since is not None and switch['timeout_sec'] and now-self.switch_since>=switch['timeout_sec']:
                        self._raise_alarm('SWITCH_TIMEOUT','條件分流逾時：'+' / '.join(path),now_ts=now)
                return self.summary(now)

        def summary(self,now_ts=None):
            result=super().summary(now_ts)
            route=copy.deepcopy(self.route)
            route.update(trace=copy.deepcopy(self.plan['trace']),locked=bool(self.decisions),action='bypass' if self.plan['bypass'] else 'inspect',current_switch_id=None,current_path=[])
            if self.plan['trace']:
                last=self.plan['trace'][-1];route.update(branch_key=last['case_id'],branch_name=last['case_name'])
            if self.plan['frontier'] and self.prefix_complete():
                switch,path=self.plan['frontier']
                route.update(current_switch_id=switch['id'],current_path=path,confirmation_hits=self.candidate_count)
                result.update(current_step_id=0,current_step_name='條件分流：'+' / '.join(path),complete=False,steps_complete=False)
            elif self.plan['bypass']:
                route['state']='SELECTED' if self.bypass_pass else 'UNKNOWN'
                result.update(complete=self.bypass_pass and not self.alarm['active'],steps_complete=self.bypass_pass,
                              current_step_name='免檢放行' if self.bypass_pass else '等待免檢條件確認',progress_pct=100 if self.bypass_pass else 0)
            if self.alarm.get('active') and self.alarm.get('code')=='NO_MATCH' and self.plan['frontier']:
                n,here=self.plan['frontier']
                route['trace'].append(dict(switch_id=n['id'],switch_name=n['name'],case_id=FAIL_ID,
                                           case_name='FAIL',path=here+['FAIL']))
                route.update(state='REJECTED',action='fail',branch_key=FAIL_ID,branch_name='FAIL',
                             disposition='FAIL',current_switch_id=None,reason='NO_MATCH')
                result.update(complete=False,steps_complete=False,current_step_name='未符合任何分支')
            if self.plan['frontier']:result['progress_pct']=min(result['progress_pct'],99)
            for st,cfg in zip(result['steps'],self.steps_cfg):
                st.update(node_id=cfg['node_id'],path=cfg['path'],display_no=cfg['display_no'],name=' / '.join(cfg['path']))
            result['routing']=route
            return result

        def finish(self,now_ts=None):
            if self.plan['frontier'] and self.prefix_complete():
                self._raise_alarm('SWITCH_UNRESOLVED','流程尚有未完成的條件分流',now_ts=now_ts)
                return self.summary(now_ts)
            return super().finish(now_ts)

        def acknowledge_alarm(self):
            self.switch_since=None;self.candidate=None;self.candidate_count=0;self.candidate_since=None
            return super().acknowledge_alarm()

        def interrupt(self,reason='SOURCE_INTERRUPTED'):
            if reason=='SOURCE_INTERRUPTED':return self.reset(reason)
            self.candidate=None;self.candidate_count=0;self.candidate_since=None;self.bypass_pass=False
            return super().interrupt(reason)

    return StructuredEngine()


def register(app,base,edge):
    from flask import jsonify,request,send_from_directory
    import conditional_flow as cf
    import packaging_cycle as pc

    def page():
        return send_from_directory('static','flow_studio.html' if request.args.get('legacy')=='1' else 'structured_flow.html')
    app.view_functions['flow_studio_page']=page

    @app.route('/api/products/<int:pid>/structured-definition',methods=['GET','POST'])
    def definition(pid):
        with edge.control_lock:
            db=base.get_db()
            try:
                db.execute('BEGIN IMMEDIATE' if request.method=='POST' else 'BEGIN')
                if not db.execute('SELECT id FROM products WHERE id=?',(pid,)).fetchone():return jsonify(error='找不到設定'),404
                revision=db.execute('SELECT revision FROM runtime_revisions WHERE product_id=?',(pid,)).fetchone()
                revision=revision[0] if revision else 0
                pack=pc.load_settings(db,pid)
                if request.method=='GET':
                    nodes,source=hydrate(cf.load(db,pid),base._load_inspection_items(db,pid,False),pack)
                    return jsonify(nodes=nodes,source=source,revision=revision,config=base._load_sop_config(db,pid),packaging=pack,
                                   final_logic_mode=base._get_product_final_logic_mode(db,pid))
                if edge.cfg.product_id==pid and (getattr(edge,'di_cycle',None) or edge.inspection_active() or edge.status().get('recording') or edge.packaging and edge.packaging.cycle_id):
                    return jsonify(error='請先結束目前檢測並停止錄影，再修改流程'),409
                data=request.get_json(silent=True)
                if not isinstance(data,dict):raise ValueError('設定格式錯誤')
                if data.get('expected_revision')!=revision:return jsonify(error='設定已被修改，請重新載入'),409
                config=data.get('config');pack=data.get('packaging')
                if not isinstance(config,dict) or not isinstance(pack,dict):raise ValueError('流程與觸發設定不可省略')
                routing,steps=compile_tree(db,pid,data.get('nodes'),config,pack)
                all_nodes=list(walk(routing['nodes']))
                pack={**pack,'final_step_numbers':[n['step_no'] for n in all_nodes if n['type']=='check' and n['final_visible']],
                      'global_ng_step_numbers':[n['step_no'] for n in all_nodes if n['type']=='check' and n.get('global_ng')]}
                pack=pc.validate_settings(db,pid,pack,steps,bool(config.get('enabled')))
                result=base._save_inspection_items_data(db,pid,dict(steps=steps,final_logic_mode=data.get('final_logic_mode','ALL')))
                config=base._save_sop_config(db,pid,config)
                cf.save(db,pid,routing);pc.save_settings(db,pid,pack);db.commit()
                return jsonify(result)
            except (ValueError,TypeError,KeyError,OverflowError) as exc:
                db.rollback();return jsonify(error=str(exc)),400
            finally:db.close()

    @app.post('/api/products/<int:pid>/structured-sequence-test')
    def sequence_test(pid):
        data=request.get_json(silent=True) or {}
        frames=data.get('frames') if isinstance(data,dict) else None
        interval=data.get('interval_ms',200) if isinstance(data,dict) else 0
        if not isinstance(frames,list) or not 1<=len(frames)<=60 or any(not isinstance(f,str) for f in frames) or sum(map(len,frames))>64_000_000:
            return jsonify(error='請提供 1 至 60 張依序圖片，總量不得超過 64 MB'),400
        if type(interval) is not int or not 20<=interval<=10000:return jsonify(error='圖片間隔須為 20 至 10000 ms'),400
        mgr=base.vc.CacheManager(base.DB_PATH,pid)
        if not mgr.initial_load():return jsonify(error='設定無法載入'),400
        cache=mgr.get()
        config=base.vc.load_product_sop_config(base.DB_PATH,pid)
        if not config.get('enabled'):return jsonify(error='目前為單張模式，請使用圖片試跑'),400
        engine=cf.make_engine(cache,cache.inspection_items,config) if cache.routing.get('enabled') else base.vc.SopFlowEngine(cache.inspection_items,config)
        cache.sequence_engine=engine
        engine.reset(now_ts=1000.)
        product=base._load_product_dict(pid)
        trace=[]
        for index,encoded in enumerate(frames):
            try:frame=base.b64_to_cv2(encoded)
            except Exception:frame=None
            if frame is None or frame.shape[0]*frame.shape[1]>25_000_000:return jsonify(error=f'第 {index+1} 張圖片無效或過大'),400
            frame=base._prepare_frame(frame,product)
            base.vc.run_inference(frame,cache,method=edge._method(),draw_vis=False)
            summary=engine.update(cache.last_rule_results,now_ts=1000+index*interval/1000)
            trace.append(dict(frame=index+1,summary=summary))
        if mgr._db_version()!=mgr._version:return jsonify(error='試跑期間設定已更新'),409
        return jsonify(scope='saved_sequence_no_trigger_no_io',trace=trace,revision=mgr._version)
