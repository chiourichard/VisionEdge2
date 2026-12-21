from vision_core import SopFlowEngine

def engine():
 return SopFlowEngine([dict(id=i,step_no=i,name=f'Step {i}',required=True,min_consecutive_hits=1,hold_ms=0) for i in (1,2)],dict(enabled=True,strict_order=True,alarm_on_skip=True,alarm_latch=True))
def hit(i):return dict(id=i,**{'pass':True},matched=f'Label-{i}')
e=engine()
a=e.update([hit(1),hit(2)],now_ts=10)
assert a['done_count']==1 and not a['alarm']['active'],a
b=e.update([hit(1),hit(2)],now_ts=11)
assert b['complete'] and not b['alarm']['active'],b
# A genuinely early step remains an alarm, even when the missing work is later completed.
e=engine();a=e.update([hit(2)],now_ts=10)
assert a['alarm']['code']=='STEP_SKIPPED' and a['done_count']==0,a
e.update([hit(1)],now_ts=11);b=e.update([hit(2)],now_ts=12)
assert b['steps_complete'] and not b['complete'] and b['alarm']['active'],b
assert e.acknowledge_alarm()['complete']
print('SOP_SAME_FRAME PASS: simultaneous evidence does not create stale skip; true skip remains latched until acknowledged')
