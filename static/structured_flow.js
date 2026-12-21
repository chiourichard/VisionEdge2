/* Node-owned editor: visible order follows the actual structured execution tree. */
const BASE=location.pathname.replace(/\/flow-studio\/?$/,'').replace(/\/$/,'');
const $=id=>document.getElementById(id),esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const uid=()=>globalThis.crypto?.randomUUID?.()||'n_'+Date.now().toString(36)+'_'+Math.random().toString(36).slice(2);
const S={pid:0,nodes:[],labels:[],config:{},packaging:{},revision:0,source:'',selected:null,dirty:false,busy:false,clipboard:null,closed:new Set(),highlight:new Set(),test:null};
async function api(path,body){const r=await fetch(BASE+path,{cache:'no-store',...(body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})});const d=await r.json();if(!r.ok)throw Error(d.error||d.message||`HTTP ${r.status}`);return d;}
function status(text,error=false){$('status').textContent=text;$('status').className=error?'error':'';}
function dirty(){S.dirty=true;S.highlight.clear();S.test=null;$('dirty').textContent='● 尚未儲存';}
function pathsOf(n){return n.fallback_case?[...n.cases,n.fallback_case]:n.cases;}
function all(nodes=S.nodes,path=[],out=[]){nodes.forEach((n,i)=>{out.push({node:n,list:nodes,index:i,path:[...path,n.type==='check'?n.step.name:n.name||'免檢放行']});if(n.type==='switch')pathsOf(n).forEach(c=>{out.push({node:c,parent:n,path:[...path,n.name,c.name]});all(c.nodes,[...path,n.name,c.name],out);});});return out;}
function find(id){return all().find(x=>x.node.id===id);}
function listFor(id){return id==='root'?S.nodes:find(id)?.node.nodes;}
function newCheck(){return {id:uid(),type:'check',final_visible:true,global_ng:false,step:{name:VisionEdgeI18n.t('新增檢查'),logic_mode:'ANY',enabled:true,required:true,min_consecutive_hits:2,hold_ms:400,timeout_sec:0,allow_out_of_order:false,latch_when_done:true,alarm_if_missing:true,samples:[]}};}
function newCase(name='條件分支'){return {id:uid(),name:VisionEdgeI18n.t(name),logic:'ALL',region_ids:[],nodes:[]};}
function cloneNode(node){const copy=structuredClone(node);function renew(n){n.id=uid();if(n.step)delete n.step.id;if(n.type==='switch')pathsOf(n).forEach(c=>{c.id=uid();c.nodes.forEach(renew);});}renew(copy);return copy;}
function insertion(key,index){return `<button class="insert" title="在此位置新增" aria-label="在此位置新增" onclick="openInsert('${key}',${index})">＋</button>`;}
function drawList(nodes,key){let h=insertion(key,0);nodes.forEach((n,i)=>{h+=drawNode(n,i)+insertion(key,i+1);});return h;}
function drawNode(n,index){const selected=S.selected===n.id?' selected':'',hit=S.highlight.has(n.id)?' test-selected':'';
 const tools=`<div class="node-tools"><button title="上移" onclick="moveNode('${n.id}',-1)">↑</button><button title="下移" onclick="moveNode('${n.id}',1)">↓</button><button title="複製獨立副本" onclick="copyNode('${n.id}')">複製</button></div>`;
 if(n.type==='check')return `<article data-node="${n.id}" data-selectable style="cursor:pointer" class="node${selected}${hit}"><div class="node-title"><span class="node-kind">檢查 ${index+1}</span><button class="name" data-i18n-skip onclick="selectNode('${n.id}')">${esc(n.step.name)}</button>${tools}</div>${S.config.enabled&&n.step.required!==false&&n.step.enabled!==false&&(!inherited(n,'miss')||!inherited(n,'timeout')||n.ng_override&&n.ng_override!=='inherit')?'<div class="node-sub"><span>自訂步驟設定</span>'+(n.miss_limit&&!inherited(n,'miss')?' · <span>連續未符合判 FAIL</span> × '+Number(n.miss_limit):'')+'</div>':''}<div class="node-sub">${n.step.samples.length} 個樣板 · ${n.step.logic_mode==='ALL'?'全部 OK 符合':'任一 OK 符合'}${n.step.enabled===false?' · 已停用':''}</div></article>`;
 if(n.type==='bypass')return `<article data-node="${n.id}" data-selectable style="cursor:pointer" class="node bypass${selected}${hit}"><div class="node-title"><button class="name" onclick="selectNode('${n.id}')">免檢 PASS · 結束本次</button>${tools}</div><div class="node-sub">不執行後續共同檢查</div></article>`;
 return `<article data-node="${n.id}" class="node switch${selected}${hit}"><div class="node-title"><span class="node-kind">條件分流</span><button class="name" data-i18n-skip onclick="selectNode('${n.id}')">${esc(n.name)}</button>${tools}</div><div class="node-sub">${S.config.enabled?'執行到此位置才辨識，選定後鎖定':'在同一張圖片中辨識路徑'}</div><div class="cases">${n.cases.map(c=>`<details data-case="${c.id}" class="case${S.selected===c.id?' selected':''}${S.highlight.has(c.id)?' test-selected':''}" ${S.closed.has(c.id)?'':'open'} ontoggle="rememberCase('${c.id}',this.open)"><summary><span data-i18n-skip>${esc(c.name)}</span><button onclick="event.preventDefault();selectNode('${c.id}')">設定條件</button></summary><div class="node-sub">${c.region_ids.length} 個外觀特徵 · ${c.logic==='ALL'?'全部符合':'任一符合'}</div><div class="sequence">${drawList(c.nodes,c.id)}${c.nodes.length?'':'<div class="empty">此分支無額外檢查，接續外層流程</div>'}</div></details>`).join('')}${fallbackCard(n)}</div><div class="join">未結束的路徑接續下方共同流程</div></article>`;
}
function rememberCase(id,open){open?S.closed.delete(id):S.closed.add(id);}
function draw(){skipHints=skipDescriptions(S.nodes);const y=scrollY;$('tree').innerHTML=S.pid?'<div class="endpoint">開始 · '+(S.config.enabled?'順序檢測':'單張檢查')+'</div><div class="sequence">'+drawList(S.nodes,'root')+'</div><div class="endpoint">完成所選路徑的必要檢查後判定</div>':'<div class="empty">請先選擇或建立檢測設定</div>';$('dirty').textContent=S.dirty?'● 尚未儲存':'';$('mode').value=S.config.enabled?'sequence':'single';scrollTo(scrollX,y);}
function selectNode(id){S.selected=id;draw();inspect();if(innerWidth<950)$('inspector').scrollIntoView({behavior:'smooth'});}
$('tree').addEventListener('click',event=>{
 if(event.target.closest('button, a, input, select, summary'))return;
 const card=event.target.closest('[data-node][data-selectable]');
 if(card&&card.dataset.node!==S.selected)selectNode(card.dataset.node);
});
function mutate(id,key,value){const obj=find(id)?.node;if(!obj)return;if(key.startsWith('step.'))obj.step[key.slice(5)]=value;else obj[key]=value;dirty();draw();if(['step.required','step.enabled'].includes(key))inspect();}
function numberField(label,n,key,low,high,step=1){const val=key.startsWith('step.')?n.step[key.slice(5)]:n[key];return `<label>${label}<input type="number" min="${low}" max="${high}" step="${step}" value="${val??0}" onchange="mutate('${n.id}','${key}',Number(this.value))"></label>`;}
function checkField(label,n,key){const val=key.startsWith('step.')?n.step[key.slice(5)]:n[key];return `<label><input type="checkbox" ${val?'checked':''} onchange="mutate('${n.id}','${key}',this.checked)"> ${label}</label>`;}
function inspect(){const found=find(S.selected);if(!found){$('inspector').innerHTML='<h2>選擇一個節點</h2><p>直接在路徑中新增檢查或分流；點選節點編輯。</p>';return;}const n=found.node;
 let h=`<div class="path-label">目前位置：${found.path.map((v,i)=>n.type==='bypass'&&i===found.path.length-1?'免檢放行':'<span data-i18n-skip>'+esc(v)+'</span>').join(' ／ ')}</div>`;
 if(!n.type){h+=`<h2>分支條件</h2><label>分支名稱<input value="${esc(n.name)}" maxlength="120" onchange="mutate('${n.id}','name',this.value)"></label><label>符合方式<select onchange="mutate('${n.id}','logic',this.value)"><option value="ALL" ${n.logic==='ALL'?'selected':''}>所選特徵全部符合</option><option value="ANY" ${n.logic==='ANY'?'selected':''}>任一所選特徵符合</option></select></label><div class="choices">${S.labels.filter(t=>Number(t.product_id)===S.pid).map(t=>`<label><input type="checkbox" ${n.region_ids.includes(t.id)?'checked':''} onchange="conditionSample('${n.id}',${t.id},this.checked)"> <span data-i18n-skip>${esc(t.label)}</span></label>`).join('')||'請先在取像與樣板建立外觀特徵。'}</div><p class="help">請使用能區分合法規格的特徵；不要把待檢零件缺失當成另一種合法外觀。</p><button class="danger" onclick="deleteCase('${n.id}')">刪除此分支與內部步驟</button>`;
 }else if(n.type==='check'){h+=`<h2>檢查設定</h2><label>檢查名稱<input value="${esc(n.step.name)}" maxlength="120" onchange="mutate('${n.id}','step.name',this.value)"></label><label>OK 樣板符合方式<select onchange="mutate('${n.id}','step.logic_mode',this.value)"><option value="ANY" ${n.step.logic_mode==='ANY'?'selected':''}>任一 OK 樣板符合</option><option value="ALL" ${n.step.logic_mode==='ALL'?'selected':''}>全部 OK 樣板符合</option></select></label>${usedSamplePanel()}<p class="help">本步驟的判定規則獨立。樣板來自共用樣板庫；修改來源樣板會影響同設定內引用它的檢查。要獨立調整影像或門檻，先建立另一個樣板。</p><a href="${BASE}/template-studio?product_id=${S.pid}">前往取像與樣板</a>`;
 h+=`<details class="advanced"><summary>步驟啟用與必要性</summary>${checkField('啟用此檢查',n,'step.enabled')}${checkField('必要檢查',n,'step.required')}${checkField('完成後鎖定',n,'step.latch_when_done')}</details>`;
 if(S.config.enabled)h+=`<details class="advanced" open><summary>步驟確認條件</summary>${numberField('連續符合影格',n,'step.min_consecutive_hits',1,120)}${numberField('持續符合時間（ms）',n,'step.hold_ms',0,600000)}</details>`;
 if(S.config.enabled&&n.step.enabled!==false)h+=n.step.required!==false?stepPolicy(n):ngPolicyPanel(n);
 if(S.packaging.enabled)h+=checkField('最終確認時，這個檢查仍須符合',n,'final_visible');
 h+='<p class="help">新增分流後，路徑內檢查均為必要步驟，完成狀態鎖定到本輪重置。</p>';
 }else if(n.type==='switch'){h+=`<h2>條件分流</h2><label>名稱<input value="${esc(n.name)}" maxlength="120" onchange="mutate('${n.id}','name',this.value)"></label><p class="help">每條分支擁有自己的檢查。空分支會直接接續外層共同步驟，不代表整個流程 PASS。</p><button onclick="addCase('${n.id}')">＋ 新增條件分支</button>`;
 if(S.config.enabled)h+=numberField('選路需連續符合影格',n,'min_consecutive_hits',1,120)+numberField('選路需持續符合（ms）',n,'hold_ms',0,600000)+numberField('等待辨識逾時秒數（0＝不限制）',n,'timeout_sec',0,86400,.1);
 h+=fallbackSettings(n);
 h+=`<p class="help">${S.config.enabled?'多重符合時等待確認。順序模式超過設定時間會警報。每個分流最多 8 條外觀分支，最多 3 層。':'單張只判定一次，多重符合不走其他分支。'}</p>`;
 if(n.no_match_action==='fail')h+=`<p class="help">${S.config.enabled?'達到選路確認條件後判定 FAIL，不等逾時。':'未符合任何分支時記錄 FAIL，略過後續檢查。'}</p>`;
 if(n.no_match_action==='skip')h+=skipNote(n);
 if(n.no_match_action==='else')h+='<p class="help">在其他分支按 ＋ 新增檢查或分流，不需外觀樣板。</p>';
 }else h+='<h2>免檢放行並結束</h2><p>只有正向符合的外觀分支可使用。此路徑不可已有檢查；放行後不執行外層共同步驟。</p>';
 if(n.type)h+=`<div class="actions"><button onclick="copyNode('${n.id}')">複製獨立副本</button><button class="danger" onclick="deleteNode('${n.id}')">刪除此節點${n.type==='switch'?'與內部步驟':''}</button></div>`;
 $('inspector').innerHTML=h;
 if(n.type==='check'){
  $('usedSampleSearch').oninput=$('usedSampleRole').onchange=()=>renderUsedSamples(0);
  $('openSamplePicker').onclick=openSamplePicker;
  renderUsedSamples(0);
 }
}
// Summarize paths without enumerating combinations. A terminal branch
// cannot supply a prior check to a later split or reach the outer merge.
function skipDescriptions(root){
 const empty=1, checked=2, ended=4, summaries=new Map(), hints=new Map();
 function join(a,b){
  let flags=(a&ended)|((a&empty)?b:0);
  if(a&checked)flags|=(b&ended)|((b&(empty|checked))?checked:0);
  return flags;
 }
 function summarize(nodes){
  let total=empty;
  for(const n of nodes){
   let flags=empty;
   if(n.type==='check')flags=n.step.enabled===false||n.step.required===false?empty:checked;
   if(n.type==='bypass')flags=ended;
   if(n.type==='switch'){
    flags=n.no_match_action==='skip'?empty:['fail','direct_bypass','bypass'].includes(n.no_match_action)?ended:0;
    for(const c of pathsOf(n))flags|=summarize(c.nodes);
   }
   summaries.set(n,flags);
   total=join(total,flags);
  }
  return total;
 }
 function describe(before,after){
  if(!(before&(empty|checked)))return '前方路徑已結束，無法到達此分流。';
  if((before&empty)&&(after&empty)){
   return ((before|after)&(checked|ended))?'部分路徑略過後沒有必要檢查，無法儲存。請補上檢查或改選其他處理方式。':'此路徑沒有必要檢查，無法儲存。請新增檢查或改選免檢 PASS、FAIL。';
  }
  if(after===empty)return '後面沒有其他檢查，依已完成的檢查結果結案。';
  if(after!==checked)return '繼續後續分流，依選定路徑執行檢查或結案。';
  return (before&checked)&&!(before&empty)?'保留前面的檢查結果，繼續後續檢查。':'繼續執行後續檢查。';
 }
 function visit(nodes,before,after){
  const tails=[];
  for(let i=nodes.length-1;i>=0;i--){
   tails[i]=after;
   after=join(summaries.get(nodes[i]),after);
  }
  nodes.forEach((n,i)=>{
   if(n.type==='switch'){
    if(n.no_match_action==='skip')hints.set(n,describe(before,tails[i]));
    for(const c of pathsOf(n))visit(c.nodes,before&(empty|checked),tails[i]);
   }
   before=join(before,summaries.get(n));
  });
 }
 summarize(root);
 visit(root,empty,empty);
 return hints;
}
let skipHints=new Map();
function skipNote(n){
 return '<div class="skip-note">'+esc(skipHints.get(n)||'')+'</div>';
}
function fallbackCard(n){
 const c=n.fallback_case,a=n.no_match_action||'wait';
 const options=`<button onclick="event.preventDefault();selectNode('${n.id}')">都不符合時</button>`;
 if(c)return `<details data-case="${c.id}" class="case other-route${S.highlight.has(c.id)?' test-selected':''}" ${S.closed.has(c.id)?'':'open'} ontoggle="rememberCase('${c.id}',this.open)"><summary><span>其他分支（Else）</span>${options}</summary><div class="node-sub">所有外觀皆不符合時執行</div><div class="sequence">${drawList(c.nodes,c.id)}</div></details>`;
 return `<div class="case fallback-card ${a}">${options}<strong>${fallbackSummary(n)}</strong>${a==='skip'?skipNote(n):''}</div>`;
}
function fallbackSummary(node){
 if(node.no_match_action==='fail')return '判定 FAIL 並結束';
 if(node.no_match_action==='skip')return '略過此分流';
 if(node.no_match_action==='direct_bypass')return '都不符合 → 直接免檢 PASS 並結束（未確認產品就位，空畫面也可能放行）';
 if(node.no_match_action!=='bypass')return S.config.enabled?'等待辨識':'當張未通過';
 return '其他產品（都不符合） → '+(node.fallback_presence_id?'確認產品就位後免檢 PASS，結束本次':'請先設定產品就位樣板');
}
function fallbackSettings(node){
 const bypass=node.no_match_action==='bypass';
 const options=S.labels.filter(t=>Number(t.product_id)===S.pid).map(t=>
  `<option data-i18n-skip value="${Number(t.id)}" ${node.fallback_presence_id===Number(t.id)?'selected':''}>${esc(t.label)}</option>`).join('');
 return `<label>都不符合時<select onchange="setFallback('${node.id}',this.value)">
  <option value="wait">${S.config.enabled?'等待辨識':'當張未通過'}</option>
  ${selectOptions(node.no_match_action,[['fail','判定 FAIL 並結束'],['skip','略過此分流'],['else','執行其他分支（Else）']])}
  <option value="bypass" ${bypass?'selected':''}>確認產品就位後免檢 PASS</option>
  <option value="direct_bypass" ${node.no_match_action==='direct_bypass'?'selected':''}>直接免檢 PASS</option>
 </select></label>${node.no_match_action==='direct_bypass'?'<p class="unknown"><strong>不確認產品就位。</strong>所有分支比對正常且都不符合就放行，空畫面或漏辨也可能 PASS。建議搭配可靠的外部就位訊號。僅能用於尚未執行檢查的路徑。</p>':''}${bypass?`<label>共用產品就位樣板<select onchange="mutate('${node.id}','fallback_presence_id',Number(this.value))">
  <option value="0">選擇產品就位樣板</option>${options}
 </select></label><p class="help">只有確認產品就位且所有分支正常比對後均不符合，才會免檢。請用各產品共通的在位特徵。這條路徑只能放在尚未做過檢查的位置。</p>`:''}`;
}
function setFallback(id,action){
 const node=find(id).node;
 if(node.fallback_case&&action!=='else'){
  if(node.fallback_case.nodes.length&&!confirm(VisionEdgeI18n.t('切換後將移除其他分支內的步驟，確定繼續？'))){inspect();return;}
  delete node.fallback_case;
 }
 if(action==='else'&&!node.fallback_case)node.fallback_case={id:uid(),name:'Else',nodes:[]};
 if(action!=='bypass')delete node.fallback_presence_id;
 mutate(id,'no_match_action',action);
 inspect();
}
function conditionSample(id,rid,on){const n=find(id).node;n.region_ids=on?[...new Set([...n.region_ids,rid])]:n.region_ids.filter(x=>x!==rid);dirty();draw();}
const SAMPLE_PAGE_SIZE=30;
let usedSamplePage=0,pickerPage=0;

