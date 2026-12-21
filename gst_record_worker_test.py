"""Host-only protocol tests. These do NOT simulate hardware encoding success."""
import csv
import enum
import io
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
from unittest.mock import patch

import gst_record_worker as worker


class Types(enum.IntFlag):
    ERROR = 1
    EOS = 2
    ELEMENT = 4


class Structure(dict):
    def __init__(self, name, **values):
        super().__init__(values); self.name = name
    def set_value(self, key, value): self[key] = value
    def get_value(self, key): return self[key]
    def get_name(self): return self.name


class FakeGst:
    SECOND = 1_000_000_000
    MSECOND = 1_000_000
    CLOCK_TIME_NONE = -1
    Format = SimpleNamespace(TIME='TIME')
    State = SimpleNamespace(PLAYING='PLAYING', NULL='NULL')
    StateChangeReturn = SimpleNamespace(FAILURE='FAILURE')
    FlowReturn = SimpleNamespace(OK='OK')
    MessageType = Types
    Caps = SimpleNamespace(from_string=lambda text:text)
    Structure = SimpleNamespace(new_empty=lambda name:Structure(name))
    def __init__(self, messages, missing=None):
        self.elements = {}
        self.messages = list(messages)
        self.eos = threading.Event()
        self.buffers = []
        outer = self
        class Element:
            def __init__(self, name): self.name=name;self.props={}
            def get_name(self): return self.name
            def set_property(self, key, value): self.props[key]=value
            def link(self, other): return True
            def emit(self, signal, *args):
                if signal=='push-buffer':outer.buffers.append(args[0])
                if signal=='end-of-stream':outer.eos.set()
                return 'OK'
        def make(kind, name):
            if kind==missing:return None
            obj=Element(name);self.elements[kind]=obj;return obj
        self.ElementFactory=SimpleNamespace(make=make,find=lambda name:None if name==missing else name)
        class Pipeline:
            def add(self, item):pass
            def set_state(self, state):outer.state=state;return 'SUCCESS'
            def get_bus(self):return self
            def timed_pop_filtered(self, *_):
                outer.eos.wait(1)
                return outer.messages.pop(0) if outer.messages else None
        self.Pipeline=SimpleNamespace(new=lambda _:Pipeline())
        self.Buffer=SimpleNamespace(new_allocate=lambda _,size,__:
            SimpleNamespace(size=size,fill=lambda *_:None))
    def init(self, *_):pass


def message(name, location, seconds):
    structure=Structure(name, location=location, **{'running-time':seconds*1_000_000_000})
    return SimpleNamespace(type=Types.ELEMENT,get_structure=lambda:structure)


def main():
    assert worker.read_frame(io.BytesIO(b'123456'),6)==b'123456'
    assert worker.read_frame(io.BytesIO(),6) is None
    try:worker.read_frame(io.BytesIO(b'12'),6)
    except RuntimeError:pass
    else:raise AssertionError('Truncated frame accepted')
    assert worker.pack_bgr(b'123456abcdef',2,2)==b'123456\0\0abcdef\0\0'
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        import numpy as np
        import long_recording
        cfg=SimpleNamespace(recording_fps=15,recording_bitrate=2500000,recording_max_height=1080,
                            recording_segment_seconds=600,min_free_mb=0)
        recorder=long_recording.H264Recorder(cfg)
        def only_gst(name):
            assert name=='gst-inspect-1.0', 'OELinux must not require FFmpeg'
            return '/usr/bin/gst-inspect-1.0'
        with patch.object(long_recording.sys,'platform','linux'),patch.object(long_recording.shutil,'which',side_effect=only_gst),patch.object(long_recording.subprocess,'Popen',side_effect=OSError('test native startup error')) as spawn:
            ok,error=recorder.start(np.zeros((4,4,3),dtype=np.uint8),root/'test.mp4','result')
            assert not ok and 'test native startup error' in error
            command=spawn.call_args.args[0]
            assert 'gst_record_worker.py' in command[2] and '--bitrate' in command
            assert recorder.encoder=='GStreamer/v4l2h264enc' and spawn.call_count==1
        args=SimpleNamespace(width=2,height=2,fps=15.,bitrate=2500000,segment=600,
                             pattern=str(root/'%06d.mp4.part'),manifest=str(root/'closed.csv'))
        messages=[]
        for i in range(2):
            messages += [message('splitmuxsink-fragment-opened',f'{i}.mp4.part',i),
                         message('splitmuxsink-fragment-closed',f'{i}.mp4.part',i+1)]
        messages += [SimpleNamespace(type=Types.EOS)]
        gst=FakeGst(messages)
        gi=SimpleNamespace(require_version=lambda *_:None)
        modules={'gi':gi,'gi.repository':SimpleNamespace(Gst=gst)}
        with patch.dict('sys.modules',modules),patch.object(worker.sys,'stdin',SimpleNamespace(buffer=io.BytesIO(bytes(48)))):
            assert worker.run(args)==0
        rows=list(csv.reader(Path(args.manifest).read_text().splitlines()))
        assert rows==[['0.mp4.part','0.0','1.0'],['1.mp4.part','1.0','2.0']],rows
        assert len(gst.buffers)==4 and gst.buffers[0].size==16
        assert gst.buffers[3].pts==200000000
        assert gst.state=='NULL'
        src=gst.elements['appsrc'].props
        assert src['block'] and src['max-bytes']==32 and src['do-timestamp'] is False
        enc=gst.elements['v4l2h264enc'].props
        assert enc['capture-io-mode']==enc['output-io-mode']==0
        assert enc['extra-controls']['video_bitrate']==2500000
        sink=gst.elements['splitmuxsink'].props
        assert sink['async-finalize'] and sink['max-files']==0 and sink['max-size-time']==600000000000
        assert sink['send-keyframe-requests']
        try:worker.build_pipeline(FakeGst([],missing='v4l2h264enc'),args)
        except RuntimeError as exc:assert 'v4l2h264enc' in str(exc)
        else:raise AssertionError('Missing encoder accepted')
        error=SimpleNamespace(type=Types.ERROR,parse_error=lambda:('encoder unavailable','test'))
        gst=FakeGst([error]);modules['gi.repository']=SimpleNamespace(Gst=gst)
        with patch.dict('sys.modules',modules),patch.object(worker.sys,'stdin',SimpleNamespace(buffer=io.BytesIO(bytes(48)))):
            try:worker.run(args)
            except RuntimeError as exc:assert 'encoder unavailable' in str(exc)
            else:raise AssertionError('GStreamer bus error accepted')
        assert gst.state=='NULL' and not Path(args.manifest).read_text()
    print('GST_WORKER_PROTOCOL PASS: stride, framing, timestamps, bounds, controls, fragment close, bus errors; hardware NOT tested')


if __name__=='__main__':main()
