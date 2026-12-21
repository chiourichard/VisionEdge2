import tempfile
from pathlib import Path
from types import SimpleNamespace
import edge_runtime as er
from edge_smoke_test import BASE_PREVIEW_STUB


def main():
    old_gst=er.Gst
    er.Gst=SimpleNamespace(PARAM_MUTABLE_PLAYING=4096)
    class Source:
        flags=4096
        def __init__(self):self.values={'white-balance-mode':0};self.writes=[]
        def find_property(self,p):return SimpleNamespace(flags=self.flags,minimum=-100,maximum=4000)
        def get_property(self,p):return self.values.get(p,0)
        def set_property(self,p,v):self.values[p]=v;self.writes.append((p,v))
    source=Source()
    backend=object.__new__(er.QtiGstCameraBackend)
    backend.pipeline=SimpleNamespace(get_by_name=lambda _:source)
    try:
        result=backend.apply_controls('safe',{'white_balance_mode':1})
        assert result['applied'] and source.values['white-balance-mode']==1
        assert result['report']['properties']['white_balance_mode']['current']==1
        source.flags=0;source.writes=[]
        assert not backend.apply_controls('safe',{'white_balance_mode':2})['applied']
        assert not source.writes,'Nonmutable property must not be written'
        assert not backend.apply_controls('off',{})['applied']
    finally:er.Gst=old_gst
    with tempfile.TemporaryDirectory() as td:
        runtime=er.EdgeRuntime(BASE_PREVIEW_STUB,Path(td)/'edge.ini')
        runtime.thread=SimpleNamespace(is_alive=lambda:True)
        runtime.actual_backend='qti'
        runtime.status=lambda:{'recording':False}
        runtime.backend=SimpleNamespace(apply_controls=lambda *args:{'applied':True,'previous_values':{}})
        runtime.stop=lambda:(_ for _ in ()).throw(AssertionError('Live control must not stop camera'))
        result=runtime.update_config({'camera_controls_mode':'safe','camera_control_values':{'white_balance_mode':1}},restart=True)
        assert result['success'] and result['applied_live'],result
        assert er.EdgeConfig.load(runtime.config_path).camera_control_values=='{"white_balance_mode": 1}'
        runtime.backend.apply_controls=lambda *args:{'applied':False}
        calls=[]
        runtime.stop=lambda:(calls.append('stop') or {'success':True})
        runtime.start=lambda:(calls.append('start') or {'success':True})
        result=runtime.update_config({'camera_control_values':{'white_balance_mode':2}},restart=True)
        assert result['success'] and calls==['stop','start']
    print('QTI_LIVE_CONTROLS PASS: firmware flag gating, readback, no restart for live controls, fresh restart fallback')


if __name__=='__main__':main()