function usedSamplePanel(){
 return `<section class="sample-editor" aria-label="辨識樣板">
  <div class="sample-heading"><h3>辨識樣板</h3><button type="button" id="openSamplePicker">＋ 加入樣板</button></div>
  <p id="sampleCounts" class="help"></p>
  <div class="sample-filters">
   <label>搜尋已用樣板<input id="usedSampleSearch" type="search" placeholder="輸入樣板名稱"></label>
   <label>樣板用途<select id="usedSampleRole"><option value="">全部</option><option value="OK">OK</option><option value="NG">NG</option></select></label>
  </div>
  <div class="sample-list" id="usedSampleList"></div>
  <div id="usedSamplePages"></div>
 </section>`;
}

function selectedCheck(){
 const node=find(S.selected)?.node;
 return node?.type==='check'?node:null;
}

function sourceProduct(template){
 const name=template.product_name||template.source_product_name;
 const serial=template.product_serial||template.source_product_serial;
 const id=template.product_id||template.source_product_id;
 return [serial,name].filter(Boolean).join(' / ')||(id?'產品 #'+id:'來源未記錄');
}

function sampleMatches(name,query){
 return String(name||'').normalize('NFKC').toLowerCase().includes(query.trim().normalize('NFKC').toLowerCase());
}

function sampleInfo(name,source,template){
 const parts=[];
 if(template.threshold!=null)parts.push('門檻 '+Number(template.threshold).toFixed(2));
 if(template.w&&template.h)parts.push('ROI '+template.w+'×'+template.h);
 return `<div class="sample-info"><strong data-i18n-skip>${esc(name)}</strong><small><span data-i18n-skip>${esc(source)}</span> ${esc(parts.join(' · '))}</small></div>`;
}

