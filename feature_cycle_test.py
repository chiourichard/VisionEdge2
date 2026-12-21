import unittest,time
import structured_flow_test as ft
import edge_runtime as er
from unittest.mock import patch
from tm_trigger_test import IO

class Feature(unittest.TestCase):
    def setUp(self):
        self.t=t=ft.StructuredTests();t.setUp();self.addCleanup(t.tearDown)
        self.f=t.f;self.nodes=[t.direct()]
        self.cfg=dict(start='appear',start_id=self.f.ids['presence'],end='done',release_ms=200)
        self.pack={'enabled':False,'feature':self.cfg}
        self.now=0
    def start(self,seq=True,**kw):
        self.cfg.update(kw)
        d=self.t.save(self.nodes,seq,self.pack)
        self.assertEqual(d['packaging']['feature']['start'],self.cfg['start'])
        self.r=r=er.EdgeRuntime(ft.base,self.f.root/'edge.ini')
        r.cfg.product_id=self.t.pid;r.cfg.min_free_mb=0
        self.addCleanup(r._release_inference)
        self.io=IO()
        with patch('external_devices.make_client',return_value=self.io):r._prepare_inference()
        self.g=r.trigger_io
    def frames(self,img,n=1):
        out=[]
        for _ in range(n):
            time.sleep(.006)
            self.now+=.1
            result=self.r._triggered_frame(img,self.now)
            if result:out.append(result)
        return out
    def test_single(self):
        self.start(False)
        self.assertFalse(self.frames(self.f.empty,3))
        self.assertTrue(self.frames(self.f.c)[0][1])
        self.assertFalse(self.frames(self.f.c,10))
        self.frames(self.f.empty,2);self.assertFalse(self.frames(self.f.full))
        self.frames(self.f.empty,3)
        self.assertFalse(self.frames(self.f.a)[0][1])
        self.assertEqual(self.g.number,2)
    def test_stable(self):
        self.start(False,start_ms=200)
        self.assertFalse(self.frames(self.f.c,2));self.frames(self.f.empty)
        self.assertFalse(self.frames(self.f.c,2));self.assertTrue(self.frames(self.f.c)[0][1])
    def test_seq(self):
        self.start()
        self.frames(self.f.a)
        self.frames(self.f.good,3)
        self.assertFalse(self.g.last)
        self.assertTrue(self.frames(self.f.full,4)[-1][1])
        self.assertEqual(self.g.number,1)
        self.frames(self.f.empty,4)
        self.assertTrue(self.frames(self.f.b,6)[-1][1])
        self.assertEqual(self.g.number,2)
    def test_early(self):
        self.start();self.frames(self.f.a)
        self.frames(self.f.empty,2);self.assertEqual(self.g.phase,'ACTIVE')
        self.frames(self.f.good,2)
        self.assertFalse(self.frames(self.f.empty,3)[0][1]);self.assertEqual(self.g.last,'FAIL')
    def test_ng(self):
        self.start();self.frames(self.f.a);self.frames(self.f.bad)
        self.assertEqual(self.g.last,'FAIL')
    def test_release(self):
        self.start(end='release')
        self.assertFalse(self.frames(self.f.b,6)[-1][1]);self.assertTrue(self.g.ready)
        self.assertTrue(self.frames(self.f.empty,3)[0][1])
        self.assertEqual(self.g.phase,'IDLE')
        self.frames(self.f.a);self.assertEqual(self.g.number,2)
    def test_manual(self):
        self.start(start='manual',end='manual')
        self.assertFalse(self.frames(self.f.full));self.assertTrue(self.g.request('start'))
        self.assertFalse(self.g.request('start'))
        self.frames(self.f.b,6);self.assertTrue(self.g.ready)
        self.assertTrue(self.g.request('finish'))
        self.assertTrue(self.frames(self.f.b)[0][1])
        self.assertTrue(self.g.request('start'));self.frames(self.f.a,2)
        self.g.request('finish');self.assertFalse(self.frames(self.f.a)[0][1])
    def test_timeout(self):
        self.start(timeout=.3);self.frames(self.f.a,5);self.assertEqual(self.g.last,'FAIL')
    def test_disappear(self):
        self.start(False,start='disappear',start_id=self.f.ids['vacant'])
        self.assertFalse(self.frames(self.f.c,5));self.frames(self.f.empty,3)
        self.assertTrue(self.frames(self.f.full)[0][1])
    def test_end_feature(self):
        self.start(end='appear',end_id=self.f.ids['detail2'],end_ms=100)
        self.frames(self.f.b,5)
        self.assertTrue(self.g.ready)
        img=self.f.b.copy();img[90:115,150:175]=self.f.full[90:115,150:175]
        self.assertTrue(self.frames(img,2)[-1][1])
    def test_invalid(self):
        for kw in [dict(start_id=0),dict(start_id=self.f.ids['presence'],end='appear',end_id=self.f.ids['presence']),dict(start='manual',end='release')]:
            data=self.t.payload(self.nodes,True,{'feature':{**self.cfg,**kw}})
            self.assertEqual(self.t.client.post(f'/api/products/{self.t.pid}/structured-definition',json=data).status_code,400)
    def test_error(self):
        self.start();self.frames(self.f.a)
        self.g.regs.clear()
        self.assertFalse(self.frames(self.f.c)[0][1])
        self.assertTrue(self.g.error)
    def test_output(self):
        self.pack['workflow_io']=dict(host='127.0.0.1',invert=False,pulse_ms=50)
        self.start(False,output=True)
        time.sleep(.15)
        self.frames(self.f.full,5)
        time.sleep(.3)
        self.assertEqual(self.io.pulses,[(1,50)])

    def test_combined_end(self):
        self.pack['workflow_io']=dict(host='127.0.0.1',invert=False,pulse_ms=50)
        self.start(start='di',end='disappear',end_id=self.f.ids['presence'],end_ms=100,output=True)
        time.sleep(.15)
        self.assertFalse(self.frames(self.f.b,3))
        self.io.high=True;time.sleep(.2)
        self.frames(self.f.b,6)
        self.assertTrue(self.g.ready);self.assertFalse(self.io.pulses)
        self.assertTrue(self.frames(self.f.empty,2)[-1][1])
        time.sleep(.3);self.assertEqual(self.io.pulses,[(1,50)])
        self.assertFalse(self.frames(self.f.b,3))
    def test_malformed(self):
        for kw in [dict(start_ms=-1),dict(timeout=90000),dict(end='manual'),dict(output='yes')]:
            data=self.t.payload(self.nodes,False,{'feature':{**self.cfg,**kw}})
            self.assertEqual(self.t.client.post(f'/api/products/{self.t.pid}/structured-definition',json=data).status_code,400)
    def test_linear_and_nested(self):
        t=self.t
        self.nodes=[t.check(0),t.switch([t.case('X','detail1',[t.check(1)]),t.case('Y','B',[t.check(2)])])]
        self.start()
        self.frames(self.f.good,4)
        self.assertTrue(self.frames(self.f.full,4)[-1][1])
    def test_manual_button(self):
        self.start(False,start='manual')
        with patch.object(ft.fixture.ve,'EDGE',self.r),patch.object(self.r,'status',return_value={'frame_fresh':True}):
            self.assertEqual(self.t.client.post('/api/edge/sop/start').status_code,200)
            self.assertEqual(self.t.client.post('/api/edge/sop/start').status_code,409)
            self.assertTrue(self.frames(self.f.full)[0][1])
