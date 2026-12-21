"""Real OpenCV + SQLite + Flask + Edge cycle tests, no physical camera needed."""
import copy
import json
import tempfile
import unittest
import time
import uuid
import os
from flask import Flask
from unittest.mock import patch
from pathlib import Path

import cv2
import numpy as np
import visionedge_server as ve
import server as base
import edge_runtime as er
import conditional_flow as cf


class RoutingTests(unittest.TestCase):
    def setUp(self):
        test_tmp = Path(os.environ.get('VISIONEDGE_TEST_TMP', tempfile.gettempdir()))
        test_tmp.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix='branch-',dir=test_tmp)
        self.root = Path(self.tmp.name)
        self.old_db, self.old_dir = base.DB_PATH, er.EDGE_RUNTIME_DIR
        base.DB_PATH = str(self.root/'products.sqlite')
        er.EDGE_RUNTIME_DIR = self.root
        base.init_db(); base.init_stream_schema(); base.vc.ensure_runtime_revision(base.DB_PATH)
        self.client = ve.app.test_client()
        self.pid = self.client.post('/api/products', json={'serial':'routing-test'}).json['id']
        rng = np.random.default_rng(72)
        self.empty = rng.integers(0,255,(180,260,3),dtype=np.uint8)
        self.ready = self.empty.copy()
        self.ready[10:170,10:250] = rng.integers(0,255,(160,240,3),dtype=np.uint8)
        self.a, self.b, self.c = (self.ready.copy() for _ in range(3))
        for image in (self.a,self.b,self.c):
            image[40:65,30:55]=rng.integers(0,255,(25,25,3),dtype=np.uint8)
        self.good=self.a.copy();self.good[90:115,80:105]=rng.integers(0,255,(25,25,3),dtype=np.uint8)
        self.full=self.good.copy();self.full[90:115,150:175]=rng.integers(0,255,(25,25,3),dtype=np.uint8)
        self.bad=self.a.copy();self.bad[90:115,80:105]=rng.integers(0,255,(25,25,3),dtype=np.uint8)
        self.ids={}
        for name,img,x,y,w,h in [('A',self.a,30,40,25,25),('B',self.b,30,40,25,25),('C',self.c,30,40,25,25),
                ('detail1',self.good,80,90,25,25),('detail2',self.full,150,90,25,25),('bad',self.bad,80,90,25,25),
                ('vacant',self.empty,10,10,240,160),('ready',self.ready,20,30,170,100),('presence',self.ready,210,140,25,25)]:
            r=self.client.post(f'/api/products/{self.pid}/regions/append',json=dict(label=name,x=x,y=y,w=w,h=h,threshold=.99,search_margin=1,source_image_b64=base.cv2_to_b64(img)))
            self.assertEqual(r.status_code,200,r.json);self.ids[name]=r.json['region']['id']
        def step(name,ok,ng=None):
            return dict(name=name,enabled=True,required=True,min_consecutive_hits=2,hold_ms=1,
                        samples=[dict(source_region_id=self.ids[ok],sample_role='OK')]+([dict(source_region_id=self.ids[ng],sample_role='NG')] if ng else []))
        self.data=dict(config={'enabled':False},final_logic_mode='ALL',packaging={'enabled':False},
            steps=[step('detail1','detail1','bad'),step('detail2','detail2'),step('B check','B','A')],
            routing=dict(enabled=True,branches=[
                dict(key='a',name='A inspection',region_ids=[self.ids['A']],logic='ALL',action='inspect',step_numbers=[1,2]),
                dict(key='b',name='B inspection',region_ids=[self.ids['B']],logic='ALL',action='inspect',step_numbers=[3]),
                dict(key='c',name='Known bypass',region_ids=[self.ids['C']],logic='ALL',action='bypass',step_numbers=[])]))
        self.save()

    def tearDown(self):
        base.DB_PATH=self.old_db;er.EDGE_RUNTIME_DIR=self.old_dir
        self.tmp.cleanup()

    def save(self, data=None):
        r=self.client.post(f'/api/products/{self.pid}/sop-definition',json=data or self.data)
        self.assertEqual(r.status_code,200,r.json)

    def cache(self):
        mgr=base.vc.CacheManager(base.DB_PATH,self.pid);self.assertTrue(mgr.initial_load());return mgr.get()

    def infer(self,img,cache=None):
        cache=cache or self.cache()
        result=base.vc.run_inference(img,cache,draw_vis=True)
        return result[0],cache.last_route,cache.last_rule_results

    def test_selected_only_and_ng_isolation(self):
        passed,route,rules=self.infer(self.full)
        self.assertTrue(passed);self.assertEqual(route['branch_key'],'a')
        self.assertFalse(any(r.get('hard_reject') for r in rules))
        self.assertFalse(any(r.get('name')=='B check' for r in rules))

    def test_missing_detail_does_not_bypass(self):
        passed,route,_=self.infer(self.a)
        self.assertFalse(passed);self.assertEqual(route['branch_key'],'a');self.assertEqual(route['action'],'inspect')

    def test_selected_ng_rejects(self):
        passed,route,rules=self.infer(self.bad)
        self.assertFalse(passed);self.assertTrue(any(r.get('hard_reject') for r in rules))

    def test_known_bypass_positive_and_unknown(self):
        passed,route,_=self.infer(self.c)
        self.assertTrue(passed);self.assertEqual(route['disposition'],'BYPASS')
        for image in (self.empty,self.ready,np.zeros_like(self.ready)):
            passed,route,_=self.infer(image);self.assertFalse(passed);self.assertEqual(route['state'],'UNKNOWN')

    def test_conflict_never_picks_first(self):
        self.data['routing']['branches'][2]['region_ids']=[self.ids['A']];self.save()
        passed,route,_=self.infer(self.full)
        self.assertFalse(passed);self.assertEqual(route['state'],'CONFLICT');self.assertIsNone(route['branch_key'])

    def test_sequence_lock_reset_and_interrupt(self):
        cache=self.cache();engine=cf.make_engine(cache,cache.inspection_items,{'enabled':True})
        def run(image,t):
            self.infer(image,cache);return engine.update(cache.last_rule_results,now_ts=t)
        run(self.good,10);summary=run(self.good,10.2)
        self.assertEqual(summary['done_count'],1)
        summary=run(self.c,10.4)
        self.assertEqual(summary['routing']['branch_key'],'a');self.assertFalse(summary['complete'])
        run(self.full,10.6);summary=run(self.full,10.8)
        self.assertTrue(summary['complete'],summary)
        engine.reset();summary=run(self.c,11)
        self.assertTrue(summary['complete']);self.assertEqual(summary['routing']['action'],'bypass')
        self.assertTrue(engine.finish()['complete']);self.assertFalse(engine.summary()['alarm']['active'])
        summary=run(self.empty,11.2);self.assertFalse(summary['complete'])
        engine.interrupt();self.assertIsNone(cache.route_locked)
        summary=run(self.b,12);self.assertEqual(summary['routing']['branch_key'],'b')

    def test_atomic_invalid_references(self):
        before=self.client.get(f'/api/products/{self.pid}/sop-definition').json
        for mutate in ('missing_label','missing_step','empty_bypass','unassigned','auto_reset'):
            d=copy.deepcopy(self.data)
            if mutate=='missing_label':d['routing']['branches'][0]['region_ids']=[99999]
            if mutate=='missing_step':d['routing']['branches'][0]['step_numbers']=[99]
            if mutate=='empty_bypass':d['routing']['branches'][2]['region_ids']=[]
            if mutate=='unassigned':d['routing']['branches'][0]['step_numbers']=[1]
            if mutate=='auto_reset':d['config']={'enabled':True,'auto_reset_mode':'ON_PASS_DELAY'}
            r=self.client.post(f'/api/products/{self.pid}/sop-definition',json=d)
            self.assertEqual(r.status_code,400,(mutate,r.json))
            after=self.client.get(f'/api/products/{self.pid}/sop-definition').json
            self.assertEqual(before,after)

    def test_revision_stale_write_and_legacy_write(self):
        before=self.client.get(f'/api/products/{self.pid}/sop-definition').json
        d=copy.deepcopy(self.data);d['expected_revision']=before['revision']
        d['routing']['branches'][0]['name']='changed';self.save(d)
        r=self.client.post(f'/api/products/{self.pid}/sop-definition',json=d)
        self.assertEqual(r.status_code,409)
        d.pop('routing');d.pop('expected_revision')
        self.assertEqual(self.client.post(f'/api/products/{self.pid}/sop-definition',json=d).status_code,400)

    def test_referenced_label_delete_blocked(self):
        items=self.client.get(f'/api/products/{self.pid}/label-library').json['items']
        label=next(r for r in items if r['id']==self.ids['A'])
        r=self.client.delete(f"/api/products/{self.pid}/label-library/{label['id']}",json={'version':label['version']})
        self.assertEqual(r.status_code,409,r.json)

    def test_image_test_is_read_only(self):
        before=self.client.get(f'/api/products/{self.pid}/sop-definition').json
        r=self.client.post(f'/api/products/{self.pid}/routing-image-test',json={'image_b64':base.cv2_to_b64(self.c)})
        self.assertEqual(r.status_code,200,r.json);self.assertTrue(r.json['pass_result']);self.assertEqual(r.json['routing']['action'],'bypass')
        self.assertEqual(before,self.client.get(f'/api/products/{self.pid}/sop-definition').json)
        self.assertEqual(self.client.post(f'/api/products/{self.pid}/routing-image-test',json={'image_b64':'bad'}).status_code,400)

    def test_legacy_disabled_unchanged(self):
        d=copy.deepcopy(self.data);d['routing']={'enabled':False,'branches':[]};d['steps']=d['steps'][:2];self.save(d)
        cache=self.cache();self.assertFalse(cache.routing['enabled'])
        self.assertTrue(base.vc.run_inference(self.full,cache,draw_vis=False)[0])
        self.assertFalse(base.vc.run_inference(self.a,cache,draw_vis=False)[0])
        self.assertFalse(any(r.get('group_type')=='routing' for r in cache.last_rule_results))

    def test_disabled_draft_does_not_block_legacy_edits(self):
        d=copy.deepcopy(self.data);d['routing']['enabled']=False;d['steps']=[]
        self.save(d)
        cache=self.cache();self.assertFalse(cache.routing['enabled'])

    def test_corrupt_selected_step_fails_closed(self):
        cache=self.cache();cache.inspection_items=cache.inspection_items[:1]
        passed,route,_=self.infer(self.good,cache)
        self.assertFalse(passed);self.assertEqual(route['state'],'INVALID')

    def test_missing_condition_and_invalid_image_never_bypass(self):
        cache=self.cache();cache.regions=[r for r in cache.regions if r['id']!=self.ids['A']]
        passed,route,_=self.infer(self.c,cache)
        self.assertFalse(passed);self.assertEqual(route['state'],'INVALID')
        passed,route,_=self.infer(np.zeros((5,5,3),np.uint8))
        self.assertFalse(passed);self.assertEqual(route['state'],'INVALID')

    def test_routing_only_revision_stops_active_runtime(self):
        runtime=er.EdgeRuntime(base,self.root/'edge.ini');runtime.cfg.product_id=self.pid
        runtime._prepare_inference()
        try:
            self.assertTrue(runtime._process_inference(self.c)[1])
            self.data['routing']['branches'][2]['name']='Changed bypass'
            self.save()
            self.assertFalse(runtime._process_inference(self.c)[1]);self.assertTrue(runtime.definition_pending)
        finally:runtime._release_inference()

    def test_snapshot_evidence_distinguishes_bypass_and_inspected(self):
        from inspection_history import register_inspections
        runtime=er.EdgeRuntime(base,self.root/'edge.ini');runtime.cfg.product_id=self.pid;runtime.cfg.min_free_mb=0
        runtime._prepare_inference()
        app=Flask('branch_snapshot')
        store=register_inspections(app,runtime,base,self.root/'history.sqlite')
        client=app.test_client()
        runtime.status=lambda:{'inference_ready':True}
        try:
            for image,verdict,disposition in [(self.c,'OK','BYPASS_PASS'),(self.full,'OK','INSPECTED_PASS'),(self.bad,'NG','NG'),(self.empty,'UNKNOWN','UNKNOWN')]:
                runtime.latest_raw=image
                result=client.post('/api/edge/inspection',json={'request_id':str(uuid.uuid4()),'action':'capture'})
                self.assertEqual(result.status_code,200,result.json)
                attempt=result.json['attempt'];self.assertEqual(attempt['verdict'],verdict)
                metadata=client.get(f"/api/edge/history/{attempt['id']}/metadata").json
                self.assertEqual(metadata['disposition'],disposition)
                self.assertIn('routing',metadata)
                self.assertEqual(client.get(f"/api/edge/history/{attempt['id']}/raw").status_code,200)
                self.assertEqual(client.post('/api/edge/inspection',json={'action':'close','cycle_id':attempt['cycle_id']}).status_code,200)
        finally:runtime._release_inference()

    def test_io_and_recording_for_branch_cycles(self):
        class Transport:
            invert=False
            high=False
            pulses=[]
            def read_di1_3_raw(self):return [self.high,False,False]
            def pulse_do(self,channel,duration):self.pulses.append(channel)
            def close(self):pass
        transport=Transport();self.transport=transport
        self.with_recording=True
        old_records=er.EDGE_RECORD_DIR;er.EDGE_RECORD_DIR=self.root/'recordings';er.EDGE_RECORD_DIR.mkdir()
        try:
            with patch('external_devices.make_client',return_value=transport):
                self.test_visual_cycles_bypass_inspect_and_early_removal()
            self.assertEqual(transport.pulses,[1,1,2])
            clips=list(er.EDGE_RECORD_DIR.glob('*.mp4'))
            self.assertEqual(len(clips),3)
            for clip in clips:
                cap=cv2.VideoCapture(str(clip));ok,frame=cap.read();cap.release()
                self.assertTrue(ok,clip.name)
        finally:er.EDGE_RECORD_DIR=old_records

    def test_visual_cycles_bypass_inspect_and_early_removal(self):
        self.data['config']={'enabled':True}
        self.data['packaging']=dict(enabled=True,mode='box',vacant_region_id=self.ids['vacant'],ready_region_id=self.ids['ready'],presence_region_id=self.ids['presence'],margin=2,stable_sec=.3,final_sec=.3,final_step_numbers=[1,2,3])
        if getattr(self,'with_recording',False):
            self.data['packaging']['workflow_recording']=dict(enabled=True,mode='end',seconds=10,**{'pass':True,'fail':True})
            self.data['packaging']['workflow_io']=dict(enabled=True,host='127.0.0.1',port=502,start_di=1,pass_do=1,fail_do=2,pulse_ms=50,invert=False,result_at='removed')
        self.save()
        runtime=er.EdgeRuntime(base,self.root/'edge.ini');runtime.cfg.product_id=self.pid;runtime.cfg.min_free_mb=0
        runtime._prepare_inference();clock=[0.]
        self.assertTrue(all(not s.get('allow_out_of_order') for s in runtime.engine.all_steps))
        runtime.packaging.now_fn=lambda:clock[0]
        def run(image,n=5):
            if hasattr(self,'transport'):
                self.transport.high=image is self.ready
                time.sleep(.15)
            for _ in range(n):
                clock[0]+=.2;out=runtime._process_inference(image)
            return out
        try:
            run(self.empty);self.assertEqual(runtime.packaging.state,'WAIT_READY')
            run(self.ready);self.assertEqual(runtime.packaging.state,'ACTIVE')
            run(self.c);self.assertEqual(runtime.packaging.state,'READY_TO_REMOVE',runtime.packaging.summary())
            run(self.empty);self.assertEqual(runtime.packaging.last_result,'OK')
            run(self.ready);run(self.good,7);run(self.full,7)
            self.assertEqual(runtime.packaging.state,'READY_TO_REMOVE',runtime.packaging.summary())
            run(self.empty);self.assertEqual(runtime.packaging.last_result,'OK')
            run(self.ready);run(self.a);run(self.empty)
            self.assertEqual(runtime.packaging.last_result,'INCOMPLETE')
            from packaging_cycle import CycleJournal
            with CycleJournal(self.root/'packaging_history.sqlite3').connect() as db:
                records=db.execute('SELECT kind,metadata FROM events').fetchall()
                terminal=[json.loads(r['metadata']) for r in records if r['kind']=='REMOVED']
                self.assertEqual(len(terminal),3)
                self.assertEqual(terminal[0]['sop']['routing']['action'],'bypass')
                self.assertEqual(terminal[1]['sop']['routing']['branch_key'],'a')
            if hasattr(self,'transport'):
                time.sleep(.4)
                self.assertFalse(runtime.last_warning,runtime.last_warning)
        finally:runtime._release_inference()


if __name__=='__main__':
    unittest.main(verbosity=2)
