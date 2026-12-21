import unittest,time
from unittest.mock import patch
import structured_flow_test as ft
import edge_runtime as er
class IO:
    invert=False
    high=False
    broken=False
    def __init__(self):self.pulses=[]
    def read_di1_3_raw(self):
        if self.broken:raise OSError("test")
        return [self.high,False,False]
    def pulse_do(self,ch,ms):self.pulses.append((ch,ms))
    def close(self):pass
class Test(unittest.TestCase):
    def setUp(self):
        t=self.t=ft.StructuredTests();t.setUp();self.addCleanup(t.tearDown)
        self.f=t.f;self.client=IO()
        self.io=dict(enabled=True,trigger='polling',host='localhost',start_di=1,pass_do=1,fail_do=2,pulse_ms=50,invert=False,delay_sec=0)
        self.pack={'enabled':False,'workflow_io':self.io}
        self.nodes=[t.direct()]
    def start(self):
        d=self.t.save(self.nodes,self.io['trigger']=='sequence',self.pack)
        self.assertEqual(d['packaging']['workflow_io']['trigger'],self.io['trigger'])
        r=self.r=er.EdgeRuntime(ft.base,self.f.root/'edge.ini');r.cfg.product_id=self.t.pid;r.cfg.min_free_mb=0
        self.addCleanup(r._release_inference)
        with patch('external_devices.make_client',return_value=self.client):r._prepare_inference()
        self.worker=r.trigger_io
        self.wait(lambda:self.worker.status()['connected'])
    def wait(self,fn):
        for i in range(160):
            if fn():return
            time.sleep(.015)
        self.fail(self.worker.status())
    def edge(self):
        self.client.high=False;self.wait(lambda:self.worker.armed)
        self.client.high=True;self.wait(lambda:self.worker.phase=='PENDING')
    def test_poll(self):
        self.start()
        self.assertIsNone(self.r._triggered_frame(self.f.c,0))
        for i,(img,ch) in enumerate([(self.f.c,1),(self.f.c,1),(self.f.a,2),(self.f.full,1)]):
            self.edge()
            self.assertEqual(self.r._triggered_frame(img,i)[1],ch==1)
            self.wait(lambda:len(self.client.pulses)==i+1)
            self.assertEqual(self.client.pulses[-1],(ch,50))
            self.assertIsNone(self.r._triggered_frame(img,i+.1))
    def test_busy(self):
        self.client.high=True;self.io['delay_sec']=2;self.start()
        self.assertIsNone(self.r._triggered_frame(self.f.c,0))
        self.client.high=False;self.wait(lambda:self.worker.armed)
        self.client.high=True;self.wait(lambda:self.worker.dropped==1)
        self.assertIsNone(self.r._triggered_frame(self.f.a,1.99))
        self.assertTrue(self.r._triggered_frame(self.f.a,2)[1])
        self.wait(lambda:self.client.pulses)
        self.assertEqual(len(self.client.pulses),1)
    def test_disconnect(self):
        self.io['delay_sec']=1;self.start();self.edge();self.r._triggered_frame(self.f.c,0)
        self.client.broken=True;self.wait(lambda:not self.worker.status()['connected'])
        self.client.broken=False;self.wait(lambda:self.worker.status()['connected'])
        self.assertIsNone(self.r._triggered_frame(self.f.c,1))
        self.assertFalse(self.client.pulses)
        self.edge();self.r._triggered_frame(self.f.a,2);self.r._triggered_frame(self.f.a,3)
        self.wait(lambda:self.client.pulses);self.assertEqual(self.client.pulses,[(2,50)])
    def test_free(self):
        self.io.update(trigger='free',repeat_sec=0)
        self.start()
        for i,img in enumerate([self.f.c,self.f.c,self.f.a,self.f.a,self.f.full]):
            self.r._triggered_frame(img,i);self.wait(lambda:self.worker.phase=='IDLE')
        self.assertEqual(self.client.pulses,[(1,50),(2,50),(1,50)])
    def test_bad(self):
        for seq,key,value in [(True,'delay_sec',1),(False,'delay_sec',-1),(False,'trigger','bad')]:
            self.io[key]=value
            res=self.t.client.post(f'/api/products/{self.t.pid}/structured-definition',json=self.t.payload(self.nodes,seq,self.pack))
            self.assertEqual(res.status_code,400)
    def test_camera_loop(self):
        import threading
        self.t.save(self.nodes,self.io['trigger']=='sequence',self.pack)
        r=er.EdgeRuntime(ft.base,self.f.root/'edge.ini');r.cfg.product_id=self.t.pid
        class Backend:
            current=self.f.c
            def read(self,timeout):time.sleep(.012);return self.current
            def status(self):return {}
            def stop(self):pass
        b=Backend()
        with patch('external_devices.make_client',return_value=self.client),patch.object(r,'_make_backend',return_value=b):
            r.thread=threading.Thread(target=r._run,daemon=True)
            r.thread.start()
            try:
                for i in range(120):
                    if r.frame_seq>4 or r.last_error:break
                    time.sleep(.025)
                self.assertFalse(r.last_error);self.worker=r.trigger_io
                self.assertGreater(r.frame_seq,3);self.assertEqual(r.infer_seq,0)
                self.assertIsNone(r.status()['frame_pass'])
                self.client.high=True;self.wait(lambda:len(self.client.pulses)==1)
                self.assertTrue(r.status()['frame_pass'])
                before=r.frame_seq;self.wait(lambda:r.frame_seq>before+5)
                self.assertEqual(r.infer_seq,1)
                b.current=self.f.a;self.client.high=False;self.wait(lambda:self.worker.armed);self.client.high=True;self.wait(lambda:len(self.client.pulses)==2)
                self.assertFalse(r.status()['frame_pass'])
                self.assertEqual(self.client.pulses,[(1,50),(2,50)])
                self.wait(lambda:not r.status()['result_fresh'])
                self.assertIsNone(r.status()['frame_pass'])
            finally:
                r.stop_event.set();r.thread.join(4)
            self.assertFalse(r.thread.is_alive())
    def test_active_low_di3(self):
        self.client.invert=True
        self.io.update(start_di=3,pass_do=4,fail_do=3)
        self.start()
        self.assertTrue(self.r._triggered_frame(self.f.full,1)[1])
        self.wait(lambda:self.client.pulses)
        self.assertEqual(self.client.pulses,[(4,50)])
    def test_output_failure(self):
        def broken(ch,ms):
            self.client.pulses.append(ch)
            raise OSError('mock DO error')
        self.client.pulse_do=broken
        self.start();self.edge();self.r._triggered_frame(self.f.c,0)
        self.wait(lambda:self.worker.status()['last_output'] is not None)
        self.wait(lambda:self.worker.status()['connected'])
        self.assertFalse(self.worker.status()['last_output']['ok'])
        self.assertIsNone(self.r._triggered_frame(self.f.c,1))
        self.assertEqual(self.client.pulses,[1])
    def seq(self,limit=0):
        self.io.update(trigger='sequence',cycle_timeout_sec=limit)
        self.start();self.now=0
    def runseq(self,img,n=1):
        for _ in range(n):
            time.sleep(.008)
            self.now+=.1
            out=self.r._triggered_frame(img,self.now)
            if out and out[4]['di_result']!='ACTIVE':break
        return out
    def await_do(self,expect):
        self.wait(lambda:self.worker.phase=='IDLE')
        self.assertEqual([v[0] for v in self.client.pulses],expect)
    def test_sequence(self):
        self.seq()
        self.assertIsNone(self.runseq(self.f.full))
        self.edge()
        self.assertEqual(self.runseq(self.f.a)[4]['di_result'],'ACTIVE')
        self.assertEqual(self.runseq(self.f.good,3)[4]['done_count'],1)
        self.assertEqual(self.runseq(self.f.a,3)[4]['di_result'],'ACTIVE')
        self.assertFalse(self.client.pulses)
        self.assertTrue(self.runseq(self.f.full,3)[1])
        self.await_do([1])
        self.assertIsNone(self.runseq(self.f.bad,3))
        self.edge();self.runseq(self.f.a);self.assertFalse(self.runseq(self.f.bad)[1])
        self.await_do([1,2])
        self.edge();self.assertTrue(self.runseq(self.f.b,5)[1])
        self.await_do([1,2,1])
        self.edge();self.assertTrue(self.runseq(self.f.c,4)[1])
        self.await_do([1,2,1,1])
    def test_sequence_timeout(self):
        self.seq(.5);self.edge()
        self.runseq(self.f.a)
        res=self.runseq(self.f.a,6)
        self.assertEqual(res[4]['alarm']['code'],'DI_TIMEOUT')
        self.await_do([2])
    def test_sequence_linear(self):
        self.nodes=[self.t.check(0),self.t.check(1)]
        self.seq();self.edge()
        self.assertEqual(self.runseq(self.f.good,3)[4]['done_count'],1)
        self.assertTrue(self.runseq(self.f.full,3)[1])
        self.await_do([1])
    def test_sequence_nested(self):
        self.nodes=[self.t.check(0),self.t.switch([self.t.case('X','detail1',[self.t.check(1)]),self.t.case('Y','B',[self.t.check(2)])])]
        self.seq();self.edge()
        self.runseq(self.f.good,4)
        self.assertFalse(self.client.pulses)
        self.assertTrue(self.runseq(self.f.full,4)[1])
        self.await_do([1])
    def test_sequence_missing(self):
        self.nodes=self.t.entry()
        self.seq();self.edge()
        self.runseq(self.f.empty,3)
        self.assertFalse(self.client.pulses)
        self.runseq(self.f.a);self.r.finish_sop()
        self.runseq(self.f.a)
        self.await_do([2])

    def test_seq_busy_disconnect(self):
        self.seq();self.edge();self.runseq(self.f.a)
        self.client.high=False;self.wait(lambda:self.worker.armed)
        self.client.high=True;self.wait(lambda:self.worker.dropped==1)
        self.runseq(self.f.good,3)
        self.client.broken=True;self.wait(lambda:not self.worker.status()['connected'])
        self.runseq(self.f.full)
        self.assertIsNone(self.r.di_cycle)
        self.client.broken=False;self.wait(lambda:self.worker.status()['connected'])
        self.assertIsNone(self.runseq(self.f.full,4))
        self.assertFalse(self.client.pulses)
        self.edge();self.runseq(self.f.a);self.runseq(self.f.bad)
        self.await_do([2])
    def test_seq_step_timeout(self):
        self.nodes=[self.t.check(0)]
        self.nodes[0]['step']['timeout_sec']=.1
        self.seq();self.edge()
        self.runseq(self.f.a)
        time.sleep(.16)
        res=self.runseq(self.f.a)
        self.assertEqual(res[4]['alarm']['code'],'STEP_TIMEOUT')
        self.await_do([2])
    def test_seq_fault(self):
        self.seq();self.edge()
        c=self.r.cache_mgr.get()
        c.regions=[r for r in c.regions if r['id']!=self.f.ids['B']]
        res=self.runseq(self.f.c)
        self.assertEqual(res[4]['di_result'],'FAIL')
        self.await_do([2])
    def test_seq_conflict(self):
        self.nodes[0]['cases'][1]['region_ids']=[self.f.ids['A']]
        self.seq(.5);self.edge()
        self.runseq(self.f.a,3)
        self.assertFalse(self.client.pulses)
        res=self.runseq(self.f.a,4)
        self.assertEqual(res[4]['di_result'],'FAIL')
        self.await_do([2])
