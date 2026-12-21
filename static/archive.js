/* Independent archive settings: saving does not restart the camera. */
(() => {
  const fields = ['enabled','mode','device','http_url','allow_plain_http','token','smb_share','username','password','domain','smb_version','photos','recordings','evidence','snapshot_pass','snapshot_fail','snapshot_unknown','auto_policy','auto_steps','auto_format','auto_every','auto_bypass'];
  const el = key => document.getElementById('archive_' + key);
  let loaded = false, busy = false, dirty = false;
  const card = document.getElementById('archiveCard');
  const base = new URL('./api/edge/archive', location.href).pathname;
  el('http_url').addEventListener('input', () => {
    el('allow_plain_http').checked = false;
    mode();
  });
  function mode() {
    const policy = el('auto_policy').value;
    document.getElementById('autoSample').style.display = policy === 'sample' ? 'block' : 'none';
    document.getElementById('autoSample').hidden = policy !== 'sample';
    for (const key of ['auto_format','auto_steps','auto_bypass']) el(key).disabled = policy === 'off';
    const plain = el('mode').value === 'http' && /^http:/i.test(el('http_url').value.trim());
    document.getElementById('plainHttpNotice').hidden = !plain;
    if (!plain) el('allow_plain_http').checked = false;
    document.getElementById('archiveHttpFields').hidden = el('mode').value !== 'http';
    document.getElementById('archiveSmbFields').hidden = el('mode').value !== 'smb';
  }
  card.addEventListener('input', () => { dirty = true; el('message').textContent = '歸檔設定尚未儲存'; });
  card.addEventListener('change', () => { dirty = true; mode(); });
  async function api(suffix='', data) {
    const response = await fetch(base+suffix, {method:data === undefined?'GET':'POST',
      headers:{'Content-Type':'application/json'}, body:data === undefined?undefined:JSON.stringify(data),
      signal:AbortSignal.timeout(12000)});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `HTTP ${response.status}`);
    return result;
  }
  function fill(config) {
    fields.forEach(key => {
      if (['token','password'].includes(key)) {
        el(key).value = '';
        el(key).placeholder = config[key+'_saved'] ? '已保存；留空沿用' : '尚未設定';
      } else if (el(key).type === 'checkbox') el(key).checked = !!config[key];
      else el(key).value = config[key] ?? '';
    });
    mode(); loaded = true;
  }
  async function refresh() {
    try {
      const status = await api();
      if (!loaded) fill(status.config);
      const pending = (status.counts.pending || 0) + (status.counts.sending || 0);
      const errors = status.errors || [];
      const phase = status.config.enabled ? '已啟用' : '已暫停';
      el('status').textContent = `${phase} · 待傳 ${pending} · 已完成 ${status.counts.done || 0}`;
      const lines = errors.map(e => `${e.relative || '歸檔'}：${e.error}${e.attempts ? `（已嘗試 ${e.attempts} 次）` : ''}`);
      if (status.error) lines.unshift(status.error);
      el('errors').textContent = lines.join('\n');
      if (status.test) el('testStatus').textContent = status.test.running ? '測試寫入中…' : status.test.ok ? '連線、寫入與檔案校驗成功' : `測試失敗：${status.test.error}`;
      const banner = document.getElementById('archiveNotice');
      banner.hidden = !pending && !lines.length;
      banner.textContent = `歸檔${status.config.enabled?'':'已暫停'}：${pending} 個檔案待傳。${lines.length?'傳送遇到問題，請到「設定 → 資料歸檔」查看；本機資料仍保留。':''}`;
    } catch (error) { el('status').textContent = '無法讀取歸檔狀態：'+error.message; }
  }
  async function save() {
    const data = {};
    fields.forEach(key => data[key] = el(key).type === 'checkbox' ? el(key).checked : el(key).value);
    if (data.auto_policy !== 'sample' && !/^[1-9][0-9]{0,3}$/.test(data.auto_every)) data.auto_every = '10';
    const result = await api('', data);
    fill(result.config); dirty = false;
    el('message').textContent = '歸檔設定已儲存；相機不需重啟。';
  }
  for (const [name, action] of [['save', save], ['test', async () => { await save(); await api('/test', {}); }], ['retry', async () => { await api('/retry', {}); el('message').textContent = '已排入重試'; }]]) {
    el(name).addEventListener('click', async () => {
      if (busy) return;
      busy = true;
      ['save','test','retry'].forEach(k => el(k).disabled = true);
      try { await action(); await refresh(); }
      catch (error) { el('message').textContent = error.message; }
      finally { busy = false; ['save','test','retry'].forEach(k => el(k).disabled = false); }
    });
  }
  window.addEventListener('beforeunload', e => { if (dirty) { e.preventDefault(); e.returnValue = ''; } });
  async function poll() { await refresh(); setTimeout(poll, 4000); }
  poll();
})();
