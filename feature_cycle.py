"""Image and operator controlled cycles. Only the camera thread consumes frames."""
import math
import time
import threading
import cv2


def validate(db, pid, options, steps, sequence):
    if not isinstance(options, dict):
        raise ValueError('觸發設定無效')
    start, end = options.get('start'), options.get('end')
    if start not in ('appear','disappear','manual','di') or end not in ('done','release','appear','disappear','manual'):
        raise ValueError('觸發設定無效')
    if (end == 'release' and start not in ('appear','disappear')) or (not sequence and end != 'done'):
        raise ValueError('此結束方式與啟動條件不相容')
    if not any(s.get('enabled',True) and (not sequence or s.get('required',True)) for s in steps):
        raise ValueError('請先建立檢查')
    cfg = dict(start=start, end=end, output=options.get('output',False))
    if type(cfg['output']) is not bool:
        raise ValueError('觸發設定無效')
    for key, default, low, high in [('start_ms',0,0,60000),('release_ms',400,0,60000),
                                     ('end_ms',200,0,60000),('timeout',0,0,86400)]:
        v = options.get(key,default)
        if type(v) not in (int,float) or not low <= v <= high:
            raise ValueError('觸發時間超出範圍')
        cfg[key] = v
    for key, event in [('start_id',start),('end_id',end)]:
        if event not in ('appear','disappear'):
            continue
        rid = options.get(key)
        if type(rid) is not int or not db.execute(
            "SELECT 1 FROM regions WHERE product_id=? AND id=? AND length(template_b64)>0",(pid,rid)).fetchone():
            raise ValueError('請選擇目前產品的觸發樣板')
        cfg[key] = rid
    if cfg.get('start_id') and cfg.get('end_id') == cfg['start_id']:
        raise ValueError('請使用不同的結束樣板，或選擇啟動特徵解除')
    return cfg


