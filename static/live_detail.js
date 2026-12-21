// Keep the operator's result/raw preference through camera startup and reconnects.
function effectiveLiveView(){return viewMode==='result'&&lastStatus.inference_ready&&lastStatus.frame_fresh?'result':'raw'}
function labelScoreModel(r){
 const number=v=>v!==null&&v!==undefined&&v!==''&&Number.isFinite(Number(v));
 const valid=number(r.score)&&number(r.threshold)&&!r.error;
 const score=Number(r.score),threshold=number(r.threshold)?Number(r.threshold):NaN,ng=r.sample_role==='NG';
 const hit=valid&&(typeof r.matched==='boolean'?r.matched:score>=threshold);
 return {valid,score,threshold,ng,hit,color:!valid?'unknown':ng?(hit?'bad':'good'):(hit?'good':'bad'),
  text:!valid?'無有效分數':ng?(hit?'NG 命中':'NG 未命中'):(hit?'符合':'未符合')};
}
function setLiveExpanded(on){
 const card=document.querySelector('.camera-card');card.classList.toggle('live-expanded',on);
 document.body.classList.toggle('live-expanded-open',on);
 liveDisplay.expand(on);
 mountFloatingFlow(on);
 document.getElementById('expandLive').textContent=on?'縮小畫面':'放大畫面';
 document.getElementById('expandLive').setAttribute('aria-expanded',String(on));
}
async function toggleLiveExpanded(){
 const card=document.querySelector('.camera-card');
 if(card.classList.contains('live-expanded')){
  if(document.fullscreenElement===card)try{await document.exitFullscreen()}catch{}
  setLiveExpanded(false);return;
 }
 setLiveExpanded(true);
 // Window-sized expansion remains usable if native fullscreen is unavailable.
 if(card.requestFullscreen)try{await card.requestFullscreen()}catch{}
}
document.addEventListener('fullscreenchange',()=>{if(!document.fullscreenElement)setLiveExpanded(false)});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!document.fullscreenElement)setLiveExpanded(false)});

let floatingFlow=null,floatingHomes=[],floatingPosition=null,flowMoved=false;
function clampFloatingFlow(){
 if(!floatingFlow||floatingFlow.hidden)return;
 const host=document.querySelector('.camera-card'),header=host.querySelector('.cardhead');
 const top=header.offsetHeight+8,margin=8;
 floatingFlow.style.maxHeight=Math.max(80,host.clientHeight-top-margin)+'px';
 const maxX=Math.max(margin,host.clientWidth-floatingFlow.offsetWidth-margin);
 const maxY=Math.max(top,host.clientHeight-floatingFlow.offsetHeight-margin);
 const pos=flowMoved&&floatingPosition||{x:maxX,y:top};
 floatingPosition={x:Math.max(margin,Math.min(maxX,pos.x)),y:Math.max(top,Math.min(maxY,pos.y))};
 floatingFlow.style.left=floatingPosition.x+'px';floatingFlow.style.top=floatingPosition.y+'px';
}
function toggleFloatingFlow(){
 const body=document.getElementById('floatingFlowBody'),button=document.getElementById('floatingFlowToggle');
 body.hidden=!body.hidden;button.textContent=body.hidden?'展開':'收起';button.setAttribute('aria-expanded',String(!body.hidden));
 floatingFlow.classList.toggle('folded',body.hidden);clampFloatingFlow();
}
function mountFloatingFlow(on){
 if(on&&!floatingFlow){
  floatingFlow=document.createElement('section');floatingFlow.id='floatingFlow';
  floatingFlow.setAttribute('aria-label','檢測操作面板');
  floatingFlow.innerHTML='<div class="floating-flow-handle"><button type="button" id="floatingFlowDrag" aria-label="拖曳面板；方向鍵移動">⠿ <span>檢測操作</span></button><span id="floatingFlowSummary" role="status"></span><button type="button" id="floatingFlowToggle" aria-controls="floatingFlowBody" aria-expanded="true">收起</button></div><div id="floatingFlowDiagram"></div><div id="floatingFlowBody"></div>';
  document.querySelector('.camera-card').appendChild(floatingFlow);
  document.getElementById('floatingFlowToggle').onclick=toggleFloatingFlow;
  const handle=document.getElementById('floatingFlowDrag');let drag=null;
  handle.addEventListener('pointerdown',e=>{if(e.button!==0)return;clampFloatingFlow();drag={id:e.pointerId,x:e.clientX,y:e.clientY,...{left:floatingPosition.x,top:floatingPosition.y}};handle.setPointerCapture(e.pointerId);e.preventDefault()});
  handle.addEventListener('pointermove',e=>{if(!drag||drag.id!==e.pointerId)return;flowMoved=true;floatingPosition={x:drag.left+e.clientX-drag.x,y:drag.top+e.clientY-drag.y};clampFloatingFlow()});
  const finish=()=>{drag=null};handle.addEventListener('pointerup',finish);handle.addEventListener('pointercancel',finish);handle.addEventListener('lostpointercapture',finish);
  handle.addEventListener('keydown',e=>{const delta={ArrowLeft:[-20,0],ArrowRight:[20,0],ArrowUp:[0,-20],ArrowDown:[0,20]}[e.key];if(!delta)return;e.preventDefault();clampFloatingFlow();flowMoved=true;floatingPosition={x:floatingPosition.x+delta[0],y:floatingPosition.y+delta[1]};clampFloatingFlow()});
 }
 if(!floatingFlow)return;
 if(on){
  if(!floatingHomes.length){
   const cards=[document.getElementById('packagingCard'),document.getElementById('flow').closest('section'),document.getElementById('manualInspectionCard')];
   for(const card of cards){const marker=document.createComment('floating-panel-home');card.before(marker);floatingHomes.push({card,marker});document.getElementById('floatingFlowBody').appendChild(card)}
  }
  floatingFlow.hidden=false;updateFloatingFlow(lastStatus);clampFloatingFlow();
 }else{
  for(const {card,marker} of floatingHomes){marker.replaceWith(card)}floatingHomes=[];floatingFlow.hidden=true;
 }
}
function liveRoute(d){
 return d.sop?.routing||(d.rules||[]).find(rule=>rule.group_type==='routing')?.routing;
}

