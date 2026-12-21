import unittest
import p0_test
from score_review import ScoreReview
from types import SimpleNamespace
class ScoreTests(unittest.TestCase):
 def setUp(self):
  self.z=p0_test.P0();self.z.setUp();self.addCleanup(self.z.doCleanups)
  self.x=self.z.x;self.t=self.z.t;self.f=self.z.f
 def linear(self):
  import vision_core as vc
  c=self.f.cache()
  e=vc.SopFlowEngine(c.inspection_items,dict(enabled=True));e.reset(now_ts=1000)
  return c,e
 def test_immediate(self):
  n=self.t.check(0);n['miss_limit']=1
  x=self.x;x.nodes=[n,self.t.check(1)];x.seq();x.edge()
  self.assertEqual(x.runseq(self.f.empty)[4]['alarm']['code'],'STEP_MISS')
  x.await_do([2])
  x.edge();self.assertTrue(x.runseq(self.f.full,8)[1]);x.await_do([2,1])
 def test_confirm(self):
  n=self.t.check(0);n['miss_limit']=2
  d=self.t.save([n,self.t.check(1)])
  self.assertEqual(d['nodes'][0]['miss_limit'],2)
  c,e=self.linear()
  for frame in [self.f.empty,self.f.good,self.f.empty]:
   self.assertFalse(self.t.run_frame(c,e,frame)['alarm']['active'])
  self.assertEqual(self.t.run_frame(c,e,self.f.empty)['alarm']['code'],'STEP_MISS')
  self.assertFalse(self.t.run_frame(c,e,self.f.full,6)['complete'])
 def test_branch(self):
  n=self.t.entry()[0];n['cases'][0]['nodes'][0]['miss_limit']=1
  self.t.save([n]);c,e=self.t.engine()
  self.assertEqual(self.t.run_frame(c,e,self.f.a,2)['alarm']['code'],'STEP_MISS')
 def test_wait_and_ng(self):
  self.t.save([self.t.check(0),self.t.check(1)])
  c,e=self.linear()
  self.assertFalse(self.t.run_frame(c,e,self.f.empty,6)['alarm']['active'])
  self.assertEqual(self.t.run_frame(c,e,self.f.bad)['alarm']['code'],'VISUAL_NG')
 def test_score(self):
  self.t.save(self.t.entry());c,e=self.t.engine()
  j=ScoreReview();rt=SimpleNamespace(cfg=SimpleNamespace(product_id=5),active_revision=7,definition_pending=False,trigger_io=None)
  def send(img):
   s=self.t.run_frame(c,e,img);j.capture(rt,[],c.last_rule_results,s)
  send(self.f.a)
  self.assertEqual(j.read({'step':j.read({})['index'][0]['key']})['detail']['kind'],'route')
  send(self.f.good);send(self.f.good)
  a=j.read({'q':'1'})['detail']
  self.assertEqual(a['state'],'DONE')
  send(self.f.a)
  self.assertEqual(a,j.read({'q':'1'})['detail'])
  e.reset();send(self.f.b)
  self.assertEqual(len(j.read({})['rounds']),2)
 def test_many(self):
  j=ScoreReview();rt=SimpleNamespace(cfg=SimpleNamespace(product_id=5),active_revision=7,definition_pending=False,trigger_io=None)
  for i in range(3):
   rt.infer_seq=i
   j.capture(rt,[],[dict(id=k,name=str(k),items=[dict(label='Label-'+str(k),score=.95)]*10) for k in range(1,101)],None)
  d=j.read({'q':'78'})
  self.assertEqual(len(d['rounds']),2);self.assertEqual(d['detail']['order'],78)
  self.assertEqual(len(d['detail']['items']),10)
  self.assertEqual(j.read({'q':'Label-82'})['selected'],'s:82')
