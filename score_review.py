"""Bounded, read-only score journal. Inference publishes fresh rule dictionaries.
Never retain frames, templates, or a reference to the runtime."""
import threading
import time
import uuid


class ScoreReview:
    def __init__(self):
        self.lock=threading.Lock()
        self.version=0
        self.clear()

    def clear(self):
        with self.lock:
            self.rounds=[]; self.snapshot=None
            self.version+=1

    def capture(self,rt,rows,rules,sop,snapshot=False):
        sop=sop or {}
        pack=sop.get('packaging') or {}
        if rt.definition_pending or pack.get('state') in ('WAIT_READY','WAIT_CLEAR','FAULT') or pack.get('pause_reason'):
            return
        mode=getattr(rt.trigger_io,'mode','')
        seq=sop.get('session_id')
        if not rows and not rules and not sop.get('routing'):
            return
        stamp=time.time()
        # Single images have no SOP session. Each is an independent decision.
        key=(rt.cfg.product_id,rt.active_revision,seq or rt.infer_seq+1)
        route=sop.get('routing') or next((r['routing'] for r in rules if r.get('routing')),{})
        trace={t['switch_id']:t for t in route.get('trace',[])}
        steps=sop.get('steps',[])
        groups={r['id']:r for r in rules if r.get('id') is not None and r.get('items')}
        alarm=sop.get('alarm') or {}
        correction=sop.get('correction') or {}
        with self.lock:
            if snapshot:
                self.snapshot=dict(key=key,id=uuid.uuid4().hex,entries={},focus='',sealed=False,snapshot=True)
            elif not self.rounds or self.rounds[0]['key']!=key:
                self.rounds=[dict(key=key,id=uuid.uuid4().hex,entries={},focus='',sealed=False)]+self.rounds[:1]
            rec=self.snapshot if snapshot else self.rounds[0]
            if rec['sealed']:
                if not rec.get('reason') or alarm.get('active'):return
                rec['entries']={k:e for k,e in rec['entries'].items() if e.get('state')!='FAIL'}
            entries=rec['entries']
            rec.update(time=stamp,live=not seq and mode not in ('polling','feature'),focus='')
            source=next((r['routing'] for r in rules if r.get('routing')),route)
            observations=source.get('analysis_observations') or [source.get('switch_observation')]
            for ob in observations:
                if not ob:continue
                sid=ob['switch_id']
                event=trace.get(sid)
                name=ob.get('switch_name') or sid
                decisions=rec.setdefault('decisions',{})
                if decisions.get(sid,{}).get('locked'):
                    continue
                # Presence is measured only when all explicit branches miss.
                for k in [k for k,e in entries.items() if e.get('sid')==sid]:
                    del entries[k]
                cid=event['case_id'] if event else None
                from structured_flow import DEFAULT_BYPASS_ID, FAIL_ID, SKIP_ID
                outcome=ob['state']
                if event:
                    outcome='CHOSEN'
                    if cid==FAIL_ID:outcome='REJECTED'
                    elif cid==SKIP_ID:outcome='SKIP'
                    elif cid==DEFAULT_BYPASS_ID:
                        outcome='PRESENCE' if any(c['key']==cid and c['samples'] for c in ob['observations']) else 'DIRECT'
                    elif not any(c['key']==cid for c in ob['observations']):outcome='ELSE'
                    elif route.get('action')=='bypass' and event==route['trace'][-1]:outcome='BYPASS'
                decisions[sid]=dict(sid=sid,name=name,outcome=outcome,locked=bool(event),
                    errors=ob.get('errors',[]),selected=cid)

                for case in ob['observations']:
                    if not case.get('samples'):continue
                    ident='r:'+sid+':'+case['key']
                    invalid=any(r.get('error') or r.get('score') is None for r in case['samples'])
                    picked=cid==case['key']
                    if picked or (not event and case['matched']):rec['focus']=ident
                    entries[ident]=dict(title=name+' / '+case['name'],order=0,kind='route',
                        sid=sid,branch=case['name'],picked=picked,hits=sum(bool(r.get('pass')) for r in case['samples']),
                        state='INVALID' if invalid else 'MATCH' if case['matched'] else 'MISS',logic=case.get('logic','ALL'),
                        time=stamp,items=case['samples'],locked=bool(event))
                    if not rec['focus']:rec['focus']=ident
            if route.get('action')=='bypass' and trace:
                final=next(reversed(trace))
                if final in rec.get('decisions',{}):
                    rec['decisions'][final]['confirmed']=bool(sop.get('complete') if seq else route.get('disposition')=='BYPASS')
            if not seq:
                steps=[dict(id=r['id'],name=r.get('name',''),status='PASS' if r.get('pass') else 'FAIL') for r in groups.values()]
            for i,step in enumerate(steps,1):
                idx=step['id']
                k='s:'+str(idx)
                state=step['status']
                current=idx==sop.get('current_step_id')
                bad=alarm.get('active') and (idx in alarm.get('ng_step_ids',[]) or alarm.get('step_id')==idx)
                rule=groups.get(idx,{})
                correcting=idx in correction.get('affected',())
                if correcting:
                    state='NG' if idx in correction['ng_step_ids'] else 'PENDING'
                    if idx==correction['step_id']:rec['focus']=k
                if bad:state='FAIL'
                if (bad and idx==alarm.get('step_id')) or (current and not correction and not alarm.get('step_id')):rec['focus']=k
                if entries.get(k,{}).get('locked') and not bad and not correcting:continue
                active=correcting or not seq or current or state in ('DONE','FAIL','TIMEOUT','DETECTING') or rule.get('hard_reject')
                items=rule.get('items',[]) if active and not rule.get('watch_only') else []
                entries[k]=dict(title=step['name'],order=i,kind='step',state=state,
                    logic=rule.get('logic_mode',''),items=items,time=stamp if items else None,
                    locked=state in ('DONE','FAIL','TIMEOUT') and step.get('latch_when_done',True),
                    passed=rule.get('pass'),search=rule.get('items',[]))
            if not rec['focus'] and steps:rec['focus']='s:'+str(steps[-1]['id'])
            if not steps and not groups and rows:
                entries['raw']=dict(title='Label',order=1,kind='step',state='LIVE',logic='',items=rows,time=stamp)
            rec['sealed']=bool(sop.get('di_result') in ('PASS','FAIL') or
                (seq and not pack and (sop.get('complete') or alarm.get('active'))))
            rec['reason']=alarm.get('message','') if alarm.get('active') else ('等待人工確認' if correction.get('can_ack') else '等待有效檢測結果' if correction.get('invalid') else 'NG・等待修正') if correction else ''
            rec['path']=[t['case_name'] for t in route.get('trace',[])]
            self.version+=1

    def read(self,args):
        with self.lock:
            rounds=self.rounds+([self.snapshot] if self.snapshot else [])
            result=dict(version=self.version,rounds=[dict(id=r['id'],time=r['time'],live=r['live'],
                product=r['key'][0],revision=r['key'][1],snapshot=r.get('snapshot',False)) for r in rounds])
            if not rounds:return result
            rec=next((r for r in rounds if r['id']==args.get('round')),rounds[0])
            entries=dict(rec['entries'])
            focus=rec['focus']
            if args.get('panel'):
                result['decisions']=[dict(v) for v in rec.get('decisions',{}).values()]
                result['branches']=[dict(key=k,sid=e['sid'],name=e['branch'],picked=e['picked'],state=e['state'],
                    hits=e['hits'],total=len(e['items']),logic=e['logic']) for k,e in entries.items() if e.get('sid')]
                result['hasSteps']=any(e['kind']=='step' for e in entries.values())
                view=args.get('panel')
                if view not in ('route','step'):view='route' if focus.startswith('r:') else 'step'
                if not result['hasSteps']:view='route'
                if not result['branches']:view='step'
                result['view']=view
                entries={k:e for k,e in entries.items() if e['kind']==view}
                if view=='route' and focus not in entries:
                    last=result['decisions'][-1]['sid'] if result['decisions'] else None
                    options=[k for k,e in entries.items() if e['sid']==last]
                    focus=next((k for k in options if entries[k]['picked']),options[0] if options else '')

            result.update(id=rec['id'],reason=rec['reason'],path=rec['path'])
        if result.get('view')=='route':args={'step':args.get('branch')}
        q=(args.get('q') or '').strip().casefold()[:120]
        def matches(e):
            if not q:return True
            if q.isdecimal():return q==str(e['order'])
            return q in e['title'].casefold() or any(q in str(x.get('label','')).casefold() for x in e.get('search',e['items']))
        index=[dict(key=k,order=e['order'],title=e['title'],state=e['state']) for k,e in entries.items() if matches(e)]
        selected=args.get('step') or focus
        if not any(i['key']==selected for i in index):selected=index[0]['key'] if index else ''
        detail={k:v for k,v in entries.get(selected,{}).items() if k!='search'}
        result.update(index=index,selected=selected,detail=detail)
        return result
