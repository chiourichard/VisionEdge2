"""Actual matching, stored trees, sequential switches and legacy compatibility."""
import copy
import json
import os
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import conditional_flow_test as fixture
import structured_flow as sf
import server as base
import edge_runtime as er


class StructuredTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.RoutingTests();self.f.setUp()
        self.client,self.pid=self.f.client,self.f.pid
        self.serial=0

    def tearDown(self):self.f.tearDown()
    def ident(self):self.serial+=1;return 'n'+str(self.serial)
    def check(self,which,name=None):
        step=copy.deepcopy(self.f.data['steps'][which]);step['name']=name or step['name']
        return dict(id=self.ident(),type='check',step=step,final_visible=True,global_ng=False)
    def case(self,name,region,nodes):
        return dict(id=self.ident(),name=name,region_ids=[self.f.ids[region]],logic='ALL',nodes=nodes)
    def switch(self,cases,name='外觀分流',**kw):
        return dict(id=self.ident(),type='switch',name=name,min_consecutive_hits=1,hold_ms=0,timeout_sec=0,cases=cases,**kw)
    def bypass(self):return dict(id=self.ident(),type='bypass')
    def payload(self,nodes,sequence=True,pack=None):
        d=self.client.get(f'/api/products/{self.pid}/structured-definition').json
        return dict(nodes=nodes,expected_revision=d['revision'],config={**self.f.data['config'],'enabled':sequence,'alarm_on_skip':True,'strict_order':True},packaging=pack or {'enabled':False},final_logic_mode='ALL')
    def save(self,nodes,sequence=True,pack=None):
        data=self.payload(nodes,sequence,pack)
        result=self.client.post(f'/api/products/{self.pid}/structured-definition',json=data)
        self.assertEqual(result.status_code,200,result.json)
        return self.client.get(f'/api/products/{self.pid}/structured-definition').json
    def engine(self):
        mgr=base.vc.CacheManager(base.DB_PATH,self.pid);self.assertTrue(mgr.initial_load());cache=mgr.get()
        cfg=base.vc.load_product_sop_config(base.DB_PATH,self.pid)
        engine=sf.make_engine(cache,cache.inspection_items,cfg);engine.reset(now_ts=1000)
        return cache,engine
    def run_frame(self,cache,engine,frame,n=1):
        for _ in range(n):
            self.time=getattr(self,'time',1000)+.2
            base.vc.run_inference(frame,cache,draw_vis=False)
            summary=engine.update(cache.last_rule_results,now_ts=self.time)
        return summary
    def entry(self):
        return [self.switch([self.case('A','A',[self.check(0),self.check(1)]),self.case('B','B',[self.check(2)]),self.case('免檢','C',[self.bypass()])])]

    def default_bypass_switch(self):
        switch = self.entry()[0]
        switch['cases'].pop()
        switch.update(no_match_action='bypass', fallback_presence_id=self.f.ids['presence'])
        return switch

    def test_default_bypass_requires_presence_and_valid_unique_routing(self):
        switch = self.default_bypass_switch()
        switch['cases'][0]['region_ids'].append(self.f.ids['detail1'])
        switch['cases'][0]['logic'] = 'ANY'
        saved = self.save([switch], sequence=False)
        self.assertEqual(saved['nodes'][0]['fallback_presence_id'], self.f.ids['presence'])
        cache = self.f.cache()
        for frame, expected in ((self.f.c, True), (self.f.empty, False), (self.f.a, False)):
            passed, route, _ = self.f.infer(frame, cache)
            self.assertEqual(passed, expected, route)
            if expected:
                self.assertEqual(route['branch_key'], sf.DEFAULT_BYPASS_ID)
            if frame is self.f.a:
                self.assertEqual(route['action'], 'inspect')
        cache.regions = [r for r in cache.regions if r['id'] != self.f.ids['B']]
        passed, route, _ = self.f.infer(self.f.c, cache)
        self.assertFalse(passed)
        self.assertEqual(route['state'], 'INVALID')
        switch['cases'][1]['region_ids'] = [self.f.ids['A']]
        self.save([switch], sequence=False)
        passed, route, _ = self.f.infer(self.f.a)
        self.assertFalse(passed)
        self.assertEqual(route['state'], 'CONFLICT')

    def test_default_bypass_sequence_rechecks_current_frame(self):
        switch = self.default_bypass_switch()
        switch['min_consecutive_hits'] = 2
        self.save([switch])
        cache, engine = self.engine()
        self.assertFalse(self.run_frame(cache, engine, self.f.c)['complete'])
        self.assertFalse(self.run_frame(cache, engine, self.f.empty)['complete'])
        self.assertFalse(self.run_frame(cache, engine, self.f.c)['complete'])
        self.assertTrue(self.run_frame(cache, engine, self.f.c, 2)['complete'])
        self.assertFalse(self.run_frame(cache, engine, self.f.a)['complete'])
        self.assertFalse(self.run_frame(cache, engine, self.f.empty)['complete'])

    def test_default_bypass_validation_and_presence_reference(self):
        switch = self.default_bypass_switch()
        api = f'/api/products/{self.pid}/structured-definition'
        no_presence = {**switch, 'fallback_presence_id': 0}
        for nodes in ([no_presence], [self.check(0), switch]):
            self.assertEqual(self.client.post(api, json=self.payload(nodes)).status_code, 400)
        self.save([switch])
        self.assertIn(self.f.ids['presence'], sf.region_references(self.f.cache().routing))
        self.save([{**switch, 'no_match_action': 'wait'}], sequence=False)
        self.assertFalse(self.f.infer(self.f.c)[0])

    def direct(self):
        s = self.default_bypass_switch()
        s.update(no_match_action='direct_bypass')
        return s

    def test_direct_routes_and_stale_presence(self):
        s = self.direct()
        saved = self.save([s, self.check(1)], sequence=False)
        self.assertNotIn('fallback_presence_id', saved['nodes'][0])
        cache = self.f.cache()
        self.assertNotIn(self.f.ids['presence'], sf.region_references(cache.routing))
        for frame in (self.f.empty, self.f.c):
            ok, route, rules = self.f.infer(frame, cache)
            self.assertTrue(ok)
            self.assertEqual(route['disposition'], 'BYPASS')
            self.assertEqual(len(rules), 1)
        for frame, name in ((self.f.a,'A'), (self.f.b,'B')):
            ok, route, _ = self.f.infer(frame, cache)
            self.assertEqual(route['branch_name'], name)
            self.assertEqual(route['action'], 'inspect')
        self.assertFalse(self.f.infer(self.f.a,cache)[0])

    def test_direct_invalid_or_conflict(self):
        s = self.direct()
        self.save([s], False)
        cache = self.f.cache()
        with patch.object(base.vc,'_match_one_template',return_value={'score':float('nan'),'pass':False}):
            self.assertEqual(self.f.infer(self.f.empty,cache)[1]['state'],'INVALID')
        cache.regions = [r for r in cache.regions if r['id']!=self.f.ids['B']]
        ok, route, _ = self.f.infer(self.f.empty,cache)
        self.assertFalse(ok)
        self.assertEqual(route['state'],'INVALID')
        s['cases'][1]['region_ids']=[self.f.ids['A']]
        self.save([s],False)
        ok, route, _ = self.f.infer(self.f.a)
        self.assertFalse(ok)
        self.assertEqual(route['state'],'CONFLICT')

    def test_direct_sequence(self):
        s = self.direct()
        del s['fallback_presence_id']
        s.update(min_consecutive_hits=2,hold_ms=300)
        self.save([s])
        cache, engine = self.engine()
        for frame in (self.f.c,self.f.a,self.f.empty,self.f.empty,self.f.empty):
            self.assertFalse(self.run_frame(cache,engine,frame)['complete'])
        self.assertTrue(self.run_frame(cache,engine,self.f.empty)['complete'])
        self.assertFalse(self.run_frame(cache,engine,self.f.b)['complete'])
        engine.reset()
        self.assertEqual(self.run_frame(cache,engine,self.f.a,4)['routing']['trace'][0]['case_name'],'A')
        self.assertFalse(self.run_frame(cache,engine,self.f.empty,5)['complete'])

    def test_direct_nested_and_validation(self):
        s = self.direct()
        api = f'/api/products/{self.pid}/structured-definition'
        for nodes in ([self.check(0),s],[{**s,'no_match_action':'typo'}],[{**s,'cases':[]}]):
            self.assertEqual(self.client.post(api,json=self.payload(nodes)).status_code,400)
        outer = self.switch([self.case('outer','C',[s])])
        self.save([outer],False)
        self.assertTrue(self.f.infer(self.f.c)[0])
        self.assertFalse(self.f.infer(self.f.empty)[0])

    def test_read_only_migration_clones_shared_steps(self):
        self.f.data['routing']['branches'][1]['step_numbers']=[1,2,3];self.f.save()
        before=self.client.get(f'/api/products/{self.pid}/sop-definition').json
        d=self.client.get(f'/api/products/{self.pid}/structured-definition').json
        self.assertEqual(d['source'],'legacy_branches')
        cases=d['nodes'][0]['cases']
        self.assertNotEqual(cases[0]['nodes'][0]['id'],cases[1]['nodes'][0]['id'])
        cases[0]['nodes'][0]['step']['name']='A changed'
        self.assertNotEqual(cases[1]['nodes'][0]['step']['name'],'A changed')
        self.assertEqual(before,self.client.get(f'/api/products/{self.pid}/sop-definition').json)

    def test_entry_a_b_multi_step_and_bypass(self):
        self.save(self.entry())
        cache,engine=self.engine()
        s=self.run_frame(cache,engine,self.f.a);self.assertFalse(s['complete'])
        self.assertEqual(s['routing']['trace'][0]['case_name'],'A')
        s=self.run_frame(cache,engine,self.f.good,3);self.assertEqual(s['done_count'],1)
        s=self.run_frame(cache,engine,self.f.full,3);self.assertTrue(s['complete'],s)
        self.assertEqual(len(s['steps']),2)
        engine.reset();s=self.run_frame(cache,engine,self.f.b,4);self.assertTrue(s['complete'],s);self.assertEqual(len(s['steps']),1)
        engine.reset();s=self.run_frame(cache,engine,self.f.c,2);self.assertTrue(s['complete']);self.assertEqual(s['routing']['action'],'bypass')
        s=self.run_frame(cache,engine,self.f.empty);self.assertFalse(s['complete'])

    def test_middle_switch_waits_until_prior_step_and_rejoins(self):
        middle=self.switch([self.case('有標記','detail1',[self.check(1)]),self.case('另一規格','B',[self.check(2)])],name='局部規格')
        common=self.check(0,'共同最終確認')
        self.save([self.check(0,'前置檢查'),middle,common])
        cache,engine=self.engine()
        # A B feature is not consumed before the prefix finishes.
        s=self.run_frame(cache,engine,self.f.b,3);self.assertEqual(s['routing']['trace'],[]);self.assertFalse(s['complete'])
        s=self.run_frame(cache,engine,self.f.good,3);self.assertEqual(len(s['routing']['trace']),1);self.assertFalse(s['complete'])
        s=self.run_frame(cache,engine,self.f.full,3)
        # Final common check needs its own sequential confirmation, not a branch PASS.
        self.assertTrue(s['done_count']>=2)
        s=self.run_frame(cache,engine,self.f.full,3);self.assertTrue(s['complete'],s)
        self.assertEqual(s['steps'][-1]['node_id'],common['id']);self.assertEqual(len(s['steps']),3)

    def test_nested_switch_has_independent_locks_and_correct_path(self):
        nested=self.switch([self.case('規格 X','detail1',[self.check(1)]),self.case('規格 Y','bad',[self.check(0)])],name='接頭形式')
        root=self.switch([self.case('A','A',[self.check(0),nested]),self.case('B','B',[self.check(2)])])
        self.save([root])
        cache,engine=self.engine();self.run_frame(cache,engine,self.f.good,6)
        s=self.run_frame(cache,engine,self.f.full,4)
        self.assertTrue(s['complete'],s);self.assertEqual([t['case_name'] for t in s['routing']['trace']],['A','規格 X'])
        # Once selected, a later B frame cannot change either choice.
        s=self.run_frame(cache,engine,self.f.b);self.assertEqual([t['case_name'] for t in s['routing']['trace']],['A','規格 X'])
        engine.interrupt();self.assertEqual(engine.decisions,{})

    def test_conflict_unknown_and_timeout_no_pass(self):
        sw=self.switch([self.case('one','A',[self.check(0)]),self.case('two','A',[self.check(1)])])
        sw['timeout_sec']=.5
        self.save([sw]);cache,engine=self.engine()
        s=self.run_frame(cache,engine,self.f.full,5)
        self.assertFalse(s['complete']);self.assertEqual(s['routing']['state'],'CONFLICT');self.assertEqual(s['alarm']['code'],'SWITCH_TIMEOUT');self.assertFalse(engine.decisions)
        engine.reset();s=self.run_frame(cache,engine,self.f.empty,5)
        self.assertFalse(s['complete']);self.assertEqual(s['routing']['state'],'UNKNOWN');self.assertTrue(s['alarm']['active'])

    def test_selection_requires_consecutive_hits(self):
        nodes=self.entry();nodes[0]['min_consecutive_hits']=3;self.save(nodes);cache,engine=self.engine()
        self.run_frame(cache,engine,self.f.a,2);self.assertFalse(engine.decisions)
        self.run_frame(cache,engine,self.f.empty);self.run_frame(cache,engine,self.f.a,2);self.assertFalse(engine.decisions)
        self.run_frame(cache,engine,self.f.a);self.assertTrue(engine.decisions)

    def test_unselected_ng_does_not_affect_active_path(self):
        self.save(self.entry(),False)
        cache=self.f.cache();passed,_,_=base.vc.run_inference(self.f.full,cache,draw_vis=False)
        self.assertTrue(passed);self.assertFalse(any(r.get('hard_reject') for r in cache.last_rule_results))
        passed,_,_=base.vc.run_inference(self.f.bad,cache,draw_vis=False)
        self.assertFalse(passed);self.assertTrue(any(r.get('hard_reject') for r in cache.last_rule_results))

    def test_missing_detail_cannot_become_bypass(self):
        self.save(self.entry(),False);cache=self.f.cache()
        passed,_,_=base.vc.run_inference(self.f.a,cache,draw_vis=False)
        self.assertFalse(passed);self.assertEqual(cache.last_route['trace'][0]['case_name'],'A')

    def test_common_tail_required_and_empty_case_continues(self):
        tail=self.check(1,'共同檢查')
        sw=self.switch([self.case('A','A',[]),self.case('B','B',[self.check(2)])])
        self.save([sw,tail]);cache,engine=self.engine()
        s=self.run_frame(cache,engine,self.f.a,4);self.assertFalse(s['complete']);self.assertEqual(s['steps'][0]['node_id'],tail['id'])
        s=self.run_frame(cache,engine,self.f.full,3);self.assertTrue(s['complete'])

    def test_invalid_graphs_rollback(self):
        before=self.client.get(f'/api/products/{self.pid}/sop-definition').json
        examples=[]
        duplicate=self.check(0);examples.append([duplicate,copy.deepcopy(duplicate)])
        examples.append([self.check(0),self.switch([self.case('A','A',[self.bypass()])])])
        examples.append([self.switch([self.case('A','A',[])])])
        bad=self.entry();bad[0]['cases'][0]['region_ids']=[];examples.append(bad)
        too_deep=self.check(0)
        for _ in range(4):too_deep=self.switch([self.case('A','A',[too_deep])])
        examples.append([too_deep])
        for nodes in examples:
            r=self.client.post(f'/api/products/{self.pid}/structured-definition',json=self.payload(nodes))
            self.assertEqual(r.status_code,400,r.json)
            self.assertEqual(before,self.client.get(f'/api/products/{self.pid}/sop-definition').json)

    def test_snapshot_and_sequence_test_do_not_mutate(self):
        self.save(self.entry());before=self.client.get(f'/api/products/{self.pid}/structured-definition').json
        frames=[self.f.a]*2+[self.f.good]*4+[self.f.full]*5
        r=self.client.post(f'/api/products/{self.pid}/structured-sequence-test',json={'frames':[base.cv2_to_b64(x) for x in frames],'interval_ms':200})
        self.assertEqual(r.status_code,200,r.json);self.assertTrue(r.json['trace'][-1]['summary']['complete'])
        self.assertEqual(before,self.client.get(f'/api/products/{self.pid}/structured-definition').json)

    def test_linear_save_uses_legacy_matcher_and_engine(self):
        nodes=[self.check(0),self.check(1)];self.save(nodes,False)
        cache=self.f.cache();self.assertFalse(cache.routing['enabled'])
        self.assertTrue(base.vc.run_inference(self.f.full,cache,draw_vis=False)[0])
        self.assertFalse(base.vc.run_inference(self.f.a,cache,draw_vis=False)[0])
        self.save(nodes,True)
        runtime=er.EdgeRuntime(base,self.f.root/'edge.ini');runtime.cfg.product_id=self.pid;runtime._prepare_inference()
        try:self.assertEqual(type(runtime.engine),base.vc.SopFlowEngine)
        finally:runtime._release_inference()
        r=self.client.post(f'/api/products/{self.pid}/structured-sequence-test',json={'frames':[base.cv2_to_b64(x) for x in [self.f.good]*4+[self.f.full]*5],'interval_ms':200})
        self.assertEqual(r.status_code,200,r.json);self.assertTrue(r.json['trace'][-1]['summary']['complete'])

    def test_stable_ids_survive_reordering_and_no_shared_step_settings(self):
        a=self.check(0,'A only');b=self.check(0,'B only')
        nodes=[self.switch([self.case('A','A',[a]),self.case('B','B',[b])])]
        saved=self.save(nodes)
        a2,b2=[c['nodes'][0] for c in saved['nodes'][0]['cases']]
        self.assertNotEqual(a2['step']['id'],b2['step']['id'])
        a2['step']['hold_ms']=900
        saved['nodes'][0]['cases'].reverse();result=self.save(saved['nodes'])
        checks={n['id']:n for n in sf.walk(result['nodes']) if n['type']=='check'}
        self.assertEqual(checks[a['id']]['step']['hold_ms'],900);self.assertNotEqual(checks[b['id']]['step']['hold_ms'],900)

    def test_legacy_edit_api_cannot_destroy_structured_tree(self):
        self.save(self.entry())
        r=self.client.post(f'/api/products/{self.pid}/sop-definition',json=self.f.data)
        self.assertEqual(r.status_code,409)

    def test_unresolved_switch_cannot_finish_as_pass(self):
        sw=self.switch([self.case('B','B',[self.check(2)])])
        self.save([self.check(0),sw]);cache,engine=self.engine()
        self.run_frame(cache,engine,self.f.good,3)
        result=engine.finish();self.assertFalse(result['complete']);self.assertEqual(result['alarm']['code'],'SWITCH_UNRESOLVED')

    def test_ng_before_switch_blocks_selection_until_acknowledged(self):
        self.save([self.check(0),self.switch([self.case('A','A',[self.check(1)])])])
        cache,engine=self.engine();s=self.run_frame(cache,engine,self.f.bad,3)
        self.assertTrue(s['alarm']['active']);self.run_frame(cache,engine,self.f.good,4);self.assertFalse(engine.decisions)
        engine.acknowledge_alarm();s=self.run_frame(cache,engine,self.f.good,2);self.assertTrue(engine.decisions)
        self.assertFalse(s['complete'])

    def test_occlusion_resets_partial_switch_confirmation(self):
        nodes=self.entry();nodes[0]['min_consecutive_hits']=3
        self.save(nodes);cache,engine=self.engine()
        self.run_frame(cache,engine,self.f.a,2);engine.interrupt('PACKAGING_OCCLUDED')
        self.run_frame(cache,engine,self.f.a,2);self.assertFalse(engine.decisions)
        self.run_frame(cache,engine,self.f.a);self.assertTrue(engine.decisions)

    def test_unused_switch_samples_not_evaluated_early(self):
        sw=self.switch([self.case('B','B',[self.check(2)])])
        self.save([self.check(0),sw]);cache,engine=self.engine()
        cache.regions=[r for r in cache.regions if r['id']!=self.f.ids['B']]
        s=self.run_frame(cache,engine,self.f.a);self.assertFalse(s['alarm']['active'])
        s=self.run_frame(cache,engine,self.f.good,4)
        self.assertEqual(s['alarm']['code'],'FLOW_INVALID');self.assertFalse(s['complete'])

    def test_owned_conditions_block_label_deletion_and_version_invalidates(self):
        self.save(self.entry())
        label=next(x for x in self.client.get(f'/api/products/{self.pid}/label-library').json['items'] if x['id']==self.f.ids['C'])
        r=self.client.delete(f"/api/products/{self.pid}/label-library/{label['id']}",json={'version':label['version']})
        self.assertEqual(r.status_code,409)
        runtime=er.EdgeRuntime(base,self.f.root/'edge.ini');runtime.cfg.product_id=self.pid;runtime._prepare_inference()
        try:
            self.save(self.entry());self.assertFalse(runtime._process_inference(self.f.c)[1]);self.assertTrue(runtime.definition_pending)
        finally:runtime._release_inference()

    def test_nested_cycles_io_and_recording(self):
        class Transport:
            invert=False
            high=False
            def __init__(self):self.pulses=[]
            def read_di1_3_raw(self):return [self.high,False,False]
            def pulse_do(self,channel,duration):self.pulses.append(channel)
            def close(self):pass
        transport=Transport();self.transport=transport
        self.with_recording=True
        old_records=er.EDGE_RECORD_DIR;er.EDGE_RECORD_DIR=self.f.root/'recordings';er.EDGE_RECORD_DIR.mkdir()
        try:
            with patch('external_devices.make_client',return_value=transport):
                self.test_visual_cycles_include_nested_paths_and_final_evidence()
            self.assertEqual(transport.pulses,[1,1,2])
            clips=list(er.EDGE_RECORD_DIR.glob('*.mp4'));self.assertEqual(len(clips),3)
            for clip in clips:
                cap=cv2.VideoCapture(str(clip));ok,_=cap.read();cap.release();self.assertTrue(ok,clip.name)
        finally:er.EDGE_RECORD_DIR=old_records
        before=self.client.get(f'/api/products/{self.pid}/structured-definition').json
        r=self.client.post(f'/api/products/{self.pid}/structured-definition',json={**before,'expected_revision':-1})
        self.assertEqual(r.status_code,409)

    def test_visual_cycles_include_nested_paths_and_final_evidence(self):
        nodes=self.entry()
        inner=self.switch([self.case('有接頭','detail1',[self.check(1)]),self.case('另一接頭','B',[self.check(2)])],name='中途接頭形式')
        nodes[0]['cases'][0]['nodes']=[self.check(0),inner]
        pack=dict(enabled=True,mode='box',vacant_region_id=self.f.ids['vacant'],ready_region_id=self.f.ids['ready'],presence_region_id=self.f.ids['presence'],margin=2,stable_sec=.3,final_sec=.3)
        if getattr(self,'with_recording',False):
            pack['workflow_recording']=dict(enabled=True,mode='end',seconds=10,**{'pass':True,'fail':True})
            pack['workflow_io']=dict(enabled=True,host='127.0.0.1',port=502,start_di=1,pass_do=1,fail_do=2,pulse_ms=50,invert=False,result_at='removed')
        self.save(nodes,True,pack)
        runtime=er.EdgeRuntime(base,self.f.root/'edge.ini');runtime.cfg.product_id=self.pid;runtime.cfg.min_free_mb=0;runtime._prepare_inference()
        clock=[0.];runtime.packaging.now_fn=lambda:clock[0]
        def run(frame,n=6):
            if hasattr(self,'transport'):
                self.transport.high=frame is self.f.ready;time.sleep(.15)
            for _ in range(n):clock[0]+=.2;out=runtime._process_inference(frame)
            return out
        try:
            for image in [self.f.empty,self.f.ready,self.f.a,self.f.good,self.f.full]:run(image)
            self.assertEqual(runtime.packaging.state,'READY_TO_REMOVE',runtime.packaging.summary())
            run(self.f.empty);self.assertEqual(runtime.packaging.last_result,'OK')
            run(self.f.ready);run(self.f.c);self.assertEqual(runtime.packaging.state,'READY_TO_REMOVE',runtime.packaging.summary())
            run(self.f.empty);self.assertEqual(runtime.packaging.last_result,'OK')
            run(self.f.ready);run(self.f.a);run(self.f.empty);self.assertEqual(runtime.packaging.last_result,'INCOMPLETE')
            from packaging_cycle import CycleJournal
            with CycleJournal(self.f.root/'packaging_history.sqlite3').connect() as db:
                terminal=[json.loads(r[0]) for r in db.execute("SELECT metadata FROM events WHERE kind='REMOVED'")]
                self.assertEqual(len(terminal),3);self.assertEqual(terminal[0]['sop']['routing']['trace'][0]['case_name'],'A')
                self.assertEqual(len(terminal[0]['sop']['routing']['trace']),2)
            if hasattr(self,'transport'):
                time.sleep(.4);self.assertFalse(runtime.last_warning,runtime.last_warning)
        finally:runtime._release_inference()


if __name__=='__main__':unittest.main(verbosity=2)