function samplePage(container,items,page,render){
 const pages=Math.max(1,Math.ceil(items.length/SAMPLE_PAGE_SIZE));
 const current=Math.max(0,Math.min(page,pages-1));
 container.innerHTML=pages>1?`<div class="sample-pages"><button type="button" data-page="-1" ${current===0?'disabled':''}>上一頁</button><span>${current+1} / ${pages} 頁 · ${items.length} 筆</span><button type="button" data-page="1" ${current===pages-1?'disabled':''}>下一頁</button></div>`:'';
 container.querySelectorAll('[data-page]').forEach(button=>{
  button.onclick=()=>render(current+Number(button.dataset.page));
 });
 return {current,items:items.slice(current*SAMPLE_PAGE_SIZE,(current+1)*SAMPLE_PAGE_SIZE)};
}

function renderUsedSamples(page=usedSamplePage){
 const node=selectedCheck();
 if(!node||!$('usedSampleList'))return;
 const samples=node.step.samples;
 const labels=new Map(S.labels.map(label=>[Number(label.id),label]));
 const ok=samples.filter(sample=>sample.sample_role==='OK').length;
 $('sampleCounts').textContent=`已使用 ${samples.length} 項 · OK ${ok} · NG ${samples.length-ok}`;
 const role=$('usedSampleRole').value,query=$('usedSampleSearch').value;
 const visible=samples.map((sample,index)=>({sample,index})).filter(({sample})=>
  (!role||sample.sample_role===role)&&sampleMatches(sample.sample_name,query));
 const result=samplePage($('usedSamplePages'),visible,page,renderUsedSamples);
 usedSamplePage=result.current;
 $('usedSampleList').innerHTML=result.items.map(({sample,index})=>{
  const label=labels.get(Number(sample.source_region_id));
  const name=sample.sample_name||label?.label||'未命名樣板';
  return `<div class="sample-entry">${sampleInfo(name,sourceProduct(label||sample),{...label,...sample})}
   <div class="sample-actions"><select data-role-index="${index}" aria-label="${esc(name)} 的用途">
    <option value="OK" ${sample.sample_role==='OK'?'selected':''}>OK</option>
    <option value="NG" ${sample.sample_role==='NG'?'selected':''}>NG</option>
   </select><button type="button" data-remove-index="${index}" aria-label="移除 ${esc(name)}">移除</button></div></div>`;
 }).join('')||`<p class="help">${samples.length?'沒有符合篩選的已用樣板。':'此步驟尚未加入樣板。'}</p>`;
 $('usedSampleList').querySelectorAll('[data-role-index]').forEach(control=>{
  control.onchange=()=>{
   samples[Number(control.dataset.roleIndex)].sample_role=control.value;
   dirty();draw();
   if(!role){$('sampleCounts').textContent=`已使用 ${samples.length} 項 · OK ${samples.filter(s=>s.sample_role==='OK').length} · NG ${samples.filter(s=>s.sample_role==='NG').length}`;}
   else{renderUsedSamples();$('usedSampleRole').focus();}
  };
 });
 $('usedSampleList').querySelectorAll('[data-remove-index]').forEach(button=>{
  button.onclick=()=>{
   samples.splice(Number(button.dataset.removeIndex),1);
   dirty();draw();renderUsedSamples();
   $('openSamplePicker').focus();
  };
 });
}

