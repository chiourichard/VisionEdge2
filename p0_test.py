import unittest
import tm_trigger_test as tm
class P0(unittest.TestCase):
    def setUp(self):
        self.x=tm.Test()
        self.x.setUp()
        self.addCleanup(self.x.doCleanups)
        self.t=self.x.t
        self.f=self.x.f
    def node(self,action):
        n=self.t.entry()[0]
        n['cases'].pop()
        n['no_match_action']=action
        if action=='else':
            n['fallback_case']=dict(id='other',nodes=[self.t.check(2)])
        return n
    def test_fail(self):
        self.t.save([self.node('fail'),self.t.check(2)],False)
        ok,r,_=self.f.infer(self.f.c,self.f.cache())
        self.assertFalse(ok)
        self.assertEqual(r['action'],'fail')
    def test_skip(self):
        n=self.node('skip')
        d=self.t.payload([n],False)
        self.assertEqual(self.t.client.post(f'/api/products/{self.t.pid}/structured-definition',json=d).status_code,400)
        self.t.save([n,self.t.check(2)],False)
        ok,r,_=self.f.infer(self.f.c,self.f.cache())
        self.assertFalse(ok)
        self.assertEqual(r['branch_name'],'SKIP')
    def test_else(self):
        n=self.node('else')
        saved=self.t.save([n],False)
        self.assertTrue(saved['nodes'][0]['fallback_case']['nodes'][0]['step']['samples'])
        self.t.save(saved['nodes'],False)
        cache=self.f.cache()
        for img,name in [(self.f.c,'Else'),(self.f.a,'A'),(self.f.b,'B')]:
            self.assertEqual(self.f.infer(img,cache)[1]['branch_name'],name)
        cache.regions=[r for r in cache.regions if r['id']!=self.f.ids['A']]
        self.assertEqual(self.f.infer(self.f.c,cache)[1]['state'],'INVALID')
    def test_nested(self):
        n=self.node('else')
        n['fallback_case']['nodes']=[self.node('fail')]
        self.t.save([n])
        cache,e=self.t.engine()
        s=self.t.run_frame(cache,e,self.f.c,2)
        self.assertEqual(s['alarm']['code'],'NO_MATCH')
        self.assertEqual(len(s['routing']['trace']),2)
    def test_conflict(self):
        n=self.node('else')
        n['cases'][1]['region_ids']=n['cases'][0]['region_ids']
        self.t.save([n],False)
        self.assertEqual(self.f.infer(self.f.a,self.f.cache())[1]['state'],'CONFLICT')
    def test_io(self):
        x=self.x
        n=self.node('fail')
        n['min_consecutive_hits']=2
        x.nodes=[n]
        x.seq();x.edge()
        self.assertEqual(x.runseq(self.f.c)[4]['di_result'],'ACTIVE')
        self.assertEqual(x.runseq(self.f.c)[4]['di_result'],'FAIL')
        x.await_do([2])
        x.edge();self.assertTrue(x.runseq(self.f.b,6)[1]);x.await_do([2,1])
    def test_skip_and_else_continue(self):
        for action in ('skip','else'):
            n=self.node(action)
            if action=='else':n['fallback_case']['nodes']=[self.t.check(0)]
            self.t.save([n,self.t.check(1)])
            cache,e=self.t.engine()
            s=self.t.run_frame(cache,e,self.f.c,2)
            self.assertFalse(s['complete'])
            self.assertEqual(len(s['steps']),2 if action=='else' else 1)
            self.assertTrue(self.t.run_frame(cache,e,self.f.full,8)['complete'])
    def test_else_io(self):
        x=self.x;n=self.node('else')
        n['fallback_case']['nodes']=[self.t.check(0)]
        x.nodes=[n,self.t.check(1)]
        x.seq();x.edge()
        self.assertEqual(x.runseq(self.f.c)[4]['di_result'],'ACTIVE')
        self.assertEqual(x.runseq(self.f.full,8)[4]['di_result'],'PASS')
        x.await_do([1])
    def test_single_io(self):
        x=self.x;x.nodes=[self.node('fail')]
        x.start();x.edge()
        self.assertFalse(x.r._triggered_frame(self.f.c,0)[1])
        x.await_do([2])

