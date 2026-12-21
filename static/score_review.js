/* Read-only, lazy score panel. Never issues an inspection command. */
window.scorePanel=(()=>{
 const el=id=>document.getElementById(id), panel=el('scoreReview'), list=el('labelScores'),
 round=el('srRound'), search=el('srSearch'), step=el('srStep'), info=el('srInfo'),
 follow=el('srFollow'), role=el('srRole'), margin=el('srMargin');
 const t=s=>window.VisionEdgeI18n?.t(s)??s;
 const state=v=>t(({PENDING:'等待',DONE:'已完成',DETECTING:'確認中',MATCH:'符合',MISS:'未命中',TIMEOUT:'逾時',LIVE:'即時'})[v]||v||'');
 let panelMode='auto',branch='';
 const statusText={UNKNOWN:'未辨識到符合的外觀',CONFLICT:'外觀辨識衝突',INVALID:'比對異常',SELECTED:'外觀確認中',
  CHOSEN:'已選擇',REJECTED:'都不符合，判定 FAIL',SKIP:'略過此分流',ELSE:'其他檢查',DIRECT:'其他產品直接免檢',PRESENCE:'產品就位後免檢',BYPASS:'指定外觀免檢'};
 const tabs=el('srTabs'),branches=el('srBranches'),appearance=el('srAppearance'),checks=el('srChecks');
 function renderBranches(isRoute){
  tabs.hidden=!data.branches?.length;
  appearance.setAttribute('aria-pressed',String(isRoute));
  checks.setAttribute('aria-pressed',String(!isRoute));
  checks.disabled=!data.hasSteps||held;appearance.disabled=held;
  for(const n of [step,search,el('srPrev'),el('srNext'),role,el('srStepHint')])n.hidden=isRoute;
  for(const n of [branches,el('srAppearanceRole'),el('srRouteHint')])n.hidden=!isRoute;
  if(!isRoute){branches.dataset.key='';return;}
  const html=data.decisions.map(d=>{
   const alert=['CONFLICT','INVALID','REJECTED'].includes(d.outcome);
   const selectedName=data.branches.find(b=>b.sid===d.sid&&b.picked)?.name;
   const badge=t(statusText[d.outcome])+(d.outcome==='CHOSEN'&&selectedName?' '+selectedName:'')+(d.confirmed===true?' · PASS':d.confirmed===false?' · '+t('等待免檢條件確認'):'');
   const rows=data.branches.filter(b=>b.sid===d.sid).map(b=>{
    const key=data.branches.indexOf(b);
    return '<button type="button" data-idx="'+key+'" aria-pressed="'+(data.selected===b.key)+'" '+(held?'disabled':'')+'><strong>'+esc(b.picked&&d.outcome==='PRESENCE'?t(b.name):b.name)+'</strong><span>'+b.hits+' / '+b.total+' · '+esc(b.logic)+'</span><b>'+esc(t(b.picked?'已選擇':b.state==='INVALID'?'比對異常':b.state==='MATCH'?'符合':'未命中'))+'</b></button>';
   }).join('');
   return '<section><div class="'+(alert?'srAlert':'')+'">'+esc(d.name)+' · '+esc(badge)+'</div>'+d.errors.map(e=>'<div class="srAlert">'+esc(t(e))+'</div>').join('')+rows+'</section>';
  }).join('');
  if(branches._html!==html){
   const scroll=branches.scrollTop,focused=branches.contains(document.activeElement)?document.activeElement.dataset.idx:null;
   branches.innerHTML=html;branches._html=html;branches.scrollTop=scroll;
   if(focused!=null)branches.querySelector('[data-idx="'+focused+'"]')?.focus({preventScroll:true});
   const active=branches.querySelector('[aria-pressed=true]');
   if(active&&branches.dataset.key!==data.selected){
    branches.dataset.key=data.selected;
    const offset=active.getBoundingClientRect().top-branches.getBoundingClientRect().top;
    if(offset<0||offset+active.offsetHeight>branches.clientHeight)branches.scrollTop+=offset-branches.clientHeight/2;
   }
  }
 }
 function switchView(mode,key=''){
  if(held)return;
  panelMode=mode;branch=key;clearTimeout(timer);
  if(!data?.rounds.find(r=>r.id===data.id)?.live)pinned=data?.id||'';
  refresh();
 }
 appearance.onclick=()=>switchView('route');checks.onclick=()=>switchView('step');
 branches.onclick=e=>{const b=e.target.closest('[data-idx]');if(b)switchView('route',data.branches[b.dataset.idx].key)};
 let held=false,data,live,version=-1,chosen='',pinned='',busy=false,serial=0,scope='',timer;
 const time=v=>v?new Date(v*1000).toLocaleTimeString(window.VisionEdgeI18n?.getLanguage()):'—';
 const setOptions=(target,items,value)=>{
  const sig=JSON.stringify(items);
  if(target.dataset.sig!==sig){
   target.replaceChildren(...items.map(([v,l])=>new Option(l,v)));
   target.dataset.sig=sig;
  }
  target.value=value;
 };
 function render(){
  if(!data)return;
  const {rounds,index=[],selected,detail:e={}}=data;
  const isRoute=data.view==='route';
  renderBranches(isRoute);
  const filter=isRoute?el('srAppearanceRole').value:role.value;
  const current=rounds.find(r=>r.id===data.id);
  setOptions(round,rounds.map((r,i)=>[r.id,t(r.snapshot?'拍照判定':i?'上一輪':r.live&&live?.running?'即時':'最近一輪')]),data.id);
  setOptions(step,index.map(i=>[i.key,(i.order?'#'+i.order+' · ':'◇ ')+i.title+'  '+state(i.state)]),selected);
  const idx=index.findIndex(i=>i.key===selected);
  el('srPrev').disabled=held||idx<=0;el('srNext').disabled=held||idx<0||idx>=index.length-1;
  follow.classList.toggle('following',panelMode==="auto"&&!held&&!chosen&&!pinned&&!search.value);
  follow.setAttribute('aria-pressed',String(follow.classList.contains('following')));
  if(!current){list._html="";info.textContent=t('等待有效檢測結果');list.replaceChildren();return}
  const header=[held?t("已凍結，背景檢測持續運作"):"",!live?.running||!live.frame_fresh?t('離線保留'):!live.result_fresh?t('保留結果'):'',
   '#'+current.product+(current.revision==null?'':' · v'+current.revision),time(e.time||current.time),(isRoute?[]:data.path||[]).map(x=>t(x)).join(' → '),isRoute&&e.title?t('查看分支')+' · '+e.title:e.title,e.logic,e.state==='INVALID'?t('比對異常'):state(e.state),t(data.reason||'')];
  info.textContent=header.filter(Boolean).join('  ·  ');
  const threshold=Math.min(1,Math.max(0,Number(margin.value)||0));
  const anyHit=e.logic==='ANY'&&e.items?.some(x=>x.sample_role!=='NG'&&x.matched);
  const rows=(e.items||[]).map(r=>{
   const m=labelScoreModel(r),route=e.kind==='route',gap=(m.ng?-1:1)*(m.score-m.threshold);
   const near=m.valid&&Math.abs(gap)<=threshold;
   const alt=!m.ng&&!m.hit&&(route||anyHit);
   const color=alt||!m.valid?'unknown':m.color;
   if(route&&(filter==='hit'&&(!m.valid||!m.hit)||filter==='miss'&&(!m.valid||m.hit)||filter==='error'&&m.valid))return '';
   if(filter==='bad'&&color!=='bad'||filter==='near'&&!near||['OK','NG'].includes(filter)&&(route||filter!==(m.ng?'NG':'OK')))return '';
   const close=m.valid&&m.score!==m.threshold&&m.score.toFixed(4)===m.threshold.toFixed(4);
   const fmt=v=>!m.valid?'—':close&&m.score.toFixed(6)===m.threshold.toFixed(6)?String(v):v.toFixed(close?6:4);
   const pct=v=>Math.min(100,Math.max(0,100*v));
   const tag=route?'◇':m.ng?'NG':'OK';
   const desc=alt&&m.valid?'未命中':m.text;
   const name=String(r.label||r.sample_id||r.id).replace(/^.*? \/ \[(OK|NG)\] /,'');
   return '<div class="label-score '+color+'"><div class="score-name">'+tag+' · '+esc(name)+'</div>'+
    '<div class="score-track">'+(m.valid?'<span class="score-fill" style="width:'+pct(m.score)+'%"></span><i class="score-threshold" style="left:'+pct(m.threshold)+'%"></i>':'')+'</div>'+
    '<div class="score-values" title="'+esc(String(r.score)+' / '+String(r.threshold))+'">'+fmt(m.score)+' / '+(Number.isFinite(m.threshold)?(m.valid?fmt(m.threshold):m.threshold.toFixed(4)):'—')+
    ' <b class="'+(near?'srNear':'')+'">'+(near?'⚠ ':'')+(m.valid?(gap>0?'+':'')+fmt(gap):'—')+'</b></div>'+
    '<div class="score-state">'+esc(t(desc))+'</div>'+(r.error?'<div class="score-error">'+esc(t(r.error))+'</div>':'')+'</div>';
  }).filter(Boolean);
  const html=rows.join('')||esc(t(!selected?'沒有符合的項目':!e.items?.length?'尚無本步分數':'沒有符合的項目'));
  if(list._html!==html){const y=list.scrollTop;list.innerHTML=html;list._html=html;list.scrollTop=y}
 }
 async function load(){
  if(held||busy||!panel.open||document.hidden||panel.getClientRects().length===0)return;
  busy=true;
  const id=serial;
  try{
   const q=new URLSearchParams({panel:panelMode,branch,round:pinned,step:chosen,q:search.value.trim()});
   const d=await req(A+'/scores?'+q);
   if(id!==serial||!panel.open)return;
   version=d.version;
   if(pinned&&pinned!==d.id&&data){
    hold(true);render();
    info.textContent=t('已超出保留範圍，請返回目前步驟');
    return;
   }
   if(data?.selected!==d.selected||data?.id!==d.id&&!d.rounds[0]?.live)list.scrollTop=0;
   data=d;render();
  }catch(e){info.textContent=t('無法讀取分數')+' · '+e.message}
  finally{busy=false;if(serial!==id)load()}
 }
 function refresh(){serial++;version=-1;load()}
 function hold(value){
  held=value;
  for(const n of [round,step,search,el('srPrev'),el('srNext'),el('srHold')])n.disabled=value;
 }
 el('srHold').onclick=()=>{if(data?.detail){serial++;hold(true);render();el('srPrev').disabled=el('srNext').disabled=true}};
 function choose(k){
  panelMode='step';chosen=k;
  if(!data?.rounds.find(r=>r.id===data.id)?.live)pinned=data?.id||'';
  refresh();
 }
 panel.ontoggle=refresh;
 step.onchange=()=>choose(step.value);
 round.onchange=()=>{panelMode='auto';branch='';pinned=round.value;chosen='';search.value='';refresh()};
 follow.onclick=()=>{clearTimeout(timer);hold(false);panelMode='auto';branch='';chosen=pinned=search.value='';refresh()};
 search.oninput=()=>{clearTimeout(timer);timer=setTimeout(()=>choose(''),200)};
 for(const [id,delta] of [['srPrev',-1],['srNext',1]])el(id).onclick=()=>choose(step.options[step.selectedIndex+delta].value);
 el('srAppearanceRole').onchange=role.onchange=margin.oninput=render;
 list.setAttribute('data-i18n-skip','');
 step.setAttribute('data-i18n-skip','');
 document.addEventListener('visionedge:languagechange',render);
 return {update(d){
  const key=[d.product_id,d.active_revision].join('/');
  if(scope!==key||d.definition_pending){
   clearTimeout(timer);hold(false);panelMode='auto';branch='';branches.hidden=tabs.hidden=true;scope=key;serial++;version=-1;data=null;chosen=pinned=search.value='';list._html='';list.replaceChildren();step.replaceChildren();round.replaceChildren();delete step.dataset.sig;delete round.dataset.sig;info.textContent='';
   if(d.definition_pending)return;
  }
  const changed=live?.frame_fresh!==d.frame_fresh||live?.result_fresh!==d.result_fresh||live?.running!==d.running;
  live=d;
  if(held&&changed)render();if(panel.open&&(changed||version!==d.score_version))load();
 }};
})();
