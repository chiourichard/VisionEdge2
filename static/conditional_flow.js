/* Optional routing editor. Existing step editing remains the source of truth. */
(() => {
  const style=document.createElement('style');
  style.textContent=`#routingPanel{margin-bottom:16px}.route-layout{display:grid;grid-template-columns:minmax(260px,1fr) minmax(280px,1fr);gap:18px}.route-editor details{border:1px solid #d7e2e8;border-radius:9px;padding:12px;margin:10px 0}.route-editor summary{cursor:pointer;font-weight:650}.route-editor label{display:block;margin:8px 0}.route-editor select,.route-editor input[type=text]{width:100%;padding:8px;border:1px solid #c7d3dd;border-radius:6px}.route-checks{max-height:180px;overflow:auto;border:1px solid #e2e8ee;padding:8px}.route-checks label{font-size:13px}.route-graph{background:radial-gradient(#cddce3 .8px,transparent .8px) 0 0/16px 16px;padding:18px;border:1px solid #dce5ea;border-radius:9px;overflow:auto;max-height:640px}.route-node{display:block;margin:0 auto;padding:10px 15px;border:1px solid #b5cad0;border-radius:8px;background:white;text-align:center;max-width:290px;color:#183342}.route-node.selected{border:2px solid #008c83;background:#e4f6f2}.route-arrow{text-align:center;color:#6b8790;font-size:22px}.route-branches{display:grid;grid-template-columns:repeat(auto-fit,minmax(125px,1fr));gap:10px;align-items:start;min-width:0}.route-branches details{min-width:0;overflow-wrap:anywhere;flex:1;border-top:2px solid #7897a1;padding-top:12px}.route-branches summary{cursor:pointer;list-style:none}.route-outcome{padding:8px;background:#edf5f0;border-radius:6px;text-align:center;font-size:13px;margin-top:10px}.route-unknown{margin:16px auto 0;padding:10px;border:1px solid #e7bd67;background:#fff7e5;border-radius:8px;text-align:center}.route-test{white-space:pre-wrap;font-size:13px;line-height:1.7}.route-note{font-size:13px;color:#576e7b;margin:10px 0;line-height:1.6}@media(max-width:1050px){.route-layout{grid-template-columns:1fr}}`;
  document.head.append(style);
  let stepRefs=new Map(), graphOpen=true, editorOpen=new Set(), testResult=null, product=0;
  const cfg=()=>ST.routing||(ST.routing={enabled:false,branches:[]});
  const routeUid=()=>globalThis.crypto?.randomUUID?.()||('r_'+Date.now().toString(36)+'_'+Math.random().toString(36).slice(2));
  const stepKeys=new WeakMap();
  const stepKey=s=>{if(!stepKeys.has(s))stepKeys.set(s,routeUid());return stepKeys.get(s);};
  function bindRefs(){stepRefs=new Map(cfg().branches.map(b=>[b.key,b.step_numbers.map(n=>ST.steps[n-1]).filter(Boolean).map(stepKey)]));}
  window.routeLoaded=()=>{bindRefs();testResult=null;};
  window.routeRemap=()=>{for(const b of cfg().branches){const refs=stepRefs.get(b.key);if(refs)b.step_numbers=ST.steps.flatMap((s,i)=>refs.includes(stepKey(s))?[i+1]:[]);}};
  window.routeBody=()=>JSON.parse(JSON.stringify(cfg()));
  window.routeValidate=()=>{
    if(!cfg().enabled)return '';
    if(!cfg().branches.length)return '請新增至少一條條件分支';
    if(on('swEnabled')&&document.getElementById('autoReset').value!=='MANUAL')return '分流請使用人工重置或視覺自動循環';
    const used=new Set();
    for(const b of cfg().branches){
      if(!b.name.trim()||!b.region_ids.length)return '每條分支須命名並選擇外觀樣板';
      if(b.action==='inspect'&&!b.step_numbers.length)return `${b.name}：請選擇細節檢查`;
      for(const n of b.step_numbers){if(!ST.steps[n-1]?.enabled)return `${b.name}：引用的檢查已停用或刪除`;used.add(n);}
    }
    if(ST.steps.some((s,i)=>s.enabled&&!used.has(i+1)))return '有啟用的檢查尚未分配到分支';
    return '';
  };
  const checked=(arr,id)=>arr.includes(id)?'checked':'';
  function branchEditor(b,i){
    const labels=ST.templates.filter(t=>Number(t.product_id)===Number(ST.productId));
    return `<details data-route-editor="${esc(b.key)}" ${editorOpen.has(b.key)?'open':''}><summary>${esc(b.name)} · ${b.action==='bypass'?'免檢放行':`${b.step_numbers.length} 項檢查`}</summary>
    <label>分支名稱<input type="text" maxlength="120" value="${esc(b.name)}" onchange="routeSet(${i},'name',this.value)"></label>
    <label>外觀條件<select onchange="routeSet(${i},'logic',this.value)"><option value="ALL" ${b.logic==='ALL'?'selected':''}>所有所選特徵符合</option><option value="ANY" ${b.logic==='ANY'?'selected':''}>任一所選特徵符合</option></select></label>
    <div class="route-checks">${labels.length?labels.map(t=>`<label><input type="checkbox" ${checked(b.region_ids,t.id)} onchange="routeCheck(${i},'region_ids',${t.id},this.checked)"> ${esc(t.label||t.name||'Label '+t.id)}</label>`).join(''):'請先到「取像與樣板」建立本設定的外觀樣板。'}</div>
    <label>符合後執行<select onchange="routeSet(${i},'action',this.value)"><option value="inspect" ${b.action==='inspect'?'selected':''}>執行細節檢查</option><option value="bypass" ${b.action==='bypass'?'selected':''}>免檢放行（PASS）</option></select></label>
    ${b.action==='inspect'?`<div class="route-checks">${ST.steps.map((s,j)=>`<label><input type="checkbox" ${checked(b.step_numbers,j+1)} onchange="routeCheck(${i},'step_numbers',${j+1},this.checked)"> ${j+1}. ${esc(s.name)}${s.enabled?'':'（停用）'}</label>`).join('')||'請先新增檢查組。'}</div>`:'<p class="route-note">只有明確符合這條外觀條件才放行；未辨識不會走此路徑。</p>'}
    <button class="btn mini danger" onclick="routeDelete(${i})">刪除此分支</button></details>`;
  }
  function stepNode(n){const s=ST.steps[n-1];return `<button class="route-node" onclick="routeFocusStep(${n-1})">${n}. ${esc(s?.name||'已刪除的檢查')}</button>`;}
  function graph(){
    const arrow='<div class="route-arrow">↓</div>';
    const selected=testResult?.routing?.branch_key;
    let html='<div class="route-node">取得影像</div>'+arrow;
    if(cfg().enabled){
      html+='<div class="route-node">比對外觀條件</div>'+arrow+'<div class="route-branches">';
      html+=cfg().branches.map(b=>`<details open><summary class="route-node ${selected===b.key?'selected':''}">▾ ${esc(b.name)}</summary>${arrow}${b.action==='bypass'?'<div class="route-outcome">免檢 PASS</div>':b.step_numbers.map(stepNode).join(on('swEnabled')?arrow:'<div class="route-note" style="text-align:center">同一畫面判定</div>')+`<div class="route-outcome">${on('swEnabled')?'依步驟與完成條件判定':'依檢查組與 NG 條件判定'}</div>`}</details>`).join('');
      html+='</div><div class="route-unknown">未辨識／多重符合 → 待確認，不自動放行</div>';
    }else{
      const nodes=ST.steps.flatMap((s,i)=>s.enabled?[stepNode(i+1)]:[]);
      html+=(nodes.length?nodes.join(on('swEnabled')?arrow:'<div class="route-note" style="text-align:center">同一畫面判定</div>'):'<div class="route-node">尚未新增檢查</div>')+arrow+`<div class="route-node">${on('swEnabled')?'依順序與完成條件判定':'依 '+document.getElementById('finalLogic').value+'／NG 否決判定'}</div>`;
    }
    return html;
  }
  window.routeRefresh=()=>{
    const panel=document.getElementById('routingPanel');if(!panel)return;
    if(product!==ST.productId){product=ST.productId;editorOpen.clear();testResult=null;}
    panel.querySelectorAll('[data-route-editor]').forEach(e=>e.open?editorOpen.add(e.dataset.routeEditor):editorOpen.delete(e.dataset.routeEditor));
    if(!ST.dirty)bindRefs();
    panel.innerHTML=`<div class="card-head">檢測流程總覽 <span class="status">${cfg().enabled?'條件分流':on('swEnabled')?'順序檢測':'單次檢測'}</span></div><div class="card-body">
      <label><input id="routeEnabled" type="checkbox" ${cfg().enabled?'checked':''} onchange="routeEnable(this.checked)"> 啟用條件分流（選用）</label>
      <p class="route-note">單次與順序檢測可直接使用原有設定。需要依外觀執行不同檢查時，再啟用分流。</p>
      <div class="route-layout"><div class="route-editor">${cfg().enabled?cfg().branches.map(branchEditor).join('')+'<button class="btn" onclick="routeAdd()">＋ 新增條件分支</button>':'<p class="route-note">在下方編輯檢查組；右側總覽可點選檢查，也可收合。</p>'}
      ${cfg().enabled?'<p class="route-note">順序流程選定分支後鎖定至重置。外觀辨識請使用獨立於待檢部位的穩定特徵。</p>':''}
      <button class="btn" onclick="routePickTest()">圖片試跑（已儲存設定）</button><input id="routeTestFile" type="file" accept="image/png,image/jpeg" hidden onchange="routeTestImage(this.files[0])">
      <p class="route-note">試跑只檢查單張圖片與分支選擇，不推進現場流程，也不寫入履歷。多步驟時序須另行驗證。</p><div id="routeTestOutput" class="route-test" role="status"></div></div>
      <details ${graphOpen?'open':''} id="routeGraphDetails"><summary style="cursor:pointer;padding:8px">流程圖（展開／收合）</summary><div class="route-graph">${graph()}</div></details></div></div>`;
    document.getElementById('routeGraphDetails').ontoggle=e=>{graphOpen=e.target.open;};
    if(testResult){const route=testResult.routing;document.getElementById('routeTestOutput').textContent=(route?`分流：${({SELECTED:'已選擇',UNKNOWN:'未辨識',CONFLICT:'多重符合',INVALID:'設定異常'})[route.state]} ${route.branch_name||''}\n${route.observations.map(b=>`${b.matched?'✓':'—'} ${b.name}：${b.samples.map(s=>s.score??s.error??'—').join(' / ')}`).join('\n')}\n`:'')+`單張結果：${testResult.pass_result?(route?.action==='bypass'?'免檢 PASS':'PASS'):'未通過'}\n使用已儲存版本 ${testResult.revision}`;}
  };
  window.routeEnable=v=>{cfg().enabled=v;testResult=null;markDirty();};
  window.routeAdd=()=>{const key=routeUid();cfg().branches.push({key,name:`條件分支 ${cfg().branches.length+1}`,logic:'ALL',region_ids:[],action:'inspect',step_numbers:[]});editorOpen.add(key);bindRefs();markDirty();};
  window.routeSet=(i,k,v)=>{cfg().branches[i][k]=v;if(k==='action'&&v==='bypass')cfg().branches[i].step_numbers=[];bindRefs();testResult=null;markDirty();};
  window.routeCheck=(i,k,n,v)=>{const b=cfg().branches[i];b[k]=v?[...new Set([...b[k],n])]:b[k].filter(x=>x!==n);bindRefs();testResult=null;markDirty();};
  window.routeDelete=i=>{if(confirm('刪除此條件分支？檢查組與樣板會保留。')){cfg().branches.splice(i,1);bindRefs();testResult=null;markDirty();}};
  window.routeFocusStep=i=>{const node=document.querySelectorAll('.step-card')[i];if(node){node.scrollIntoView({behavior:'smooth',block:'center'});node.animate([{outline:'3px solid #008c83'},{outline:'3px solid transparent'}],{duration:1800});}};
  window.routePickTest=()=>{if(ST.dirty)return toast('請先儲存並套用，再試跑已儲存設定',true);if(!ST.productId)return toast('請先選擇設定',true);document.getElementById('routeTestFile').click();};
  window.routeTestImage=async file=>{if(!file)return;const pid=ST.productId;if(ST.dirty)return toast('設定尚未儲存',true);try{if(file.size>20*1024*1024)throw Error('圖片需小於 20 MB');const image_b64=await new Promise((resolve,reject)=>{const r=new FileReader();r.onload=()=>resolve(r.result);r.onerror=reject;r.readAsDataURL(file);});const res=await fetch(`${appBase()}/api/products/${pid}/routing-image-test`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({image_b64})});const d=await res.json();if(!res.ok)throw Error(d.error||'試跑失敗');if(pid!==ST.productId||ST.dirty)return;testResult=d;routeRefresh();}catch(e){toast(e.message,true);}};
  // Update the diagram after existing step edits and switch changes.
  const oldRender=renderSteps;renderSteps=function(){const out=oldRender();routeRefresh();return out;};
})();