function openSamplePicker(){
 const node=selectedCheck();
 if(!node)return;
 const products=new Map(S.labels.map(label=>[Number(label.product_id),sourceProduct(label)]));
 if(!products.has(S.pid))products.set(S.pid,'目前產品');
 $('samplePickerProduct').innerHTML='<option value="">所有產品</option>'+[...products].map(([id,name])=>
  `<option value="${id}">${esc(name)}${id===S.pid&&name!=='目前產品'?'（目前產品）':''}</option>`).join('');
 $('samplePickerProduct').value=String(S.pid);
 $('samplePickerSearch').value='';
 $('samplePickerFeedback').textContent='';
 renderSamplePicker(0);
 $('samplePicker').showModal();
 $('samplePickerSearch').focus();
}

function renderSamplePicker(page=pickerPage){
 const node=selectedCheck();
 if(!node)return;
 const source=$('samplePickerProduct').value,query=$('samplePickerSearch').value;
 const matches=S.labels.filter(label=>(!source||Number(source)===Number(label.product_id))&&sampleMatches(label.label,query));
 const linked=new Set(node.step.samples.map(sample=>Number(sample.source_region_id)));
 const result=samplePage($('samplePickerPages'),matches,page,renderSamplePicker);
 pickerPage=result.current;
 $('samplePickerCount').textContent=`符合 ${matches.length} 項樣板`;
 $('samplePickerList').innerHTML=result.items.map(template=>`<div class="sample-entry">
  ${sampleInfo(template.label,sourceProduct(template),template)}
  <div class="sample-actions">${linked.has(Number(template.id))?'已使用':`
   <button type="button" data-add-sample="${Number(template.id)}" data-role="OK" aria-label="加入 ${esc(template.label)} 為 OK">＋ OK</button>
   <button type="button" data-add-sample="${Number(template.id)}" data-role="NG" aria-label="加入 ${esc(template.label)} 為 NG">＋ NG</button>`}</div></div>`).join('')||'<p class="help">沒有符合條件的樣板。</p>';
 $('samplePickerList').querySelectorAll('[data-add-sample]').forEach(button=>{
  button.onclick=()=>{
   const id=Number(button.dataset.addSample);
   if(linked.has(id))return;
   const template=matches.find(item=>Number(item.id)===id);
   const role=button.dataset.role;
   node.step.samples.push({source_region_id:id,sample_name:template.label,sample_role:role});
   dirty();draw();renderUsedSamples();renderSamplePicker();
   $('samplePickerFeedback').textContent=`已加入 ${template.label}（${role}）`;
   $('samplePickerSearch').focus();
  };
 });
}