function featureHint(d){
 const f=d.feature_cycle;
 if(!f||!d.running||!d.frame_fresh||d.definition_pending)return '';
 if(f.error)return f.error;
 if(f.phase==='ACTIVE')return f.ready?'等待結束條件':'';
 if(f.phase==='RELEASE')return '等待啟動條件解除';
 if(f.start==='disappear'&&!f.armed)return '等待啟動特徵出現';
 return {manual:'等待手動開始',di:'待機',appear:'等待啟動特徵出現',disappear:'等待啟動特徵消失'}[f.start];
}
function triggerStatus(d){
 if(d.feature_cycle&&(d.feature_cycle.error||!d.result_fresh||d.feature_cycle.ready))return featureHint(d);
 const io=d.workflow_io;
 if(!io?.trigger||!d.running||!d.frame_fresh||d.definition_pending)return '';
 if(!io.connected)return 'ZLAN 通訊中斷';
 if(io.trigger==='sequence'){
  if(io.phase==='PENDING')return '等待流程開始';
  if(io.phase==='BUSY')return d.display_event||!d.result_fresh?'進行中':'';
  if(io.last_output?.ok===false&&io.phase==='IDLE'&&(!io.last_start||io.last_output.at>=io.last_start))return 'ZLAN 回傳失敗';
  if(!d.result_fresh)return '待機';
  return '';
 }
 if(io.trigger==='polling'&&(io.phase==='PENDING'||io.phase==='BUSY'))return '等待單張判定';
 if(io.last_output?.ok===false&&io.phase==='IDLE'&&(!io.last_start||io.last_output.at>=io.last_start))return 'ZLAN 回傳失敗';
 if(io.trigger==='polling'&&!d.result_fresh)return '待機';
 return '';
}
function emptyFlowMessage(d){
 if(triggerStatus(d))return triggerStatus(d);
 const route=liveRoute(d);
 if(route?.action==='fail')return '未符合任何分支';
 if(d.sop?.alarm?.active)return '流程異常，請確認警報';
 if(route?.action==='bypass'){
  return d.frame_pass===true?'免檢 PASS':'等待免檢條件確認';
 }
 if(!d.sop)return '單張檢查 · 每張影像獨立判定';
 return '等待分流辨識';
}