class FeatureCycle:
    mode = 'feature'
    def __init__(self,cfg,cache,engine,output):
        self.cfg,self.engine,self.output = cfg,engine,output
        self.regs = {r['id']:r for r in cache.regions}
        self.lock = threading.RLock()
        self.phase = 'IDLE'
        self.last = ''
        self.number = 0
        self.times = {}
        self.command = None
        self.end_armed = False
        self.armed = cfg['start']!='disappear'
        self.started = None
        self.ready = False
        self.last_at = None
        self.error = ''

    def status(self):
        with self.lock:
            return dict(phase=self.phase,connected=not self.error,trigger='feature',
                        start=self.cfg['start'],end=self.cfg['end'],armed=self.armed,
                        number=self.number,last=self.last,error=self.error,ready=self.ready)

    def request(self,cmd):
        with self.lock:
            if self.command or self.error:return False
            if cmd=='start' and self.cfg['start']=='manual' and self.phase=='IDLE':
                self.command=cmd
            elif cmd=='finish' and self.phase=='ACTIVE':
                self.command=cmd
            else:return False
            return True

    def stable(self,key,condition,now,ms):
        if not condition:
            self.times.pop(key,None)
            return False
        return now-self.times.setdefault(key,now)+1e-8 >= ms/1000

    def reset_input(self):
        with self.lock:
            self.times.clear()
            self.command=None
            self.armed=False
            self.phase='RELEASE' if self.cfg['start'] in ('appear','disappear') else 'IDLE'
            self.ready=False
            self.last_at=None

    def match(self,rt,gray,key):
        reg=self.regs.get(self.cfg[key])
        method=rt._method()
        if not reg or (method==cv2.TM_CCOEFF_NORMED and reg['tpl_gray'].std()<1e-6):
            raise ValueError('觸發樣板無效')
        r=rt.base.vc._match_one_template(gray,*gray.shape,reg,method)
        if r.get('error') or r.get('score') is None or not math.isfinite(r['score']):
            raise ValueError('觸發樣板無效')
        return bool(r['pass'])

    def finish(self,rt,passed,result,reason=''):
        vis,_,rows,rules,sop=result
        self.last='PASS' if passed else 'FAIL'
        if sop:
            sop={**sop,'complete':passed,'di_result':self.last,'correction':None}
            if reason:
                sop['alarm']={**sop.get('alarm',{}),'active':True,'message':reason,'code':'FEATURE_END','seq':self.number}
        if self.output and self.cfg['output'] and not rt.stop_event.is_set() and self.output.status()['connected']:
            self.output.result(self.last)
        rt.di_cycle=None
        self.reset_input()
        return vis,passed,rows,rules,sop

    def frame(self,rt,frame,now):
        with self.lock:
            return self._frame(rt,frame,now)

    def _frame(self,rt,frame,now):
        cfg=self.cfg
        start,end=cfg['start'],cfg['end']
        active=self.phase=='ACTIVE'
        blank=(frame,False,[],[],self.engine.summary() if self.engine else None)
        if rt.cache_mgr._db_version()!=rt.active_revision:
            rt.definition_pending=True
            if active:return self.finish(rt,False,blank,'設定已變更')
            return None
        if self.last_at is not None and now-self.last_at>max(3,2/max(.1,rt.cfg.infer_fps)):
            self.times.clear()
            if active:return self.finish(rt,False,blank,'檢測中斷')
        self.last_at=now
        if self.output and not self.output.status()['connected']:
            self.error='ZLAN 通訊中斷'
            self.command=None
            self.times.clear()
            if active:return self.finish(rt,False,blank,self.error)
            return None
        di=self.output.consume_start() if start=='di' else False
        try:
            if cfg.get('start_id') or cfg.get('end_id'):
                image=rt.base._prepare_frame(frame,rt.product or {})
                gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY)
            seen=self.match(rt,gray,'start_id') if 'start_id' in cfg else None
            ended=self.match(rt,gray,'end_id') if 'end_id' in cfg else None
        except (cv2.error,ValueError,KeyError,TypeError):
            self.error='觸發樣板無效'
            self.command=None
            self.times.clear()
            if active:return self.finish(rt,False,blank,self.error)
            return None
        self.error=''
        command,self.command=self.command,None
        on=seen==(start=='appear') if seen is not None else False
        if self.phase=='RELEASE' or (start=='disappear' and not self.armed):
            if self.stable('release',not on,now,cfg['release_ms']):
                self.phase='IDLE'
                self.armed=True
                self.times.clear()
            return None
        if not active:
            fire=di if start=='di' else command=='start' if start=='manual' else self.stable('start',on,now,cfg['start_ms'])
            if not fire:return None
            self.started=now
            self.phase='ACTIVE'
            self.number+=1
            self.ready=False
            self.end_armed=False
            self.times.clear()
            rt.di_cycle=(self.number,now)
            if start=='di':self.output.start_accepted()
            if self.engine:
                self.engine.reset(reason='FEATURE_START')
                self.engine.started_ts=self.engine.expected_since_ts=time.time()
                blank=(frame,False,[],[],self.engine.summary())
        if cfg['timeout'] and now-self.started>=cfg['timeout']:
            return self.finish(rt,False,blank,'整輪檢測逾時')
        if command=='finish':
            return self.finish(rt,self.ready,blank,'' if self.ready else '必要檢查尚未完成')
        if seen is not None:
            removed=self.stable('release',not on,now,cfg['release_ms'])
            if removed:
                ok=end=='release' and self.ready
                result=self.finish(rt,ok,blank,'' if ok else '啟動特徵提前解除')
                self.phase='IDLE'
                self.armed=True
                return result
            if not on:
                if self.engine:self.engine.interrupt('FEATURE_GAP')
                self.times.pop('end',None)
                return None
        if ended is not None:
            condition=ended==(end=='appear')
            if not condition:self.end_armed=True
            if self.stable('end',condition and self.end_armed,now,cfg['end_ms']):
                return self.finish(rt,self.ready,blank,'' if self.ready else '必要檢查尚未完成')
        result=rt._process_inference(frame)
        vis,ok,rows,rules,sop=result
        if rt.definition_pending or rt.cache_mgr._db_version()!=rt.active_revision:
            return self.finish(rt,False,result,'設定已變更')
        if not self.engine:return self.finish(rt,bool(ok),result)
        if not sop or sop['alarm']['active'] or any(
                x['status']=='TIMEOUT' for x in sop['steps']):
            return self.finish(rt,False,result)
        self.ready=bool(sop['complete'])
        if self.ready and end=='done':return self.finish(rt,True,result)
        return vis,False,rows,rules,{**sop,'complete':False,'di_result':'ACTIVE'}