$('samplePickerSearch').oninput=$('samplePickerProduct').onchange=()=>renderSamplePicker(0);
$('closeSamplePicker').onclick=()=>$('samplePicker').close();
$('samplePicker').addEventListener('close',()=>$('openSamplePicker')?.focus());
let insertTarget=null;
function openInsert(key,index){insertTarget={key,index};$('insertLocation').textContent=key==='root'?'位置：主流程':`位置：${find(key).path.join(' ／ ')}`;$('paste').disabled=!S.clipboard;document.querySelector('[data-add=bypass]').disabled=key==='root'||find(key)?.parent?.fallback_case?.id===key;$('insertDialog').showModal();}
function insert(kind){const list=listFor(insertTarget.key);let n;
 if(kind==='paste'){if(!S.clipboard)return;n=cloneNode(S.clipboard);}else if(kind==='check')n=newCheck();else if(kind==='switch')n={id:uid(),type:'switch',name:VisionEdgeI18n.t('條件分流'),min_consecutive_hits:2,hold_ms:0,timeout_sec:0,cases:[newCase('條件 A'),newCase('條件 B')]};else n={id:uid(),type:'bypass'};
 list.splice(insertTarget.index,0,n);$('insertDialog').close();dirty();selectNode(n.id);
}
function addCase(id){const n=find(id).node;if(n.cases.length>=8)return status('每個分流最多 8 條分支',true);const c=newCase(`條件 ${n.cases.length+1}`);n.cases.push(c);dirty();selectNode(c.id);}
function copyNode(id){S.clipboard=cloneNode(find(id).node);status('已複製；到目的路徑按 ＋ → 貼上獨立副本。樣板來源仍共用。');}
function deleteNode(id){const f=find(id);if(!confirm(`刪除「${f.path.join(' ／ ')}」${f.node.type==='switch'?'與所有內部步驟':''}？`))return;f.list.splice(f.index,1);S.selected=null;dirty();draw();inspect();}
function deleteCase(id){const f=find(id);if(!confirm(`刪除分支「${f.node.name}」與所有內部步驟？`))return;f.parent.cases=f.parent.cases.filter(c=>c.id!==id);S.selected=f.parent.id;dirty();draw();inspect();}
function moveNode(id,delta){const f=find(id),to=f.index+delta;if(!f.list||to<0||to>=f.list.length)return;[f.list[f.index],f.list[to]]=[f.list[to],f.list[f.index]];dirty();draw();inspect();}
function selectOptions(value,options){return options.map(([v,t])=>`<option value="${v}" ${value===v?'selected':''}>${t}</option>`).join('');}
function globalSet(group,key,value){S[group][key]=value;dirty();if(key==='enabled'&&group==='packaging')globalSettings();draw();}
function changeFeature(key,value){
 const f=S.packaging.feature;
 f[key]=value;
 if(key==='start'&&['manual','di'].includes(value)&&f.end==='release')f.end='done';
 dirty();
 if(['start','end','output'].includes(key))triggerOptions(S.packaging);
}
function featureControls(f){
 const sequence=S.config.enabled;
 const visual=['appear','disappear'].includes(f.start);
 const starts=[['appear','指定特徵出現'],['disappear','指定特徵消失'],['manual','手動按下開始'],['di','ZLAN DI 有效']];
 const ends=[['done',sequence?'必要檢查完成':'同一張影像判定']];
 if(sequence){
  if(visual)ends.push(['release','啟動特徵解除']);
  ends.push(['appear','另一特徵出現'],['disappear','另一特徵消失'],['manual','手動按下結束']);
 }
 const pick=(key,label,choices)=>`<label>${label}<select id="feature_${key}" onchange="changeFeature('${key}',this.value)">${selectOptions(f[key],choices)}</select></label>`;
 const sample=(key,label)=>`<label>${label}<select id="feature_${key}" onchange="changeFeature('${key}',Number(this.value))"><option value="0">選擇條件樣板</option>${S.labels.filter(t=>Number(t.product_id)===S.pid).map(t=>`<option data-i18n-skip value="${Number(t.id)}" ${Number(t.id)===f[key]?'selected':''}>${esc(t.label)}</option>`).join('')}</select></label>`;
 const duration=(key,label,max)=>`<label>${label}<input type="number" id="feature_${key}" min="0" max="${max}" value="${Number(f[key])}" onchange="changeFeature('${key}',this.value===''?null:Number(this.value))"></label>`;
 return `<section class="trigger-block"><b>1 · <span>開始條件</span></b>
 ${pick('start','啟動訊號',starts)}
 ${visual?sample('start_id','啟動樣板')+duration('start_ms','啟動穩定時間（ms）',60000):''}
 <p class="help">${f.start==='disappear'?'先看見樣板，再等它消失。':f.start==='appear'?'畫面已有特徵也會開始。請選全程可見的特徵。':f.start==='di'?'先解除 DI，再送出有效訊號。':'在即時檢測按下開始檢測。'}</p></section>
 <section class="trigger-block"><b>2 · <span>結束條件</span></b>
 ${sequence?pick('end','正常結案時點',ends):'<p>同一張影像判定</p>'}
 ${['appear','disappear'].includes(f.end)?sample('end_id','結束樣板')+duration('end_ms','結束穩定時間（ms）',60000)+'<p class="help">本輪先看到相反狀態，才接受結束訊號。</p>':''}
 ${sequence?duration('timeout','整輪逾時秒數（0＝不限制）',86400)+'<p class="help">NG、警報、逾時或未完成就結束都判 FAIL。</p>':''}
 ${sequence&&visual&&f.end!=='release'?'<p class="help">結案前啟動特徵持續解除會判 FAIL。</p>':''}</section>
 <section class="trigger-block"><b>3 · <span>下一輪與回傳</span></b>
 ${visual?duration('release_ms','解除穩定時間（ms）',60000):''}
 <p class="help">${visual?(f.start==='appear'?'特徵持續消失後，重新等待出現。':'特徵持續出現後，重新等待消失。'):f.start==='di'?'等待下一次 DI 有效邊緣。':'再次按下開始檢測。'}</p>
 <label><input type="checkbox" id="feature_output" ${f.output?'checked':''} onchange="changeFeature('output',this.checked)"> 結案時回傳一次 ZLAN DO</label>
 ${f.output||f.start==='di'?`<a href="${BASE}/edge#ioStatusCard" target="_blank" rel="noopener">外部設備</a>`:''}</section>`;
}