// Use current rule results, not latched SOP completion, for a single step.
function floatingFlowSummaryModel(d){
 const held=liveNotice.model(d);if(held)return {...held,tone:held.tone==='pass'?'good':held.tone==='fail'?'bad':'neutral',alarm:!!d.sop?.alarm?.active};
 const sop=d.sop||{},alarm=!!(sop.alarm?.active||d.packaging?.alarm?.active);
 if(d.feature_cycle||d.workflow_io?.trigger==='sequence'||(sop.enabled!==false&&Array.isArray(sop.steps)&&sop.steps.length>1)){const m=compactVerdictModel(d);return {...m,tone:m.tone==='pass'?'good':m.tone==='fail'?'bad':'neutral',alarm};}
 const result=(text,tone='neutral',name='')=>({text,tone,name,alarm});
 if(triggerStatus(d))return result(triggerStatus(d));
 if(!d.inference_ready||!d.frame_fresh||d.definition_pending)return result('等待有效檢測結果');
 const p=d.packaging;
 const waiting={WAIT_CLEAR:'請先清空檢測區',WAIT_READY:'等待下一輪',FAULT:'檢測已停止'};
 if(p&&waiting[p.state])return result(waiting[p.state],p.state==='FAULT'?'bad':'neutral');
 const steps=Array.isArray(sop.steps)?sop.steps:[];
 if(liveRoute(d)?.action==='fail')return result('FAIL','bad',liveTranslate('未符合任何分支'));
 if(!steps.length&&liveRoute(d)){
  const text=emptyFlowMessage(d);
  return result(text,text==='免檢 PASS'?'good':alarm?'bad':'neutral');
 }
 if(!d.sop)return result('單張檢查');
 if(steps.length===1){
  const rule=(d.rules||[]).find(r=>r.id!=null&&String(r.id)===String(steps[0].id));
  if(typeof rule?.pass!=='boolean')return result('等待有效檢測結果');
  return result(rule.pass?'PASS':'FAIL',rule.pass?'good':'bad');
 }
 if(p?.state==='READY_TO_REMOVE')return result('最終確認完成，請取走','good');
 if(sop.steps_complete||sop.complete)return result('步驟已完成',alarm?'neutral':'good');
 const index=steps.findIndex(s=>String(s.id)===String(sop.current_step_id));
 if(index>=0)return result('目前步驟','neutral',`${index+1} / ${steps.length} · ${steps[index].name||sop.current_step_name||''}`);
 return result(steps.length?'等待檢測':'尚未設定步驟');
}
function correctionModel(d){
 const c=d.sop?.correction;
 if(!c||!d.running||!d.frame_fresh||!d.inference_ready||d.definition_pending||d.sop?.alarm?.active||
    d.packaging?.pause_reason||d.workflow_io?.connected===false||d.feature_cycle?.error||
    ['PASS','FAIL'].includes(d.sop.di_result))return null;
 const text=c.invalid?'等待有效檢測結果':c.can_ack?'等待人工確認':'NG・等待修正';
 const name=(c.ng_hits||[]).slice(0,2).map(h=>'#'+h.step+' · '+h.name+(Number.isFinite(h.score)?' · '+h.score.toFixed(4):'')).join(' / ');
 return {text,name,title:text,tone:c.can_ack||c.invalid?'warn':'fail'};
}
function stepNG(step,sop){
 if(sop?.correction)return !!step&&sop.correction.ng_step_ids.includes(step.id);
 const a=sop?.alarm;
 return !!(step&&a?.active&&a.code==='VISUAL_NG'&&(a.ng_step_ids||[a.step_id]).some(id=>String(id)===String(step.id)));
}
function floatingFlowDiagramHTML(d){
 const sop=d.sop||{},steps=Array.isArray(sop.steps)?sop.steps:[];
 if(steps.length<2)return '';
 const fresh=!!(d.inference_ready&&d.frame_fresh&&!d.definition_pending);
 const waiting=['WAIT_CLEAR','WAIT_READY','FAULT'].includes(d.packaging?.state);
 return `<ol class="compact-flow" style="--step-columns:${Math.min(4,steps.length)}">`+steps.map((s,i)=>{
  const done=fresh&&!waiting&&s.status==='DONE';
  const current=fresh&&!waiting&&!done&&String(s.id)===String(sop.current_step_id);
  const ng=stepNG(s,sop),alarm=ng||fresh&&sop.alarm?.active&&String(sop.alarm.step_id)===String(s.id);
  const state=done?'done':current?'current':'pending';
  const label=ng?'NG':done?'完成':current?'目前步驟':'未完成';
  const name=String(s.name||'');
  return `<li class="compact-step ${state}${alarm?' alarm':''}"${current?' aria-current="step"':''}><span class="compact-node" aria-hidden="true">${done?'✓':i+1}</span><span class="compact-step-name" data-i18n-skip>${i+1}. ${esc(name)}</span><span class="compact-step-state">${!fresh&&!ng?'等待有效檢測結果':label}</span>${alarm?'<span class="compact-step-alarm" aria-label="警報">!</span>':''}</li>`;
 }).join('')+'</ol>';
}
function updateFloatingFlow(d){

 if(!floatingFlow||floatingFlow.hidden)return;
 const summary=document.getElementById('floatingFlowSummary'),m=floatingFlowSummaryModel(d);
 const html=`<span class="floating-summary-state ${m.tone}">${esc(m.text)}</span>${m.name?`<span class="floating-summary-name" data-i18n-skip>${esc(m.name)}</span>`:''}${m.alarm?'<span class="floating-summary-alarm">⚠ 警報待確認</span>':''}`;
 if(summary.innerHTML!==html)summary.innerHTML=html;
 const diagram=document.getElementById('floatingFlowDiagram'),diagramHTML=floatingFlowDiagramHTML(d);
 if(diagram.innerHTML!==diagramHTML)diagram.innerHTML=diagramHTML;
 floatingFlow.classList.toggle('has-diagram',!!diagramHTML);
 clampFloatingFlow();
}
window.addEventListener('resize',clampFloatingFlow);
document.addEventListener('fullscreenchange',clampFloatingFlow);

