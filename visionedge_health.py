"""Read-only VisionEdge Linux snapshot. Run in the VisionEdge folder. No network."""
import os, sys, time, re, sqlite3, configparser, subprocess, shutil
from pathlib import Path
def read(p):
    try: return Path(p).read_text(errors='replace').strip()
    except OSError: return ''
def info(*a):print(*a,flush=True)
def sql(p,q):
    if not p.is_file():return
    try:
        with sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True,timeout=.2) as db:
            start=time.monotonic()
            db.set_progress_handler(lambda:int(time.monotonic()-start>1),1000)
            info(p.name,db.execute(q).fetchmany(30))
        db.close()
    except sqlite3.Error as e:info('DB unavailable',e)
def events():
    try:
        log=subprocess.run(['dmesg'],capture_output=True,timeout=4).stdout.decode(errors='replace')
        info('kernel events (last 16):')
        for line in [s for s in log.splitlines() if re.search(r'oom.kill|out of memory|killed process|throttl|thermal.*(critical|shutdown)|watchdog.*lockup|segfault|I/O error|hung task|qmmf.*(error|fail)',s,re.I)][-16:]:info(line[:220])
        if not log:info('kernel log unavailable')
    except (OSError,subprocess.TimeoutExpired):info('dmesg unavailable')
def check(root):
    cfg=configparser.ConfigParser(interpolation=None,strict=False)
    try:cfg.read(root/'config/edge.ini',encoding='utf-8-sig')
    except Exception:info('config unreadable')
    info('settings', {k:v for k,v in cfg['edge'].items() if k in 'backend width height framerate infer_fps preview_quality product_id record_source recording_fps recording_max_height'.split()} if 'edge' in cfg else {})
    info('disk_free_MB',shutil.disk_usage(root).free//1048576)
    db=root/'db/inspection.db'
    info('product_id, enabled template references, full-frame references (all paths)')
    sql(db,'SELECT i.product_id,count(*),sum(coalesce(t.search_margin,0)<=0) FROM inspection_items i JOIN inspection_item_templates t ON t.item_id=i.id WHERE i.enabled=1 AND t.enabled=1 GROUP BY i.product_id')
    info('product_id, library size, full-frame templates')
    sql(db,'SELECT product_id,count(*),sum(coalesce(search_margin,0)<=0) FROM regions GROUP BY product_id')
    sql(root/'runtime_data/archive/queue.sqlite3','select state,count(*) from jobs group by state')
def sample(proc,prev,now,hz):
    info(time.strftime('%F %T'),'uptime',read(proc/'uptime').split()[:1], 'load',read(proc/'loadavg'))
    info('memory_kB',re.findall(r'^(MemAvailable|MemFree|SwapFree|SwapTotal):\s+(\d+)',read(proc/'meminfo'),re.M))
    therm=[]
    for z in Path('/sys/class/thermal').glob('thermal_zone*'):
        val=read(z/'temp')
        if val:therm.append((read(z/'type'),val))
    info('thermal_raw',therm)
    info('cpu_kHz',[read(p) for p in Path('/sys/devices/system/cpu/cpufreq').glob('policy*/scaling_cur_freq')])
    curr={}
    for p in proc.glob('[0-9]*'):
        cmd=read(p/'cmdline').replace(chr(0),' ')
        name=read(p/'comm')
        if not re.search(r'visionedge_server|production_server|edge_server|gst_record_worker|ffmpeg|qmmf|gst-launch|python',cmd+' '+name,re.I):continue
        stat=read(p/'stat').rsplit(')',1)[-1].split()
        if len(stat)<20:continue
        ticks=int(stat[11])+int(stat[12]);key=(p.name,stat[19])
        curr[key]=(ticks,now)
        old=prev.get(key)
        cpu=round(100*(ticks-old[0])/hz/(now-old[1]),1) if old else '-'
        info('pid',p.name,name,'one_core_pct',cpu,re.findall(r'^(VmRSS|VmHWM|Threads):\s+(\d+)',read(p/'status'),re.M))
    return curr
if __name__=='__main__':
    root=Path.cwd()
    check(root)
    if sys.platform.startswith('linux'):
        hz=os.sysconf('SC_CLK_TCK');prev={}
        events()
        for i in range(13):
            if i:time.sleep(5)
            prev=sample(Path('/proc'),prev,time.monotonic(),hz)
        events()