function triggerMode(p){
 if(p.feature)return 'feature';
 const io=p.workflow_io||{};
 if(p.enabled)return io.enabled?'combined':'visual';
 return io.enabled&&['polling','free','sequence'].includes(io.trigger)?io.trigger:'off';
}
function changeTrigger(mode){
 const p=S.packaging, single=['polling','free'].includes(mode);
 p.feature=mode==='feature'?{start:'appear',end:'done',start_ms:0,release_ms:400,end_ms:200,timeout:0,output:false}:null;
 p.enabled=['visual','combined'].includes(mode);
 p.workflow_io={...p.workflow_io,trigger:single||mode==='sequence'?mode:'visual',enabled:single||mode==='sequence'||mode==='combined'};
 if(mode!=='off'&&mode!=='feature')S.config.enabled=!single;
 dirty();globalSettings();
}
function triggerOptions(p){
 const mode=triggerMode(p),io=p.workflow_io||{};
 const choices=[['off','一般檢測（不使用自動循環）'],['feature','指定特徵／自訂循環'],['sequence','ZLAN 順序檢測（DI 啟動整輪）'],['polling','ZLAN 單張觸發'],['free','ZLAN 連續輸出'],['visual','視覺自動循環'],['combined','ZLAN 訊號＋影像就位觸發']];
 let h=`<label>觸發方式<select id="triggerMode" onchange="changeTrigger(this.value)">${selectOptions(mode,choices)}</select></label>`;
 if(mode==='feature')h+=featureControls(p.feature);
 if(mode==='off')h+=`<p class="help">${S.config.enabled?'持續等待步驟，完成後依流程重置。':'每張影像獨立判定，不回傳 DO。'}</p>`;
 if(p.enabled)h+='<p class="help">先清空，再確認就位。最終確認後等移出結案，提前移出記為未完成。</p>';
 if(mode==='polling'||mode==='free'){
  const poll=mode==='polling',field=poll?'delay_sec':'repeat_sec';
  h+=`<p class="help">${poll?'DI 有效時取一張，延遲後判定並回傳一次 DO。DI 解除後才能再次觸發。啟動時已有效也會觸發，忙碌時不排隊。':'連續單張判定，首次或結果改變時回傳 DO。相同結果重送秒數設為 0 時不重送。'}</p>
   <label>${poll?'判定延遲秒數':'相同結果重送秒數'}<input id="triggerSeconds" type="number" min="0" max="60" step="0.05" value="${Number(io[field]??(poll?2:0))}" onchange="S.packaging.workflow_io['${field}']=this.value===''?null:Number(this.value);dirty()"></label>
   <p class="help">使用單張檢查，所有檢查在同一張影像判定。不需要就位或清空樣板。</p>`;
 }
 if(mode==='sequence')h+=`<p class="help">DI 有效時啟動整輪，必要檢查全數完成回傳 PASS。命中 NG、警報或逾時回傳 FAIL。等待下一步不判失敗。每輪僅回傳一次，DI 解除後才能再次觸發。</p>
  <label>整輪逾時秒數（0＝不限制）<input id="cycleTimeout" type="number" min="0" max="86400" step="0.1" value="${Number(io.cycle_timeout_sec??0)}" onchange="S.packaging.workflow_io.cycle_timeout_sec=this.value===''?null:Number(this.value);dirty()"></label>
  <p class="help">無需就位或清空樣板。啟動時 DI 已有效也會觸發，忙碌時不排隊。</p>`;
 if(['sequence','polling','free','combined'].includes(mode))h+=`<a href="${BASE}/edge#ioStatusCard" target="_blank" rel="noopener">外部設備</a>`;
 $('triggerOptions').innerHTML=h;
}
function orderMode(){
 if(S.packaging.enabled&&!S.packaging.use_step_order)return 'strict';
 return S.config.strict_order===false?'free':S.config.alarm_on_skip===false?'ordered':'strict';
}
function setOrder(mode){
 S.config.strict_order=mode!=='free';
 S.config.alarm_on_skip=mode==='strict';
 S.packaging.use_step_order=true;
 dirty();globalSettings();
}
function defaults(){return S.packaging.step_defaults||{miss_limit:0,timeout_sec:0}}
function inherited(n,k){
 return n['inherit_'+k]??!(k==='miss'?n.miss_limit:n.step.timeout_sec);
}
function setDefault(k,value){
 S.packaging.step_defaults={...defaults(),[k]:value};
 dirty();globalSettings();
}
function setMiss(id,value){
 const n=find(id).node;
 n.inherit_miss=value==='inherit';
 n.miss_limit=value==='fail'?Math.max(1,n.miss_limit||defaults().miss_limit||1):0;
 dirty();draw();inspect();
}
function setTimeoutPolicy(id,inherit){
 const n=find(id).node;
 n.inherit_timeout=inherit;
 n.step.timeout_sec=defaults().timeout_sec;
 dirty();draw();inspect();
}
const ngChoices=[['auto','等待修正，自動恢復'],['manual','修正後人工確認'],['fail','立即判定 FAIL']];
function ngPolicyName(value){
 return ngChoices.find(([k])=>k===value)?.[1]||'沿用原有判定';
}
function ngPolicyPanel(n){
 const value=n?n.ng_override||'inherit':S.packaging.ng_policy||'legacy';
 const opts=n?[['inherit','沿用流程設定'],...ngChoices]:value==='legacy'?[['legacy','沿用原有判定'],...ngChoices]:ngChoices;
 const policy=value==='inherit'?S.packaging.ng_policy||'legacy':value;
 const hint={auto:'影像持續更新。NG 消失後仍須符合本步確認條件。',manual:'NG 消失後，由操作員確認，再重新檢查本步。',fail:'命中即結束本輪，修正後需重新開始。',legacy:S.packaging.enabled?'原有循環會鎖定警報，須人工確認。':'維持此流程原有的警報與結案方式。'};
 return `<label>NG 樣板命中時<select id="${n?'stepNgPolicy':'defaultNgPolicy'}" onchange="${n?"mutate('"+n.id+"','ng_override',this.value);inspect()":"globalSet('packaging','ng_policy',this.value);globalSettings()"}">${selectOptions(value,opts)}</select></label>
 ${value==='inherit'?'<small>'+ngPolicyName(policy)+'</small>':''}
 <p class="help">${hint[policy]}</p>
 ${['auto','manual'].includes(policy)?'<p class="help">逾時與提前結束條件仍有效。</p>':''}`;
}
function orderPanel(){
 const d=defaults(),mode=orderMode();
 const hint={ordered:'只完成目前步驟，後續提前符合不計入。',strict:'後續必要步驟先達成確認條件會觸發跳步警報。',free:'必要步驟可按任意順序完成。'};
 return `<label>步驟執行規則<select id="orderMode" onchange="setOrder(this.value)">${selectOptions(mode,[['ordered','依序檢測'],['strict','嚴格依序與跳步警報'],['free','自由順序']])}</select></label>
 <p class="help">${hint[mode]}</p>
 <p class="help">${mode==='free'?'各未鎖定步驟均判定 NG。':'只有目前步驟會判定 NG。'}</p>
 <details class="advanced" open><summary>步驟預設值</summary>
 ${ngPolicyPanel()}
 <label>OK 樣板未符合<select id="defaultMiss" onchange="setDefault('miss_limit',Number(this.value))">${selectOptions(d.miss_limit?'1':'0',[['0','等待符合'],['1','連續未符合判 FAIL']])}</select></label>
 ${d.miss_limit?`<label>連續未符合影格數（1＝立即）<input id="defaultHits" type="number" min="1" max="120" value="${Number(d.miss_limit)}" onchange="setDefault('miss_limit',Math.min(120,Math.max(1,Math.round(Number(this.value)))))"></label><p class="unknown">本步開始即計數，空畫面也可能 FAIL。請確認產品已就位。一般模式需重新檢測。</p>`:''}
 <label>逾時秒數（0＝不限制）<input id="defaultTimeout" type="number" min="0" max="86400" step="0.1" value="${Number(d.timeout_sec)}" onchange="setDefault('timeout_sec',Math.min(86400,Math.max(0,Number(this.value))))"></label>
 <p class="help">套用至所有分支。自訂欄位維持原值，NG 和整輪逾時仍有效。</p></details>`;
}
function stepPolicy(n){
 const m=inherited(n,'miss'),t=inherited(n,'timeout'),d=defaults();
 const limit=m?d.miss_limit:n.miss_limit;
 return `<label>OK 樣板未符合<select id="missPolicy" onchange="setMiss('${n.id}',this.value)">${selectOptions(m?'inherit':limit?'fail':'wait',[['inherit','沿用流程設定'],['wait','等待符合'],['fail','連續未符合判 FAIL']])}</select></label>
 ${m?`<p class="help">${limit?'<span>連續未符合判 FAIL</span> × '+Number(limit):'等待符合'}</p>`:limit?numberField('連續未符合影格數（1＝立即）',n,'miss_limit',1,120):''}
 ${limit?'<p class="unknown">本步開始即計數，空畫面也可能 FAIL。請確認產品已就位。一般模式需重新檢測。</p>':'<p class="help">未符合時繼續等待，仍受跳步與逾時設定限制。</p>'}
 <label>步驟逾時<select id="timeoutPolicy" onchange="setTimeoutPolicy('${n.id}',this.value==='inherit')">${selectOptions(t?'inherit':'custom',[['inherit','沿用流程設定'],['custom','自訂']])}</select></label>
 ${t?'<p class="help"><span>逾時秒數（0＝不限制）</span> · '+Number(d.timeout_sec)+'</p>':numberField('逾時秒數（0＝不限制）',n,'step.timeout_sec',0,86400,.1)}
 ${ngPolicyPanel(n)}`;
}
function globalSettings(){S.selected=null;draw();const c=S.config,p=S.packaging;const labels=S.labels.filter(t=>Number(t.product_id)===S.pid);const regionSelect=(name,key)=>`<label>${name}<select onchange="globalSet('packaging','${key}',Number(this.value))"><option value="0">選擇條件樣板</option>${labels.map(t=>`<option data-i18n-skip value="${t.id}" ${p[key]===t.id?'selected':''}>${esc(t.label)}</option>`).join('')}</select></label>`;
 $('inspector').innerHTML=`<h2>流程與觸發設定</h2><div id="triggerOptions"></div><label>流程名稱<input value="${esc(c.station_name||'')}" onchange="globalSet('config','station_name',this.value)"></label>${!c.enabled?`<label>單張檢查組合<select onchange="S.final_logic_mode=this.value;dirty()">${selectOptions(S.final_logic_mode,[['ALL','全部檢查符合（ALL）'],['ANY','任一檢查符合（ANY）']])}</select></label><p class="help">順序模式仍需完成全部必要步驟；此選項用於單張判定。</p>`:`${orderPanel()}<label><input type="checkbox" ${c.alarm_latch!==false?'checked':''} onchange="globalSet('config','alarm_latch',this.checked)"> 警報鎖定至確認</label>`}${p.enabled?`<label>循環方式<select onchange="globalSet('packaging','mode',this.value)">${selectOptions(p.mode||'box',[['box','承載區移入與移出'],['fixture','固定位置，物品移入與移出']])}</select></label>${regionSelect('檢測區清空','vacant_region_id')}${regionSelect('起始承載區已就位','ready_region_id')}${regionSelect('定位特徵','presence_region_id')}<label>穩定秒數<input type="number" min="0.3" max="10" step="0.1" value="${p.stable_sec||.8}" onchange="globalSet('packaging','stable_sec',Number(this.value))"></label><label>最終確認秒數<input type="number" min="0.3" max="10" step="0.1" value="${p.final_sec||1}" onchange="globalSet('packaging','final_sec',Number(this.value))"></label><label>位置容許偏移（px）<input type="number" min="1" max="100" value="${p.margin||8}" onchange="globalSet('packaging','margin',Number(this.value))"></label><p class="help">最終確認時會重新比對指定檢查的 OK 與 NG。</p>${p.workflow_io?.enabled?`<label>結果回傳時點<select onchange="S.packaging.workflow_io={...S.packaging.workflow_io,result_at:this.value};dirty()">${selectOptions(p.workflow_io?.result_at||'removed',[['removed','移除後結案'],['final_verified','最終確認時先送 PASS']])}</select></label><p class="help">實體設備設定沿用即時檢測頁的外部設備設定。</p>`:''}<label><input type="checkbox" ${p.workflow_recording?.enabled?'checked':''} onchange="setRecording(this.checked)"> 流程錄影</label><label>錄影停止條件<select onchange="setRecordField('mode',this.value)">${selectOptions(p.workflow_recording?.mode||'end',[['end','流程結束'],['seconds','固定秒數'],['next_start','下一次開始']])}</select></label><label>固定秒數<input type="number" min="1" max="3600" value="${p.workflow_recording?.seconds||15}" onchange="setRecordField('seconds',Number(this.value))"></label><label><input type="checkbox" ${p.workflow_recording?.pass!==false?'checked':''} onchange="setRecordField('pass',this.checked)"> 保留 PASS 錄影</label><label><input type="checkbox" ${p.workflow_recording?.fail!==false?'checked':''} onchange="setRecordField('fail',this.checked)"> 保留 FAIL 錄影</label>`:''}<p class="help">舊配方未在此顯示的其他進階設定會保留。新增分流使用人工重置或視覺循環結案，不自動延遲重置。</p>`;
 triggerOptions(p);
}