// Use explicit SOP state for sequential work; frame_pass remains single-inspection only.
function compactVerdictModel(d){
 const held=liveNotice.model(d);if(held)return held;
 const sop=d.sop||{},pack=d.packaging||sop.packaging;
 const all=Array.isArray(sop.steps)?sop.steps:[];
 const steps=all.filter(s=>s.required!==false),total=steps.length;
 const multi=sop.enabled!==false&&all.length>1&&total>0;
 const result=(text,tone='idle',name='',title=text)=>({text,tone,name,title});
 if(['OFFLINE','ERROR','RECONNECTING'].includes(d.status))return result('檢測中斷','warn');
 if(d.definition_pending)return result('待套用');
 if(!d.running)return result('未啟動');
 const trigger=triggerStatus(d);
 if(trigger)return result(trigger,trigger.startsWith('ZLAN')||d.feature_cycle?.error?'warn':'idle');
 if(!d.frame_fresh||!d.inference_ready||d.result_fresh===false)return result('檢測中斷','warn','','等待有效影像與檢測結果');
 if(sop.alarm?.active&&sop.alarm.code==='STEP_MISS')return result('FAIL','fail',sop.alarm.step_name||liveTranslate('OK 樣板未符合'));
 if(liveRoute(d)?.action==='fail')return result('FAIL','fail',liveTranslate('未符合任何分支'));
 if(d.workflow_io?.trigger==='sequence'||(d.feature_cycle&&d.sop)){
  if(sop.di_result==='FAIL')return result('FAIL','fail',sop.alarm?.message||sop.current_step_name||'');
  if(sop.di_result==='PASS')return result(sop.routing?.action==='bypass'?'免檢 PASS':'PASS','pass',sop.routing?.branch_name||'');
  if(sop.routing?.current_switch_id)return result('辨識中','progress');
  if(!multi)return result('進行中','progress',sop.current_step_name||'');
 }
 if(multi){
  const index=steps.findIndex(s=>String(s.id)===String(sop.current_step_id));
  const current=index>=0?steps[index]:null;
  const number=index>=0?index+1:total;
  const name=current?.name||'';
  const counter=`${number}/${total}`;
  const hint=`目前第 ${number} 步，共 ${total} 個必要步驟`;
  if(sop.alarm?.active||sop.state==='ALARM'||pack?.state==='FAULT'||pack?.pause_reason)
   return result(`異常 · ${counter}`,'fail',name,sop.alarm?.message||pack?.pause_reason||pack?.error||hint);
  if(pack&&['WAIT_CLEAR','WAIT_READY'].includes(pack.state))
   return result(`待開始 · 0/${total}`,'idle','',pack.state==='WAIT_CLEAR'?'請先清空檢測區':'等待下一件');
  if(sop.complete===true&&(!pack||pack.state==='READY_TO_REMOVE'))
   return result(`完成 · ${total}/${total}`,'pass','','全部必要步驟與最終條件已完成');
  if(sop.steps_complete===true)return result(`最終確認 · ${total}/${total}`,'progress','','步驟已完成，等待最終條件成立');
  if(current?.status==='DETECTING')return result(`確認中 · ${counter}`,'progress',name,hint);
  if(sop.state==='WAITING'&&!sop.started_at&&!steps.some(s=>s.status==='DONE'))
   return result(`待開始 · 0/${total}`,'idle',steps[0]?.name||'');
  return result(`進行中 · ${counter}`,'progress',name,hint);
 }
 if(pack&&['WAIT_CLEAR','WAIT_READY','FAULT'].includes(pack.state))return result('WAIT');
 if(typeof d.frame_pass!=='boolean')return result('WAIT');
 return result(d.frame_pass?'PASS':'FAIL',d.frame_pass?'pass':'fail','','檢測'+(d.frame_pass?'合格':'不合格'));
}
const liveTranslate=text=>window.VisionEdgeI18n?.t(text)??text;
document.addEventListener('visionedge:languagechange',()=>{
 renderCompactVerdict(lastStatus||{});
});
// Presentation only. Never delay a trigger, a DO pulse or the stream.
const liveNotice=(()=>{
 const get=id=>document.getElementById(id),badge=get('decisionBadge'),still=get('decisionStill');
 const line=get('liveSweep'),frame=get('resultFrame'),back=get('resumeLive'),viewer=get('viewer');
 const defaults={passSec:1,failSec:30,showStill:true,showFrame:true},key='visionedge.notice.v1';
 let wasFixing=false;
 let prefs={...defaults},active=null,seen='',product,continuous='',timer,warning='',state={};
 const seconds=n=>Number.isFinite(n)?Math.min(120,Math.max(0,Math.round(n*10)/10)):0;
 function controls(){
  for(const [id,v] of Object.entries(prefs))get(id)[typeof v==='boolean'?'checked':'value']=v;
 }
 try{
  const p=JSON.parse(localStorage.getItem(key)||'{}');
  for(const id in defaults)if(typeof p[id]===typeof defaults[id])prefs[id]=typeof p[id]==='boolean'?p[id]:seconds(p[id]);
 }catch{}
 controls();
 function clear(){
  clearTimeout(timer);active=null;
  still.hidden=frame.hidden=badge.hidden=true;
  still.removeAttribute('src');
 }
 function paint(){
  if(!active&&!warning)return;
  viewer.style.setProperty('--decision',warning?'#995700':active.pass?'#008649':'#c51937');
  frame.hidden=!prefs.showFrame;
  back.hidden=!!warning;
  back.textContent=liveTranslate('返回即時');
  badge.firstElementChild.textContent=warning?liveTranslate(warning):
   liveTranslate(active.text)+(active.reason?' · '+liveTranslate(active.reason):'')+(still.hidden?'':' · '+liveTranslate('判定影像'));
  badge.hidden=false;
 }
 function begin(event,url){
  clear();
  const pass=event.verdict==='PASS',duration=pass?prefs.passSec:prefs.failSec;
  if(!duration||event.age>duration+1)return;
  const entry=active={pass,text:pass?(event.bypass?'免檢 PASS':'PASS'):'FAIL',photo:event.photo,eventKey:event.key,reason:!pass&&!event.photo&&['STEP_SKIPPED','STEP_TIMEOUT','STEP_MISS','VISUAL_NG'].includes(state.sop?.alarm?.code)?state.sop.alarm.message:''};
  paint();
  const pack=state.packaging||state.sop?.packaging;
  if(url&&prefs.showStill&&viewMode!=='raw'&&!(pack?.live_until_removal&&pack.state==='READY_TO_REMOVE')){
   still.onload=()=>{if(active===entry){still.hidden=false;paint()}};
   still.src=url;
  }
  timer=setTimeout(dismiss,duration*1000);
 }
 function dismiss(){clear();paint();renderCompactVerdict(state);updateFloatingFlow(state)}
 back.onclick=dismiss;
 get('viewRaw').addEventListener('click',dismiss);
 function save(){
  controls();try{localStorage.setItem(key,JSON.stringify(prefs))}catch{}
  dismiss();
 }
 for(const id in defaults)get(id).addEventListener('change',()=>{
  const el=get(id);
  prefs[id]=el.type==='checkbox'?el.checked:el.value===''?defaults[id]:seconds(el.valueAsNumber);
  save();
 });
 get('resultDefault').addEventListener('click',()=>{prefs={...defaults};save()});
 function update(d){
  state=d;
  const io=d.workflow_io||{},f=d.feature_cycle,p=d.packaging||d.sop?.packaging,s=d.sop||{};
  const online=d.running&&d.frame_fresh&&!d.definition_pending&&!['OFFLINE','RECONNECTING','ERROR'].includes(d.status);
  const di=['polling','sequence'].includes(io.trigger);
  const busy=di&&['PENDING','BUSY'].includes(io.phase);
  const work=busy||f?.phase==='ACTIVE'||p?.state==='ACTIVE';
  const alarm=online&&(io.connected===false?'ZLAN 通訊中斷':f?.error||
    (io.last_output?.ok===false&&!work&&io.phase!=='OUTPUT'&&(!io.last_start||io.last_output.at>=io.last_start)?'ZLAN 回傳失敗':''));
  line.hidden=!(online&&io.connected&&!alarm&&(busy||f?.start==='di'&&f.phase==='ACTIVE'||p?.state==='ACTIVE'&&!p.pause_reason&&!f&&!io.trigger));
  if(product!==d.product_id||!online){
   clear();product=d.product_id;continuous='';warning='';
   if(!online){if(d.display_event)seen=d.display_event.key;return}
  }
  if(warning&&!alarm){clear();warning=''}
  const fixing=correctionModel(d);
  if(fixing&&!alarm){
   clear();continuous='';warning='';
   viewer.style.setProperty('--decision',fixing.tone==='fail'?'#b51d2e':'#985300');
   frame.hidden=!prefs.showFrame;
   badge.hidden=false;back.hidden=true;
   badge.firstElementChild.textContent=[liveTranslate(fixing.text),fixing.name].filter(Boolean).join(' · ');
   wasFixing=true;return;
  }
  if(wasFixing){clear();wasFixing=false}
  if(alarm||work||p?.state==='FAULT'||p?.pause_reason){
   clear();warning=alarm||'';continuous='';
   if(d.display_event)seen=d.display_event.key;
   paint();return;
  }
  const e=d.display_event;
  if(di||f||p||e||active?.eventKey){
   continuous='';
   if(!e||di&&e.cycle!==io.sequence||f&&e.cycle!==f.number||p?.cycle_id&&p.cycle_id!==e.cycle){
    if(!active?.photo)clear();
    return;
   }
   if(seen!==e.key){
    seen=e.key;begin(e,'/api/edge/display.jpg?key='+encodeURIComponent(e.key));
   }
  }else if(!active?.photo){
   const route=liveRoute(d),valid=d.inference_ready&&d.result_fresh!==false;
   const flow=s.enabled&&(s.steps?.length||route);
   const value=!valid?'':s.alarm?.active||route?.action==='fail'?'FAIL':
    flow?s.complete?'PASS':'':route?.current_switch_id||['UNKNOWN','CONFLICT','INVALID'].includes(route?.state)?'':
    typeof d.frame_pass==='boolean'?d.frame_pass?'PASS':'FAIL':'';
   if(value!==continuous){
    continuous=value;clear();
    if(value)begin({verdict:value,bypass:route?.action==='bypass'});
   }
  }
  paint();
 }
 function model(d){
  if(d!==state)return null;
  if(!warning&&correctionModel(d))return correctionModel(d);
  if(!warning&&d.packaging?.state==='REJECTED'&&d.frame_fresh)return {text:'FAIL',name:'請移除本件',title:'FAIL',tone:'fail'};
  if(!warning&&!active&&d.sop?.enabled&&!d.sop.complete&&!d.sop?.alarm?.active&&!d.feature_cycle&&!d.workflow_io?.trigger&&!d.packaging&&d.inference_ready&&d.sop.steps?.length===1)
   return {text:'進行中',title:'進行中',name:d.sop.current_step_name||'',tone:'progress'};
  if(!warning&&!active&&d.running&&d.frame_fresh&&!d.definition_pending&&
     (d.feature_cycle?.phase==='ACTIVE'&&(!d.result_fresh||d.display_event)||
      d.packaging?.state==='ACTIVE'&&!d.packaging.pause_reason&&!d.sop?.alarm?.active&&!(d.sop?.steps?.length>1)))
   return {text:'進行中',title:'進行中',tone:'progress',name:''};
  const io=d.workflow_io;
  if(!warning&&!active&&d.running&&d.frame_fresh&&!d.definition_pending&&
      ['sequence','polling'].includes(io?.trigger)&&['OUTPUT','IDLE'].includes(io.phase)&&d.display_event)
   return {text:'待機',title:'待機',tone:'idle',name:''};
  const text=warning||active?.text;
  return text?{text,title:text,name:'',tone:warning?'warn':active.pass?'pass':'fail'}:null;
 }
 function photo(last){
  if(last&&['OK','NG'].includes(last.verdict)&&!warning&&state.frame_fresh&&line.hidden){
   begin({verdict:last.verdict==='OK'?'PASS':'FAIL',photo:true},'/api/edge/history/'+encodeURIComponent(last.id)+'/result');
   renderCompactVerdict(state);
  }
 }
 return {update,model,dismiss,photo,holdingNG:()=>!!active&&!active.pass&&!active.photo&&state.sop?.alarm?.code==='VISUAL_NG'};
})();
function renderCompactVerdict(d){
 liveNotice.update(d);
 liveDisplay.render(d);
 const el=document.getElementById('verdict'),m=compactVerdictModel(d);if(!el)return;

 const text=liveTranslate(m.text);if(el.textContent!==text)el.textContent=text;
 el.className='compact-verdict '+m.tone;el.title=liveTranslate(m.title);
 let name=document.getElementById('verdictStepName');
 if(!name){name=document.createElement('span');name.id='verdictStepName';name.setAttribute('data-i18n-skip','');el.after(name);}
 name.textContent=m.name;name.title=m.name;name.hidden=!m.name;
}

