const workflowFields = {
 workflow_recording: {wfRecEnabled:['enabled',false],wfRecMode:['mode','end'],wfSeconds:['seconds',15],wfPass:['pass',false],wfFail:['fail',true]}

};
function packEnabled() {
 return document.getElementById('wfStartMode').value !== 'off';
}
function workflowVisibility() {
 const enabled = document.getElementById('wfRecEnabled').checked;
 const fixed = document.getElementById('wfRecMode').value === 'seconds';
 document.getElementById('wfRecordingFields').hidden = !enabled;
 document.getElementById('wfSeconds').disabled = !enabled || !fixed;
 const mode = document.getElementById('wfStartMode').value;
 document.getElementById('wfIoFields').hidden = mode !== 'zlan';
 document.getElementById('wfEarlyPassHint').hidden = document.getElementById('wfResultAt').value !== 'final_verified';
 document.getElementById('cycleModeHint').textContent = {
  off: '依此產品的一般檢測流程運作。',
  vision: '影像符合起始條件後，開始執行 Step 1。',
  zlan: '收到 Start DI 且影像符合起始條件後，開始執行 Step 1。'
 }[mode];
}
for (const id of ['wfRecEnabled', 'wfRecMode', 'wfResultAt']) {
 document.getElementById(id).addEventListener('change', workflowVisibility);
}
let savedWorkflowIO = {};
function workflowLoad(config) {
 savedWorkflowIO = {...config.workflow_io};
 document.getElementById('wfStartMode').value = !config.enabled ? 'off' : savedWorkflowIO.enabled ? 'zlan' : 'vision';
 document.getElementById('wfResultAt').value = savedWorkflowIO.result_at || 'removed';
 for (const [group, fields] of Object.entries(workflowFields)) {
  for (const [id,[key,fallback]] of Object.entries(fields)) {
   const field = document.getElementById(id);
   const value = config[group]?.[key] ?? fallback;
   if (field.type === 'checkbox') field.checked = value;
   else field.value = value;
  }
 }
 workflowVisibility();
}
function workflowBody(group) {
 return Object.fromEntries(Object.entries(workflowFields[group]).map(([id,[key,fallback]]) => {
  const field = document.getElementById(id);
  const value = field.type === 'checkbox' ? field.checked : typeof fallback === 'number' ? Number(field.value) : field.value;
  return [key,value];
 }));
}
function packLoad(cfg){
 cfg=cfg||{};
 workflowLoad(cfg);
 for(const [id,key,fallback] of [['packMode','mode','box'],['packNgScope','ng_scope','global'],['packStable','stable_sec',.8],['packFinal','final_sec',1],['packMargin','margin',8]])document.getElementById(id).value=cfg[key]??fallback;
 packOptions();
 for(const [id,key] of [['packVacant','vacant_region_id'],['packReady','ready_region_id'],['packPresence','presence_region_id']])document.getElementById(id).value=String(cfg[key]||0);
 ST.steps.forEach(s=>s.final_visible=cfg.enabled?(cfg.final_step_numbers||[]).includes(s.step_no):s.required!==false);
 ST.steps.forEach(s=>s.global_ng=(cfg.global_ng_step_numbers||[]).includes(s.step_no));
 packChange(false);
}
function packOptions(){
 const options=ST.templates.filter(t=>Number(t.product_id)===Number(ST.productId)).map(t=>`<option value="${Number(t.id)}">${esc(t.label||t.sample_name||'樣板')} #${Number(t.id)}</option>`).join('');
 for(const id of ['packVacant','packReady','packPresence']){const el=document.getElementById(id),value=el.value;el.innerHTML='<option value="0">請選擇樣板</option>'+options;el.value=value||'0';}
}
function packChange(dirty=true){
 workflowVisibility();
 const enabled=packEnabled();
 document.body.classList.toggle('pack-setup-on',enabled);
 document.getElementById('packFields').hidden=!enabled;
 document.getElementById('packReadyField').hidden=document.getElementById('packMode').value==='fixture';
 if(enabled){ST.steps.forEach(s=>s.allow_out_of_order=false);setOn('swEnabled',true);setOn('swStrict',true);setOn('swLatch',true);document.getElementById('autoReset').value='MANUAL';}
 document.getElementById('autoReset').disabled=enabled;
 for(const id of ['swEnabled','swStrict','swLatch']){const el=document.getElementById(id);el.classList.toggle('disabled',enabled);el.setAttribute('aria-disabled',String(enabled));}
 renderSteps();
 if(dirty)markDirty();
}
function packBody(){return{
 enabled:packEnabled(),mode:document.getElementById('packMode').value,
 vacant_region_id:Number(document.getElementById('packVacant').value),ready_region_id:Number(document.getElementById('packReady').value),presence_region_id:Number(document.getElementById('packPresence').value),
 stable_sec:Number(document.getElementById('packStable').value),final_sec:Number(document.getElementById('packFinal').value),margin:Number(document.getElementById('packMargin').value),
 workflow_recording:workflowBody('workflow_recording'),
 workflow_io:{...savedWorkflowIO, enabled:document.getElementById('wfStartMode').value==='zlan', result_at:document.getElementById('wfResultAt').value},
 ng_scope:document.getElementById('packNgScope').value,
 global_ng_step_numbers:ST.steps.flatMap((s,i)=>s.enabled&&s.global_ng?[i+1]:[]),
 final_step_numbers:ST.steps.flatMap((s,i)=>s.enabled&&s.final_visible!==false?[i+1]:[])
}}
async function packAssign(i){return studioMutation(async()=>{
 const region=VL.regions[i];if(!region||!ST.productId)return;
 const role=document.getElementById('vlPackRole_'+i).value;
 const res=await fetch(`${appBase()}/api/products/${ST.productId}/regions/append`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({label:region.label,x:Math.round(region.x),y:Math.round(region.y),w:Math.round(region.w),h:Math.round(region.h),threshold:region.threshold,search_margin:Number(document.getElementById('packMargin').value)||8,source_image_b64:region._srcB64})});
 const d=await res.json();if(!res.ok||!d.ok)throw Error(d.error||'樣板儲存失敗');
 ST.templates.push({...d.region,product_id:ST.productId});packOptions();document.getElementById(role).value=String(d.region.id);
 VL.regions.splice(i,1);renderTable();drawOverlay();markDirty();toast('已設定循環樣板，請儲存並套用');
})}