function setRecording(enabled){S.packaging.workflow_recording={mode:'end',seconds:15,pass:true,fail:true,...S.packaging.workflow_recording,enabled};dirty();}
function setRecordField(key,value){S.packaging.workflow_recording={mode:'end',seconds:15,pass:true,fail:true,...S.packaging.workflow_recording,[key]:value};dirty();}
async function products(keep){const data=await api('/api/products');$('product').innerHTML='<option value="">請選擇設定</option>'+data.map(p=>`<option data-i18n-skip value="${p.id}">${esc(p.serial)}${p.name?' / '+esc(p.name):''}</option>`).join('');if(keep)$('product').value=keep;}
async function load(pid,force=false){if(!force&&S.dirty&&!confirm('放棄尚未儲存的修改？')){$('product').value=S.pid;return;}if(!pid){S.pid=0;S.nodes=[];S.dirty=false;draw();return;}await busy(async()=>{const [d,labels]=await Promise.all([api(`/api/products/${pid}/structured-definition`),api('/api/templates')]);Object.assign(S,d,{pid:Number(pid),labels,dirty:false,selected:null});if(!S.nodes.length&&d.source!=='structured'){S.config.strict_order=true;S.config.alarm_on_skip=false;S.packaging.use_step_order=true;S.packaging.ng_policy='fail';}S.closed.clear();S.highlight.clear();$('migration').hidden=d.source==='structured';$('migration').textContent=d.source==='legacy_branches'?'這是舊分流的轉換預覽：各分支將擁有獨立步驟；來源樣板仍共用。儲存前，現場仍執行舊配方。':'這是既有線性／單次流程的編輯預覽；沒有新增分流時，仍使用原有判定引擎。';draw();inspect();status(`已讀取版本 ${S.revision}`);});}
async function busy(fn){if(S.busy)return;S.busy=true;document.querySelector('main').inert=true;$('save').disabled=$('reload').disabled=true;try{return await fn();}catch(e){status(e.message,true);}finally{S.busy=false;document.querySelector('main').inert=false;$('save').disabled=$('reload').disabled=false;}}
async function save(){if(!S.pid)return status('請先建立或選擇設定',true);await busy(async()=>{const config={...S.config};if(all().some(f=>f.node.type==='switch'))config.auto_reset_mode='MANUAL';const payload={nodes:S.nodes,config,packaging:S.packaging,final_logic_mode:S.final_logic_mode||'ALL',expected_revision:S.revision};await api(`/api/products/${S.pid}/structured-definition`,payload);S.dirty=false;const latest=await api(`/api/products/${S.pid}/structured-definition`);Object.assign(S,latest);draw();inspect();const result=await api('/api/edge/apply',{product_id:S.pid});if(!result.success)throw Error('設定已儲存，尚未套用：'+(result.error||''));$('migration').hidden=true;status(result.message||'已儲存並套用');});}
function testLabel(value){
 const name=String(value||'');
 if(['免檢放行','等待免檢條件確認','其他產品（直接免檢）','其他產品（預設免檢）'].includes(name))return '<span>'+esc(name)+'</span>';
 const prefix='條件分流：';
 return (name.startsWith(prefix)?prefix:'')+'<span data-i18n-skip>'+esc(name.startsWith(prefix)?name.slice(prefix.length):name)+'</span>';
}
function pickTest(sequence){if(!S.pid)return status('請選擇設定',true);if(S.dirty)return status('請先儲存，再試跑已儲存版本',true);if(sequence&&!S.config.enabled)return status('目前是單張模式，請使用圖片試跑',true);$(sequence?'sequenceFiles':'imageFile').click();}
const readFile=f=>new Promise((resolve,reject)=>{const r=new FileReader();r.onload=()=>resolve(r.result);r.onerror=reject;r.readAsDataURL(f);});
async function testImages(files,sequence){if(!files.length)return;await busy(async()=>{const sorted=sequence?[...files].sort((a,b)=>a.name.localeCompare(b.name,undefined,{numeric:true})):[files[0]];if(sorted.length>60||sorted.reduce((s,f)=>s+f.size,0)>45_000_000)throw Error('最多 60 張圖片，總檔案大小請小於 45 MB');const frames=await Promise.all(sorted.map(readFile));const d=await api(`/api/products/${S.pid}/${sequence?'structured-sequence-test':'routing-image-test'}`,sequence?{frames,interval_ms:200}:{image_b64:frames[0]});S.test=d;S.highlight.clear();$('testPanel').hidden=false;
 if(sequence){const last=d.trace.at(-1).summary;for(const t of last.routing?.trace||[])S.highlight.add(t.case_id);for(const s of last.steps||[])if(s.status==='DONE')S.highlight.add(s.node_id);$('testOutput').innerHTML='<p>依檔名排序，每張間隔 200 ms；不模擬外部觸發或 DO。</p><table><thead><tr><th>圖片</th><th>目前位置</th><th>結果</th></tr></thead><tbody>'+d.trace.map((t,i)=>`<tr><td data-i18n-skip>${esc(sorted[i].name)}</td><td>${t.summary.current_step_name?testLabel(t.summary.current_step_name):'流程末端'}</td><td>${t.summary.alarm.active?esc(t.summary.alarm.message):t.summary.complete?'完成':'進行中'}</td></tr>`).join('')+'</tbody></table>';
 }else{const route=d.routing;for(const t of route?.trace||[])S.highlight.add(t.case_id);$('testOutput').innerHTML=`單張結果：${d.pass_result?(route?.action==='bypass'?'免檢 PASS':'PASS'):route?.action==='fail'?'FAIL':'未通過／待確認'}\n`+(route?.trace||[]).map(t=>t.path.map(testLabel).join(' / ')).join('\n')+'\n'+(route?.observations||[]).map(o=>`${o.matched?'✓':'—'} ${testLabel(o.name)}: ${o.samples.map(s=>esc(s.score??s.error??'—')).join(' / ')}`).join('\n')+'\n單張試跑不代表順序流程已完成。';}draw();status(`試跑完成，使用版本 ${d.revision}`);});}