// Expanded result is a view of the current status only. Never latch a previous PASS.
function expandedResultModel(d){
 const held=liveNotice.model(d);if(held)return held;
 const model=compactVerdictModel(d),s=d.sop||{},p=d.packaging||s.packaging;
 if(triggerStatus(d)||!d.running||!d.frame_fresh||!d.inference_ready||d.result_fresh===false||d.definition_pending||
    ['OFFLINE','ERROR','RECONNECTING'].includes(d.status))return model;
 if(s.alarm?.code==='STEP_MISS'||s.di_result==='FAIL'||liveRoute(d)?.action==='fail')return model;
 const route=liveRoute(d);
 if(s.alarm?.active||p?.alarm?.active||p?.state==='FAULT'||p?.pause_reason||route?.state==='INVALID')
  return {text:'異常',tone:'fail',name:s.alarm?.message||p?.alarm?.message||p?.pause_reason||p?.error||route?.errors?.[0]||''};
 if(['WAIT_READY','WAIT_CLEAR'].includes(p?.state))return {text:'WAIT',tone:'idle',name:p.state==='WAIT_CLEAR'?'請先清空檢測區':'等待下一件'};
 if(route?.action==='bypass'){
  const passed=d.frame_pass===true&&(!s.enabled||s.complete===true)&&(!p||p.state==='READY_TO_REMOVE');
  return {text:passed?'免檢 PASS':'確認中',tone:passed?'bypass':'progress',name:route.branch_name||''};
 }
 if(!s.enabled&&['UNKNOWN','CONFLICT'].includes(route?.state))return model;
 if(route?.current_switch_id||['UNKNOWN','CONFLICT'].includes(route?.state))
  return {text:'辨識中',tone:'progress',name:route.state==='CONFLICT'?'多條分支符合':'等待確認條件'};
 const [label,count]=model.text.split(' · ');
 return {...model,text:label==='完成'?'PASS':label,count,name:model.name||s.steps?.find(step=>step.id===s.current_step_id)?.name||route?.branch_name||''};
}

