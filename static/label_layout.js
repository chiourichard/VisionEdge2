// Keep original row inputs, selection and save handlers.
(()=>{
 const panel=document.querySelector('.region-panel'),body=document.getElementById('regionBody');
 if(!panel||!body)return;
 panel.classList.add('label-card-panel');
 const content=panel.parentElement;content.classList.add('label-side-layout');
 const stage=document.createElement('div');stage.className='label-image-stage';
 [...content.children].filter(e=>e!==panel).forEach(e=>stage.append(e));content.prepend(stage);
 const tools=document.createElement('div');tools.className='label-browser-tools';
 tools.innerHTML='<input type="search" aria-label="搜尋 Label 名稱" placeholder="搜尋 Label 名稱…"><button type="button" class="btn label-expand">清除搜尋</button>';
 panel.querySelector('.region-panel-head').after(tools);
 const empty=document.createElement('p');empty.className='label-browser-empty';empty.textContent='沒有符合的 Label';body.parentElement.after(empty);
 let lastSelected=null,lastProduct=null;
 const search=tools.querySelector('input'),expand=tools.querySelector('button');
 const names=['編號','縮圖','名稱','類型','X','Y','W','H','比對門檻','位置容許偏移','操作'];
 function refresh(follow=false){
  const rows=[...body.children];
  if(lastProduct!==S.selectedPid){lastProduct=S.selectedPid;search.value='';lastSelected=null;}
  rows.forEach((row,i)=>{
   [...row.children].forEach((cell,j)=>cell.dataset.field=names[j]);
   if(!row.querySelector('.label-locate')){
    const button=document.createElement('button');button.type='button';button.className='btn label-locate';button.textContent='定位框選';
    button.onclick=e=>{e.stopPropagation();row.click();};row.firstElementChild.append(button);
    const info=document.createElement('span');info.className='label-coordinates';const r=S.regions[i];info.textContent=`X ${r.x} · Y ${r.y} · ${r.w} × ${r.h}`;row.firstElementChild.insertBefore(info,button);
   }
  });
  const selected=S.regions.find(r=>r._sel),changed=selected!==lastSelected;lastSelected=selected;
  if(follow&&changed&&selected)search.value='';
  const query=search.value.trim().toLocaleLowerCase();
  const matching=rows.filter((r,i)=>String(S.regions[i]?.label||'').toLocaleLowerCase().includes(query));
  const visible=new Set(matching);rows.forEach(row=>row.hidden=!visible.has(row));
  empty.hidden=matching.length>0;if(follow&&changed){body.querySelector('tr.rsel')?.scrollIntoView({block:'nearest'});}
 }
 expand.onclick=()=>{search.value='';refresh();search.focus();};search.oninput=()=>{refresh();};
 const original=renderTable;renderTable=function(...args){const result=original.apply(this,args);refresh(true);return result;};
 window.addEventListener('resize',()=>refresh());refresh();
})();