$('mode').onchange=()=>{const seq=$('mode').value==='sequence';
 if(S.packaging.feature){
  if(!seq&&S.packaging.feature.end!=='done'&&!confirm('單張檢查會改為同張判定後結束，是否繼續？')){draw();return}
  if(!seq)S.packaging.feature.end='done';
  S.config.enabled=seq;dirty();globalSettings();return;
 }
 if(triggerMode(S.packaging)!=='off'&&S.config.enabled!==seq){
  if(!confirm('變更執行方式將停用目前觸發設定，是否繼續？')){draw();return}
  changeTrigger('off');
 }
 S.config.enabled=seq;dirty();draw();inspect();};$('product').onchange=()=>load(Number($('product').value));$('reload').onclick=()=>load(S.pid);$('save').onclick=save;$('settings').onclick=globalSettings;
$('expand').onclick=()=>{S.closed.clear();draw();};$('collapse').onclick=()=>{all().filter(f=>!f.node.type).forEach(f=>S.closed.add(f.node.id));draw();};
$('imageTest').onclick=()=>pickTest(false);$('sequenceTest').onclick=()=>pickTest(true);$('imageFile').onchange=e=>testImages(e.target.files,false);$('sequenceFiles').onchange=e=>testImages(e.target.files,true);
document.querySelectorAll('[data-add]').forEach(b=>b.onclick=()=>insert(b.dataset.add));$('cancelInsert').onclick=()=>$('insertDialog').close();
$('create').onclick=()=>$('newDialog').showModal();$('cancelCreate').onclick=()=>$('newDialog').close();$('confirmCreate').onclick=async()=>{const name=$('newName').value.trim();if(!name)return;await busy(async()=>{const p=await api('/api/products',{serial:name});$('newDialog').close();await products(p.id);S.dirty=false;});await load(Number($('product').value),true);if(!S.nodes.length){S.config.strict_order=true;S.config.alarm_on_skip=false;S.packaging.use_step_order=true;S.packaging.ng_policy='fail';}};
document.querySelectorAll('[data-page]').forEach(a=>{a.href=BASE+a.dataset.page;a.onclick=e=>{if(S.dirty&&!confirm('離開會放棄尚未儲存的修改，確定？'))e.preventDefault();};});
addEventListener('beforeunload',e=>{if(S.dirty){e.preventDefault();e.returnValue='';}});
(async()=>{try{const pid=Number(new URLSearchParams(location.search).get('product_id')||0);await products(pid);if(pid)await load(pid,true);else draw();}catch(e){status(e.message,true);}})();