const liveDisplay=(()=>{
 const get=id=>document.getElementById(id);
 const box=get('largeResult'),menu=get('resultMenu'),button=get('resultOptions'),viewer=get('viewer');
 const head=button.parentElement,key='visionedge.live.display.v1';
 const defaults={mode:'float',size:36,name:true,count:true,x:0,y:0};
 const prefs={...defaults};
 let active=false,floating=false,drag=null,current={};
 const unit=n=>Number.isFinite(n)?Math.max(0,Math.min(1,n)):0;
 try{
  const saved=JSON.parse(localStorage.getItem(key)||'{}');
  if(['float','top','hide'].includes(saved.mode))prefs.mode=saved.mode;
  if([18,36,64,96].includes(saved.size))prefs.size=saved.size;
  for(const k of ['name','count'])if(typeof saved[k]==='boolean')prefs[k]=saved[k];
  prefs.x=unit(saved.x);prefs.y=unit(saved.y);
 }catch{}
 function save(){try{localStorage.setItem(key,JSON.stringify(prefs))}catch{}}
 function showMenu(open){
  menu.hidden=!open;button.setAttribute('aria-expanded',String(open));
  if(!open)return;
  const r=button.getBoundingClientRect();
  menu.style.left=Math.max(4,Math.min(innerWidth-menu.offsetWidth-6,r.right-menu.offsetWidth))+'px';
  menu.style.top=Math.max(4,Math.min(innerHeight-menu.offsetHeight-6,r.bottom+6))+'px';
 }
 function bounds(){return [Math.max(0,viewer.clientWidth-box.offsetWidth-20),Math.max(0,viewer.clientHeight-box.offsetHeight-20)]}
 function position(){
  if(!floating||!active)return;
  const [w,h]=bounds();
  box.style.left=Math.round(10+w*prefs.x)+'px';box.style.top=Math.round(10+h*prefs.y)+'px';
 }
 function move(x,y){
  const [w,h]=bounds();
  prefs.x=w?unit((x-10)/w):0;prefs.y=h?unit((y-10)/h):0;position();
 }
 function render(d){
  current=d;
  if(!active||box.hidden)return;
  const m=expandedResultModel(d);
  const detail=[prefs.count&&m.count,prefs.name&&(m.name===d.sop?.steps?.find(x=>x.id===d.sop?.current_step_id)?.name?m.name:liveTranslate(m.name))].filter(Boolean).join(' · ');
  const text=liveTranslate(m.text);if(box.firstChild.textContent!==text)box.firstChild.textContent=text;
  if(box.lastChild.textContent!==detail)box.lastChild.textContent=detail;
  if(box.dataset.tone!==m.tone)box.dataset.tone=m.tone;
  box.title=[detail,floating?liveTranslate('拖曳或使用方向鍵移動'):''].filter(Boolean).join(' ／ ');
 }
 function apply(){
  floating=active&&prefs.mode==='float'&&innerWidth>=760;
  box.hidden=!active||prefs.mode==='hide';
  const host=floating?viewer:head;
  if(box.parentElement!==host)host.appendChild(box);
  box.tabIndex=floating?0:-1;
  box.style.setProperty('--size',prefs.size+'px');
  get('resultMode').value=prefs.mode;get('resultSize').value=prefs.size;
  get('resultName').checked=prefs.name;get('resultCount').checked=prefs.count;
  get('resultReset').disabled=!floating;
  get('resultHint').textContent=floating?'拖曳卡片或用方向鍵移動。':prefs.mode==='float'?'窄螢幕自動使用頂部狀態列。':'設定會保留在此瀏覽器。';
  render(current);position();clampFloatingFlow();
  if(!menu.hidden)showMenu(true);
 }
 button.onclick=()=>showMenu(menu.hidden);
 document.addEventListener('pointerdown',e=>{if(!menu.hidden&&!menu.contains(e.target)&&!button.contains(e.target))showMenu(false)});
 document.addEventListener('keydown',e=>{
  if(e.key==='Escape'&&!menu.hidden){e.stopImmediatePropagation();showMenu(false);button.focus()}
 },true);
 menu.onchange=()=>{
  Object.assign(prefs,{mode:get('resultMode').value,size:Number(get('resultSize').value),name:get('resultName').checked,count:get('resultCount').checked});
  apply();save();
 };
 get('resultReset').onclick=()=>{prefs.x=prefs.y=0;apply();save()};
 get('resultDefault').onclick=()=>{Object.assign(prefs,defaults);apply();save()};
 box.onpointerdown=e=>{
  if(!floating||e.button!==0||drag)return;
  drag={id:e.pointerId,x:e.clientX-box.offsetLeft,y:e.clientY-box.offsetTop};
  box.setPointerCapture(e.pointerId);
 };
 box.onpointermove=e=>{if(drag?.id===e.pointerId)move(e.clientX-drag.x,e.clientY-drag.y)};
 box.onlostpointercapture=()=>{drag=null;save()};
 box.onkeydown=e=>{
  const delta={ArrowLeft:[-16,0],ArrowRight:[16,0],ArrowUp:[0,-16],ArrowDown:[0,16]}[e.key];
  if(!floating||!delta)return;
  e.preventDefault();move(box.offsetLeft+delta[0],box.offsetTop+delta[1]);save();
 };
 window.addEventListener('resize',()=>{if(active)apply()});
 if(window.ResizeObserver){
  const observer=new ResizeObserver(()=>{if(active){position();clampFloatingFlow()}});
  for(const node of [viewer,box,head])observer.observe(node);
 }
 return {render,expand(on){active=on;showMenu(false);apply()}};
})();
