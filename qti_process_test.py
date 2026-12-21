"""Process boundary tests use fake cameras, never Qualcomm hardware."""
import os
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
import numpy as np
from qti_process import QtiProcessBackend


class FakeCamera:
    def __init__(self, cfg): self.cfg=cfg; self.recording=False
    def start(self): pass
    def read(self, timeout=1):
        time.sleep(.02)
        return np.full((self.cfg.height,self.cfg.width,3),127,dtype=np.uint8)
    def status(self): return {'backend':'qti','recording':self.recording,'camera_controls':{}}
    def stop(self): pass
    def start_recording(self,path): self.recording=True;return True,str(path)
    def stop_recording(self): self.recording=False;return {'success':True}
    def apply_controls(self,mode,values): return {'applied':True,'report':{'mode':mode},'previous_values':{}}


class CrashStart(FakeCamera):
    def start(self): os._exit(139)  # Same abrupt loss of child IPC as a native crash.


class CrashRead(FakeCamera):
    def read(self,timeout=1): os._exit(139)


class HangStop(FakeCamera):
    def stop(self): time.sleep(60)


def main():
    cfg=SimpleNamespace(width=32,height=24)
    for _ in range(2):
        b=QtiProcessBackend(cfg,(__name__ if __name__!='__main__' else 'qti_process_test','FakeCamera'))
        b.start()
        try:
            frame=b.read(2);assert frame.shape==(24,32,3) and np.all(frame==127)
            assert b.apply_controls('safe',{})['applied']
            assert b.start_recording(Path(tempfile.gettempdir())/'fake.mp4')[0]
            assert b.status()['recording']
            assert b.stop_recording()['success'] and not b.status()['recording']
        finally:b.stop()
        assert not b.process.is_alive()
    for cls in ('CrashStart','CrashRead'):
        b=QtiProcessBackend(cfg,('qti_process_test',cls))
        try:
            b.start();time.sleep(.1);b.read(1)
        except RuntimeError as exc:assert 'QTI' in str(exc)
        else:raise AssertionError('Child death must be surfaced')
        finally:b.stop()
        assert not b.process.is_alive()
    b=QtiProcessBackend(cfg,('qti_process_test','HangStop'));b.start()
    started=time.monotonic();b.stop()
    assert not b.process.is_alive() and time.monotonic()-started<7
    print('QTI_PROCESS PASS: frames without recompression, controls, recording, repeat start/stop, abrupt native-like exit, bounded hung shutdown; parent survives')


if __name__=='__main__':main()
