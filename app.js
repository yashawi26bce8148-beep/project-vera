'use strict';
/* VERA 2.0 front end. All user-provided text is escaped with esc() before it reaches innerHTML. */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const SYM = { INR: '₹', USD: '$', EUR: '€', GBP: '£' };
const FSTAT = { verified: 'Verified', uncertain: 'Uncertain', conflicting: 'Conflicting', missing: 'Missing', provisional: 'Provisional', calculated: 'Calculated' };
const TSTAT = { verified: 'Verified', needs_clarification: 'Needs clarification', provisional: 'Provisional', draft: 'Draft' };
const EVL = { created: 'Transaction created', extracted: 'Field extracted', revision_detected: 'Revision detected', conflict_detected: 'Conflict detected',
  uncertain_detected: 'Uncertain value detected', re_extracted: 'Re-extracted', clarification_requested: 'Clarification requested',
  clarification_deferred: 'Clarification postponed', field_confirmed: 'Value confirmed', field_corrected: 'Value corrected', marked_uncertain: 'Marked uncertain',
  transaction_saved: 'Transaction saved', transaction_reopened: 'Reopened for editing', transcript_updated: 'Transcript updated', transcribed: 'Speech recognised',
  audio_attached: 'Audio attached', details_updated: 'Details updated' };
let charts = [];
let cfg = { stt: { available: false, reason: '' }, max_audio_mb: 15, audio_types: [] };

/* ---------- utilities ---------- */
async function api(path, o = {}) {
  const init = { method: o.method || 'GET', headers: { 'X-VERA-Client': '1' } };
  if (o.json !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(o.json); }
  if (o.form) init.body = o.form;
  let r;
  try { r = await fetch(path, init); } catch (e) { throw new Error('Cannot reach the VERA server. Check that it is still running.'); }
  let data = null;
  try { data = await r.json(); } catch (e) { /* not json */ }
  if (!r.ok) throw new Error((data && data.error) || 'Request failed (' + r.status + ').');
  return data;
}
function toast(msg, err) {
  const t = document.createElement('div');
  t.className = 'toast' + (err ? ' err' : '');
  t.textContent = msg;
  $('#toasts').appendChild(t);
  setTimeout(() => t.remove(), err ? 6000 : 3500);
}
const fail = e => toast(e.message || String(e), true);
const money = (v, cur) => v == null ? '—' : (SYM[cur] || '') + new Intl.NumberFormat(cur === 'INR' ? 'en-IN' : 'en-US', { maximumFractionDigits: 4 }).format(v);
const nf = v => v == null ? '—' : new Intl.NumberFormat('en-IN', { maximumFractionDigits: 4 }).format(v);
const pl = u => /(x|s|ch|sh)$/.test(u) ? u + 'es' : u + 's';
const pill = (s, txt) => `<span class="pill s-${esc(s)}">${esc(txt || FSTAT[s] || TSTAT[s] || s)}</span>`;
const tpill = s => pill(s, TSTAT[s]);
const fmtDate = s => s ? esc(String(s).slice(0, 16).replace('T', ' ')) : '';
const getCur = () => { try { return +localStorage.getItem('vera.cur') || null; } catch (e) { return null; } };
const setCur = id => { try { localStorage.setItem('vera.cur', id); } catch (e) { /* ignore */ } };
function fieldValue(f, cur, t) {
  if (f.value == null) return f.status === 'conflicting' ? 'Awaiting choice' : '—';
  if (f.name === 'price_per_bottle') return money(f.value, cur);
  if (f.name === 'total_amount') return money(f.value, cur);
  const unit = f.name === 'box_quantity' ? t.package_unit : f.name === 'total_bottles' ? t.item_unit : t.item_unit;
  return nf(f.value) + ' ' + (f.value === 1 ? unit : pl(unit));
}
function icon(path) { return `<svg viewBox="0 0 24 24">${path}</svg>`; }
function emptyState(title, text, btn) {
  return `<div class="empty">${icon('<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 9h18M8 14h5"/>')}<h3>${esc(title)}</h3><p>${esc(text)}</p>${btn || ''}</div>`;
}
function dialog(html) {
  const d = $('#dlg');
  d.innerHTML = `<div class="in">${html}</div>`;
  if (!d.open) d.showModal();
  return d;
}
function confirmDialog(title, text, label, danger) {
  return new Promise(res => {
    const d = dialog(`<h3>${esc(title)}</h3><p>${esc(text)}</p><div class="row" style="justify-content:flex-end"><button class="btn" id="cNo">Cancel</button><button class="btn ${danger ? 'danger' : 'primary'}" id="cYes">${esc(label)}</button></div>`);
    $('#cNo', d).onclick = () => { d.close(); res(false); };
    $('#cYes', d).onclick = () => { d.close(); res(true); };
    d.onclose = () => res(false);
  });
}
function killCharts() { charts.forEach(c => c.destroy()); charts = []; }
function chartColors() { return { verified: '#1B7F46', needs_clarification: '#C77700', provisional: '#2F4FC0', draft: '#8A97AB' }; }

/* ---------- transaction picker ---------- */
async function txnPicker(root, route, onPick) {
  const list = await api('/api/transactions');
  if (!list.length) {
    root.innerHTML = `<div class="page-head"><h1>${esc(route.title)}</h1></div><div class="card">${emptyState('No transactions yet', 'Create a transaction first, or load the demo examples.', '<a class="btn primary" href="#/new">Create New Transaction</a>')}</div>`;
    return null;
  }
  let id = +route.arg || getCur();
  if (!list.find(t => t.id === id)) id = list[0].id;
  setCur(id);
  const opts = list.map(t => `<option value="${t.id}" ${t.id === id ? 'selected' : ''}>${esc(t.code)} · ${esc(t.customer_name || 'No customer')} · ${esc(TSTAT[t.status])}</option>`).join('');
  root.innerHTML = `<div class="page-head"><div><h1>${esc(route.title)}</h1><p>${esc(route.sub)}</p></div><div style="min-width:min(100%,320px)"><label for="pick">Transaction</label><select id="pick">${opts}</select></div></div><div id="body"></div>`;
  $('#pick').onchange = e => { setCur(+e.target.value); onPick(+e.target.value); };
  return id;
}

/* ---------- dependency graph ---------- */
const WIDE = { boxes: 'box_quantity', per: 'bottles_per_box', price: 'price_per_bottle' };
function layout(narrow) {
  if (narrow) return { vb: [360, 420], w: 160, h: 68, pos: { box_quantity: [8, 8], bottles_per_box: [192, 8], total_bottles: [100, 124], price_per_bottle: [8, 236], total_amount: [100, 344] } };
  return { vb: [720, 290], w: 190, h: 70, pos: { box_quantity: [10, 10], bottles_per_box: [10, 110], price_per_bottle: [10, 210], total_bottles: [265, 60], total_amount: [520, 140] } };
}
function graphSvg(t, selected, narrow) {
  const L = layout(narrow), P = L.pos, F = t.fields;
  const edges = [['box_quantity', 'total_bottles'], ['bottles_per_box', 'total_bottles'], ['total_bottles', 'total_amount'], ['price_per_bottle', 'total_amount']];
  let s = `<svg class="graph" viewBox="0 0 ${L.vb[0]} ${L.vb[1]}" role="group" aria-label="Dependency graph"><defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L10 5L0 10z" fill="#6A7B93"/></marker></defs>`;
  for (const [a, b] of edges) {
    const A = P[a], B = P[b];
    let x1, y1, x2, y2, d;
    if (B[1] > A[1] + L.h) { x1 = A[0] + L.w / 2; y1 = A[1] + L.h; x2 = B[0] + L.w / 2; y2 = B[1] - 3; const m = (y1 + y2) / 2; d = `M${x1} ${y1} C${x1} ${m} ${x2} ${m} ${x2} ${y2}`; }
    else { x1 = A[0] + L.w; y1 = A[1] + L.h / 2; x2 = B[0] - 3; y2 = B[1] + L.h / 2; const m = (x1 + x2) / 2; d = `M${x1} ${y1} C${m} ${y1} ${m} ${y2} ${x2} ${y2}`; }
    const weak = !['verified', 'calculated'].includes(F[a].status);
    s += `<path class="edge${weak ? ' weak' : ''}" d="${d}" marker-end="url(#ah)"/>`;
  }
  for (const n of Object.keys(P)) {
    const f = F[n], [x, y] = P[n];
    const v = fieldValue(f, t.currency, t);
    s += `<g class="nd st-${f.status}${selected === n ? ' sel' : ''}" data-n="${n}" tabindex="0" role="button" aria-label="${esc(f.label)}: ${esc(v)}, ${esc(FSTAT[f.status])}, ${f.kind}">
      <rect x="${x}" y="${y}" width="${L.w}" height="${L.h}" rx="12"/><text class="l" x="${x + 10}" y="${y + 21}">${esc(f.label)}</text>
      <text class="v" x="${x + 10}" y="${y + 41}">${esc(v.length > 22 ? v.slice(0, 21) + '…' : v)}</text>
      <text class="t" x="${x + 10}" y="${y + 59}">${f.kind === 'calculated' ? 'calculated' : 'extracted'} · ${esc(FSTAT[f.status].toLowerCase())}</text></g>`;
  }
  return s + '</svg>';
}
const legend = () => `<div class="legend" aria-label="Legend"><span><i class="sw verified"></i>Verified</span><span><i class="sw uncertain"></i>Uncertain</span><span><i class="sw conflicting"></i>Conflicting</span><span><i class="sw missing"></i>Missing</span><span><i class="sw calculated"></i>Calculated</span><span><i class="sw provisional"></i>Provisional</span><span>Dashed arrows leave an unresolved field.</span></div>`;
function mountGraph(box, t, sel, onSel) {
  const draw = () => {
    box.innerHTML = graphSvg(t, sel, box.clientWidth < 640);
    $$('.nd', box).forEach(g => {
      const go = () => onSel(g.dataset.n);
      g.onclick = go;
      g.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } };
    });
  };
  draw();
  let w = box.clientWidth;
  const ro = new ResizeObserver(() => { if (Math.abs(box.clientWidth - w) > 40 && (box.clientWidth < 640) !== (w < 640)) { w = box.clientWidth; draw(); } });
  ro.observe(box);
}
function nodeDetail(t, name) {
  const f = t.fields[name], L = n => t.fields[n].label;
  const ev = f.evidence && f.evidence.length ? f.evidence.map(e => t.segments[e.segment] ? `"${esc(t.segments[e.segment].text)}"` : '').filter(Boolean).filter((x, i, a) => a.indexOf(x) === i).join('<br>') : '';
  let src = f.kind === 'calculated' ? `Calculated: ${esc(f.formula)}` : (f.source_type === 'manual' ? 'Entered in the form' : f.source_type === 'user' ? 'Confirmed or corrected by the user' : 'Extracted from the transcript by rule');
  let h = `<h3>${esc(f.label)}</h3><dl><dt>Current value</dt><dd class="mono">${esc(fieldValue(f, t.currency, t))}</dd><dt>Type</dt><dd>${f.kind === 'calculated' ? 'Calculated field' : 'Extracted (spoken) field'}</dd><dt>Source</dt><dd>${src}</dd>
  <dt>Depends on</dt><dd>${f.depends_on.length ? f.depends_on.map(L).map(esc).join(', ') : 'Nothing (input)'}</dd><dt>Dependent fields</dt><dd>${f.dependents.length ? f.dependents.map(L).map(esc).join(', ') : 'None (final output)'}</dd><dt>Status</dt><dd>${pill(f.status)}</dd>`;
  if (f.kind === 'extracted') {
    h += `<dt>Original extracted</dt><dd>${nf(f.extracted_value)}</dd>`;
    if (f.revised_value != null) h += `<dt>${f.revision_kind === 'conflict' ? 'Later value' : 'Revised'}</dt><dd>${nf(f.revised_value)}</dd>`;
    if (f.corrected_value != null) h += `<dt>Your correction</dt><dd>${nf(f.corrected_value)}</dd>`;
  }
  if (f.options && f.options.length) h += `<dt>If earlier / later</dt><dd class="mono">${f.options.map(o => nf(o.value ?? o)).join(' or ')}</dd>`;
  if (f.note) h += `<dt>Note</dt><dd>${esc(f.note)}</dd>`;
  if (ev) h += `<dt>Evidence</dt><dd>${ev}</dd>`;
  return h + '</dl>';
}

/* ---------- field editing component (shared) ---------- */
function fieldActions(t, name, done) {
  const f = t.fields[name], el = document.createElement('div');
  el.className = 'field-actions';
  const pre = f.value ?? f.extracted_value ?? '';
  const cur = t.currency;
  let h = `<div><label for="fv-${name}">${esc(f.label)}${name === 'price_per_bottle' ? ' (' + (SYM[cur] || cur) + ')' : ''}</label><input id="fv-${name}" type="number" inputmode="decimal" min="0" step="any" value="${esc(pre)}"></div><div class="row">`;
  if (f.status === 'conflicting') {
    const a = f.extracted_value, b = f.revised_value, fmt = v => name === 'price_per_bottle' ? money(v, cur) : nf(v);
    h += `<button class="btn primary" data-v="${a}" data-a="confirm">Confirm ${esc(fmt(a))}</button><button class="btn primary" data-v="${b}" data-a="confirm">Confirm ${esc(fmt(b))}</button>`;
  } else if (f.status !== 'verified' && f.value != null) {
    h += `<button class="btn primary" data-a="confirm" data-v="${f.value}">Confirm ${esc(name === 'price_per_bottle' ? money(f.value, cur) : nf(f.value))}</button>`;
  }
  h += `<button class="btn navy" data-a="edit">${f.status === 'verified' ? 'Save new value' : 'Edit value'}</button>`;
  if (f.status === 'verified') h += `<button class="btn" data-a="mark_uncertain">Mark as uncertain</button>`;
  el.innerHTML = h + '</div>';
  $$('button', el).forEach(b => b.onclick = async () => {
    try {
      b.disabled = true;
      const a = b.dataset.a;
      const json = { action: a };
      if (a === 'confirm' && b.dataset.v !== undefined) json.value = b.dataset.v;
      else if (a !== 'mark_uncertain') json.value = $('#fv-' + name, el).value;
      const nt = await api(`/api/transactions/${t.id}/fields/${name}`, { method: 'POST', json });
      toast(a === 'mark_uncertain' ? f.label + ' marked uncertain. Dependent totals are now provisional.' : f.label + ' updated. Dependent values were recalculated.');
      refreshBadge();
      done(nt);
    } catch (e) { b.disabled = false; fail(e); }
  });
  return el;
}

/* ---------- recorder ---------- */
function Recorder(root, opts = {}) {
  const st = { blob: null, url: null, rec: null, stream: null, timer: null, t0: 0, name: '' };
  root.innerHTML = `<div class="row"><button class="btn primary" type="button" data-k="start">Start Recording</button><button class="btn" type="button" data-k="stop" disabled>Stop Recording</button><button class="btn" type="button" data-k="play" disabled>Play Recording</button>
    <label class="btn" style="margin:0;cursor:pointer" for="${root.id}-file">Upload Audio</label><input id="${root.id}-file" type="file" accept="audio/*,.webm,.ogg,.wav,.mp3,.m4a,.mp4" style="position:absolute;left:-9999px"></div>
    <p class="hint" style="margin:10px 0 0"><span data-k="dot"></span><b>Status:</b> <span data-k="status">Idle. Allowed: ${esc(cfg.audio_types.join(', '))}; maximum ${cfg.max_audio_mb} MB.</span> · <b>Duration:</b> <span data-k="dur">0:00</span></p><audio data-k="audio" controls hidden aria-label="Audio preview"></audio>`;
  const q = k => $(`[data-k=${k}]`, root);
  const status = t => q('status').textContent = t;
  const dur = s => { q('dur').textContent = Math.floor(s / 60) + ':' + String(Math.floor(s % 60)).padStart(2, '0'); };
  const set = (blob, name) => {
    if (st.url) URL.revokeObjectURL(st.url);
    st.blob = blob; st.name = name; st.url = URL.createObjectURL(blob);
    q('audio').src = st.url; q('audio').hidden = false; q('play').disabled = false;
    q('audio').onloadedmetadata = () => { if (isFinite(q('audio').duration)) dur(q('audio').duration); };
    if (opts.onChange) opts.onChange(blob, name);
  };
  q('start').onclick = async () => {
    if (!navigator.mediaDevices || !window.MediaRecorder) return status('This browser cannot record audio (or the page is not served from localhost/HTTPS). Use Upload Audio or type a transcript.');
    try {
      st.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (e) {
      const m = { NotAllowedError: 'Microphone permission was denied. Allow it in the browser address bar, or use Upload Audio.', NotFoundError: 'No microphone was found on this device.', NotReadableError: 'The microphone is busy in another app.' };
      return status(m[e.name] || 'Could not start the microphone (' + e.name + ').');
    }
    const chunks = [];
    st.rec = new MediaRecorder(st.stream);
    st.rec.ondataavailable = e => e.data && e.data.size && chunks.push(e.data);
    st.rec.onstop = () => {
      clearInterval(st.timer); st.stream.getTracks().forEach(t => t.stop());
      q('dot').innerHTML = '';
      const type = st.rec.mimeType || 'audio/webm';
      const ext = type.includes('ogg') ? 'ogg' : type.includes('mp4') ? 'm4a' : 'webm';
      set(new Blob(chunks, { type }), 'recording.' + ext);
      status('Recording saved in this page. Upload happens when you create the transaction.');
    };
    st.rec.start(); st.t0 = Date.now();
    st.timer = setInterval(() => dur((Date.now() - st.t0) / 1000), 250);
    q('dot').innerHTML = '<span class="rec-dot" aria-hidden="true"></span> ';
    status('Recording…'); q('start').disabled = true; q('stop').disabled = false;
  };
  q('stop').onclick = () => { if (st.rec && st.rec.state !== 'inactive') st.rec.stop(); q('start').disabled = false; q('stop').disabled = true; };
  q('play').onclick = () => { const a = q('audio'); a.paused ? a.play().catch(() => status('Playback was blocked by the browser.')) : a.pause(); };
  $('input[type=file]', root).onchange = e => {
    const f = e.target.files[0]; e.target.value = '';
    if (!f) return;
    const ext = (f.name.split('.').pop() || '').toLowerCase();
    if (!cfg.audio_types.includes(ext)) return status('Unsupported file type ".' + ext + '". Allowed: ' + cfg.audio_types.join(', ') + '.');
    if (f.size > cfg.max_audio_mb * 1048576) return status('That file is larger than ' + cfg.max_audio_mb + ' MB.');
    if (!f.size) return status('That file is empty.');
    set(f, f.name); status('Loaded "' + f.name + '".');
  };
  return { get blob() { return st.blob; }, get name() { return st.name; } };
}
function dictation(root, onText) {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const el = document.createElement('div');
  if (!SR) { el.innerHTML = '<p class="hint">Browser dictation is not available in this browser, so please type or paste the transcript.</p>'; root.appendChild(el); return; }
  el.innerHTML = `<div class="row"><button class="btn" type="button">Dictate with browser speech recognition</button><span class="tag sim">Optional · browser service</span></div><p class="hint" style="margin:6px 0 0" data-s></p>`;
  root.appendChild(el);
  const btn = $('button', el), s = $('[data-s]', el);
  let rec = null;
  btn.onclick = () => {
    if (rec) { rec.stop(); return; }
    rec = new SR(); rec.lang = 'en-IN'; rec.interimResults = false;
    rec.onresult = e => { const r = e.results[0][0]; onText(r.transcript, typeof r.confidence === 'number' && r.confidence > 0 ? r.confidence : null); };
    rec.onerror = e => { s.textContent = 'Dictation error: ' + e.error + '. Type the transcript instead.'; };
    rec.onend = () => { rec = null; btn.textContent = 'Dictate with browser speech recognition'; };
    s.textContent = 'Listening… (the browser may send audio to its own speech service)'; btn.textContent = 'Stop dictation';
    try { rec.start(); } catch (e) { s.textContent = 'Could not start dictation.'; rec = null; }
  };
}

/* ---------- views ---------- */
async function viewDashboard(root) {
  const d = await api('/api/dashboard');
  const cards = [['Total Transactions', d.total, ''], ['Verified Transactions', d.verified, 'ok'], ['Requiring Clarification', d.needs_clarification, 'warn'], ['Unresolved Transactions', d.unresolved, 'blue']]
    .map(c => `<div class="card stat ${c[2]}"><span class="n">${c[1]}</span><span class="l">${c[0]}</span></div>`).join('');
  const rows = d.recent.map(r => `<tr class="click" data-id="${r.id}" tabindex="0"><td data-label="ID" class="mono">${esc(r.code)}</td><td data-label="Customer">${esc(r.customer_name || '—')}</td><td data-label="Amount" class="num">${esc(money(r.total_amount, r.currency))}${r.amount_state === 'provisional' ? ' <span class="hint">(provisional)</span>' : ''}</td><td data-label="Status">${tpill(r.status)}</td></tr>`).join('');
  root.innerHTML = `<div class="page-head"><div><h1>Welcome to VERA 2.0</h1><p>Your intelligent transaction verification workspace.</p></div><a class="btn primary" href="#/new">Create New Transaction</a></div>
  <div class="grid g4">${cards}</div>
  ${d.total === 0 ? `<div class="card mt">${emptyState('No transactions yet', 'Create a transaction from a transcript or audio, or load the demo examples to explore the prototype.', '<div class="row" style="justify-content:center"><a class="btn primary" href="#/new">Create New Transaction</a><button class="btn" id="loadDemo">Load demo examples</button></div>')}</div>` : `
  <div class="grid g2 mt"><div class="card"><h2>Recent transactions</h2><div class="scroll"><table class="rtable"><thead><tr><th>ID</th><th>Customer</th><th class="num">Amount</th><th>Status</th></tr></thead><tbody>${rows}</tbody></table></div><a href="#/history">View all</a></div>
  <div class="card"><h2>Verification status</h2><div class="chartbox"><canvas id="ch" aria-label="Transaction status chart"></canvas></div></div></div>
  <div class="card mt"><h2>Recent activity</h2><ul class="log">${d.activity.map(a => `<li><b>${esc(EVL[a.event_type] || a.event_type)}</b> · ${esc(a.code)} · ${fmtDate(a.timestamp)} UTC${a.detail ? '<br>' + esc(a.detail) : ''}</li>`).join('')}</ul></div>`}`;
  $$('tr.click', root).forEach(tr => { const go = () => { setCur(tr.dataset.id); location.hash = '#/summary/' + tr.dataset.id; }; tr.onclick = go; tr.onkeydown = e => e.key === 'Enter' && go(); });
  const ld = $('#loadDemo'); if (ld) ld.onclick = async () => { await api('/api/demo/load', { method: 'POST', json: { scenario: 'all' } }); toast('Demo examples loaded.'); refreshBadge(); route(); };
  if ($('#ch')) {
    const c = chartColors(), keys = Object.keys(d.counts);
    charts.push(new Chart($('#ch'), { type: 'doughnut', data: { labels: keys.map(k => TSTAT[k]), datasets: [{ data: keys.map(k => d.counts[k]), backgroundColor: keys.map(k => c[k]) }] }, options: { maintainAspectRatio: false, plugins: { legend: { position: 'bottom' } } } }));
  }
}

async function viewNew(root) {
  let def = 'INR'; try { def = localStorage.getItem('vera.currency') || 'INR'; } catch (e) { /* ignore */ }
  root.innerHTML = `<div class="page-head"><div><h1>New Transaction</h1><p>Record or upload audio, or enter a transcript. VERA extracts the fields and checks their dependencies.</p></div><button class="btn" id="demoFill" type="button">Use the 25-box demo example</button></div>
  <form id="f" novalidate class="stack">
  <div class="card"><h2>Transaction details</h2><div class="form">
    <div><label for="customer_name">Customer name</label><input id="customer_name" name="customer_name" maxlength="120" autocomplete="off"></div>
    <div><label for="product_name">Product name</label><input id="product_name" name="product_name" maxlength="120" autocomplete="off"></div>
    <div><label for="box_quantity">Quantity (packages)</label><input id="box_quantity" name="box_quantity" type="number" min="0" step="any" inputmode="decimal"></div>
    <div><label for="package_unit">Package unit</label><input id="package_unit" name="package_unit" value="box" maxlength="30"></div>
    <div><label for="bottles_per_box">Items per box or package</label><input id="bottles_per_box" name="bottles_per_box" type="number" min="0" step="any" inputmode="decimal"></div>
    <div><label for="item_unit">Item unit</label><input id="item_unit" name="item_unit" value="bottle" maxlength="30"></div>
    <div><label for="price_per_bottle">Unit price</label><input id="price_per_bottle" name="price_per_bottle" type="number" min="0" step="any" inputmode="decimal"></div>
    <div><label for="currency">Currency</label><select id="currency" name="currency">${cfg.currencies.map(c => `<option ${c === def ? 'selected' : ''}>${c}</option>`).join('')}</select></div>
    <div><label for="delivery_date">Delivery date</label><input id="delivery_date" name="delivery_date" type="date"></div>
    <div class="wide"><label for="instructions">Additional spoken instructions</label><textarea id="instructions" name="instructions" maxlength="1000" style="min-height:70px"></textarea></div>
  </div><p class="hint" style="margin:10px 0 0">Numbers typed here are compared with the transcript. If they disagree, VERA asks which one is right instead of choosing silently.</p></div>
  <div class="grid g2">
  <div class="card"><h2>A. Record or upload audio</h2><div id="rec1"></div></div>
  <div class="card"><h2>B. Enter a transcript manually</h2><label for="transcript">Transcript</label><textarea id="transcript" name="transcript" maxlength="5000" placeholder="Example: Deliver 20 boxes, 10 bottles in each box, at ₹50 per bottle. Actually, make it 25 boxes."></textarea><div id="dict" class="mt"></div>
  <p class="hint">Speech recognition: ${cfg.stt.available ? '<b>Vosk is configured</b>; recorded audio can be transcribed after you create the transaction.' : 'no speech engine is configured on this server, so audio is stored but not transcribed. Type or paste the transcript here (labelled "Manual transcript").'}</p></div></div>
  <div class="row"><button class="btn primary" type="submit" id="go">Create transaction and extract fields</button><span class="hint" id="err" role="alert"></span></div></form>`;
  const rec = Recorder($('#rec1'), {});
  let meta = null, method = 'manual';
  dictation($('#dict'), (txt, conf) => { $('#transcript').value = txt; method = 'browser'; meta = conf != null ? { confidence: conf } : null; toast('Dictation added. Check it, then create the transaction.'); });
  $('#transcript').oninput = () => { method = 'manual'; meta = null; };
  $('#demoFill').onclick = () => {
    $('#customer_name').value = 'Sharma Wholesale Traders'; $('#product_name').value = 'Packaged water bottles';
    $('#transcript').value = 'Deliver 20 boxes, 10 bottles in each box, at ₹50 per bottle. Actually, make it 25 boxes.'; method = 'manual';
  };
  $('#f').onsubmit = async e => {
    e.preventDefault();
    const err = $('#err'); err.textContent = '';
    const fd = new FormData(), v = id => $('#' + id).value.trim();
    for (const k of ['customer_name', 'product_name', 'package_unit', 'item_unit', 'currency', 'delivery_date', 'instructions', 'transcript']) fd.append(k, v(k));
    for (const k of ['box_quantity', 'bottles_per_box', 'price_per_bottle']) {
      const x = v(k);
      if (x !== '' && !(Number(x) > 0)) return err.textContent = 'Enter positive numbers only in the quantity and price fields.';
      fd.append(k, x);
    }
    if (!v('transcript') && !rec.blob && !v('box_quantity') && !v('bottles_per_box') && !v('price_per_bottle')) return err.textContent = 'Add a transcript, an audio recording, or at least one numeric field first.';
    fd.append('transcript_method', v('transcript') ? method : 'none');
    if (meta) fd.append('transcript_meta', JSON.stringify(meta));
    if (rec.blob) fd.append('audio', rec.blob, rec.name || 'recording.webm');
    $('#go').disabled = true;
    try {
      const t = await api('/api/transactions', { method: 'POST', form: fd });
      setCur(t.id); refreshBadge();
      toast('Transaction ' + t.code + ' created.');
      location.hash = (!t.transcript && t.recordings.length) ? '#/audio/' + t.id : '#/verify/' + t.id;
    } catch (ex) { err.textContent = ex.message; $('#go').disabled = false; }
  };
}

async function viewAudio(root, arg) {
  const load = async id => {
    const t = await api('/api/transactions/' + id), body = $('#body');
    const methodLabel = { manual: 'Manual transcript', browser: 'Browser speech recognition', vosk: 'Vosk speech recognition', none: 'No transcript yet' }[t.transcript_method];
    const words = t.recordings.flatMap(r => r.words || []);
    const conf = t.transcript_meta && t.transcript_meta.confidence;
    body.innerHTML = `<div class="alert info"><b>Process:</b> Audio Input → Speech Recognition → Transcript → Transaction Extraction. ${cfg.stt.available ? 'Vosk is configured on this server.' : 'No speech engine is configured here (' + esc(cfg.stt.reason) + '), so VERA will not pretend to transcribe. Use the manual transcript box.'}</div>
    <div class="grid g2"><div class="card"><h2>Original audio</h2>${t.recordings.length ? t.recordings.map(r => `<div style="margin-bottom:12px"><b>${esc(r.original_name || 'Recording')}</b> <span class="hint">${esc(r.created_at)} UTC · ${Math.round(r.size / 1024)} KB</span><audio controls preload="none" src="/api/recordings/${r.id}/file"></audio></div>`).join('') : '<p class="muted">No audio attached to this transaction yet.</p>'}
      <h3 class="mt">Add audio</h3><div id="rec2"></div><button class="btn navy mt" id="attach" disabled>Attach to this transaction</button></div>
    <div class="card"><h2>Speech processing</h2><dl class="detail" style="display:grid;grid-template-columns:auto 1fr;gap:6px 14px;margin:0 0 12px"><dt class="muted">Method</dt><dd style="margin:0"><b>${esc(methodLabel)}</b></dd>
      <dt class="muted">Status</dt><dd style="margin:0">${t.transcript ? 'Transcript available' : (t.recordings.length ? 'Waiting for transcript' : 'No audio or transcript')}</dd>
      <dt class="muted">Confidence</dt><dd style="margin:0">${conf != null ? Math.round(conf * 100) + '% (reported by the speech engine)' : 'Not provided by this method'}</dd>
      <dt class="muted">Timestamps</dt><dd style="margin:0">${words.length ? words.length + ' word timings available' : 'Not provided by this method'}</dd></dl>
      <div class="row"><button class="btn navy" id="run" ${t.recordings.length ? '' : 'disabled'}>Run speech recognition</button></div><p class="hint mt" id="runmsg">${cfg.stt.available ? '' : 'Speech recognition is not configured. See README to enable Vosk.'}</p>
      <label for="tr" class="mt">Transcript (edit or enter manually)</label><textarea id="tr" maxlength="5000">${esc(t.transcript)}</textarea><div class="row mt"><button class="btn primary" id="saveTr">Save transcript and extract fields</button></div></div></div>
    ${words.length ? `<div class="card mt"><h2>Word timings</h2><div class="scroll"><table><thead><tr><th>Word</th><th class="num">Start (s)</th><th class="num">End (s)</th><th class="num">Confidence</th></tr></thead><tbody>${words.slice(0, 200).map(w => `<tr><td>${esc(w.word)}</td><td class="num">${w.start}</td><td class="num">${w.end}</td><td class="num">${w.conf != null ? Math.round(w.conf * 100) + '%' : '—'}</td></tr>`).join('')}</tbody></table></div></div>` : ''}`;
    const r2 = Recorder($('#rec2', body), { onChange: () => { $('#attach').disabled = false; } });
    $('#attach').onclick = async () => { const fd = new FormData(); fd.append('audio', r2.blob, r2.name || 'recording.webm'); try { await api(`/api/transactions/${id}/audio`, { method: 'POST', form: fd }); toast('Audio attached.'); load(id); } catch (e) { fail(e); } };
    $('#run').onclick = async () => { $('#run').disabled = true; $('#runmsg').textContent = 'Processing…'; try { await api(`/api/transactions/${id}/transcribe`, { method: 'POST', json: {} }); toast('Speech recognised and fields extracted.'); load(id); } catch (e) { $('#runmsg').textContent = e.message; $('#run').disabled = false; } };
    $('#saveTr').onclick = async () => { try { await api(`/api/transactions/${id}/transcript`, { method: 'POST', json: { transcript: $('#tr').value, method: 'manual' } }); toast('Transcript saved and fields extracted.'); refreshBadge(); location.hash = '#/verify/' + id; } catch (e) { fail(e); } };
  };
  const id = await txnPicker(root, { title: 'Audio Recording', sub: 'Original audio, speech processing and the transcript.', arg }, load);
  if (id) await load(id);
}

function highlight(t) {
  const marks = [];
  for (const k of ['box_quantity', 'bottles_per_box', 'price_per_bottle']) for (const e of t.fields[k].evidence || []) marks.push({ s: e.start, e: e.end, c: t.fields[k].status === 'conflicting' ? 'bad' : (t.fields[k].revision_kind === 'applied' ? 'rev' : ''), k });
  marks.sort((a, b) => a.s - b.s);
  let out = '', pos = 0; const T = t.transcript;
  for (const m of marks) { if (m.s < pos) continue; out += esc(T.slice(pos, m.s)) + `<mark class="${m.c}" title="${esc(t.fields[m.k].label)}">${esc(T.slice(m.s, m.e))}</mark>`; pos = m.e; }
  return out + esc(T.slice(pos));
}

async function viewVerify(root, arg) {
  const draw = t => {
    setCur(t.id);
    const F = t.fields, cur = t.currency, L = n => F[n].label;
    const tb = F.total_bottles, ta = F.total_amount;
    const rows = ['box_quantity', 'bottles_per_box', 'price_per_bottle'].map(n => {
      const f = F[n], unit = n === 'price_per_bottle' ? v => money(v, cur) : nf;
      return `<tr><td data-label="Field"><b>${esc(f.label)}</b></td><td data-label="Original" class="num">${f.extracted_value != null ? unit(f.extracted_value) : '—'}</td><td data-label="Revised" class="num">${f.revised_value != null ? unit(f.revised_value) : '—'}</td><td data-label="Your correction" class="num">${f.corrected_value != null ? unit(f.corrected_value) : '—'}</td><td data-label="Final value" class="num"><b>${f.value != null ? unit(f.value) : '—'}</b></td><td data-label="Status">${pill(f.status)}</td><td data-label="" class="full noprint"><button class="btn small" data-rev="${n}">Review</button></td></tr><tr data-ar="${n}" hidden><td colspan="7" class="full"></td></tr>`;
    }).join('');
    const conflicts = t.unresolved.filter(n => F[n].status === 'conflicting');
    const warn = conflicts.map(n => `<div class="alert warn"><b>${n === 'price_per_bottle' ? 'Two different prices were detected. Please confirm which price should be used.' : 'Two different values were detected for ' + esc(L(n).toLowerCase()) + '. Please confirm which one should be used.'}</b><br>Earlier value: ${n === 'price_per_bottle' ? money(F[n].extracted_value, cur) : nf(F[n].extracted_value)} · Later value: ${n === 'price_per_bottle' ? money(F[n].revised_value, cur) : nf(F[n].revised_value)}<br><span class="hint">${esc(F[n].note)}</span><div class="row mt" data-w="${n}"></div></div>`).join('');
    const unc = t.unresolved.filter(n => F[n].status !== 'conflicting').map(n => `<div class="alert warn"><b>${esc(L(n))} is ${esc(FSTAT[F[n].status].toLowerCase())}.</b> ${esc(F[n].note)} <a href="#/clarify">Answer in the Clarification Centre</a></div>`).join('');
    $('#body').innerHTML = `<div class="row" style="margin-bottom:14px"><b>${esc(t.code)}</b> ${tpill(t.status)}<span class="muted">${esc(t.customer_name || 'No customer name')}</span><span class="right row noprint"><a class="btn small" href="#/graph/${t.id}">Dependency graph</a><a class="btn small" href="#/summary/${t.id}">Summary</a></span></div>
    ${warn}${unc}
    <div class="card"><h2>Transcript</h2><div class="quote">${t.transcript ? highlight(t) : '<span class="muted">No transcript yet. <a href="#/audio/' + t.id + '">Add one</a>.</span>'}</div><p class="hint mt">Method: <b>${esc({ manual: 'Manual transcript', browser: 'Browser speech recognition', vosk: 'Vosk speech recognition', none: 'None' }[t.transcript_method])}</b> · Highlights show the evidence for each extracted field. Extraction is rule-based and handles only simple phrasing.</p></div>
    <div class="card"><h2>Extracted fields</h2><div class="scroll"><table class="rtable"><thead><tr><th>Field</th><th class="num">Original extracted</th><th class="num">Revised</th><th class="num">Your correction</th><th class="num">Final value</th><th>Status</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>
    <p class="hint">Original values and corrections are kept separately and never overwritten. Calculated values below are derived, not typed.</p></div>
    <div class="grid g2"><div class="card"><h2>Calculation</h2>
      <div class="calc">${tb.value != null ? `${nf(F.box_quantity.value)} × ${nf(F.bottles_per_box.value)} = ${nf(tb.value)} ${esc(pl(t.item_unit))}` : `${esc(L('total_bottles'))}: cannot be calculated yet`} ${pill(tb.status)}</div>
      <div class="calc">${ta.value != null ? `${nf(tb.value)} × ${money(F.price_per_bottle.value, cur)} = ${money(ta.value, cur)}` : (ta.options.length ? `Depends on the price: ${ta.options.map(o => money(o.value, cur)).join(' or ')}` : `${esc(L('total_amount'))}: cannot be calculated yet`)} ${pill(ta.status)}</div>
      <p class="hint">${ta.status === 'provisional' ? 'The total is provisional because at least one input it depends on is not verified. It will not be treated as final.' : 'All inputs of the total are verified.'}</p></div>
    <div class="summary-hero"><small>${ta.status === 'calculated' ? 'Total transaction amount' : 'Total transaction amount (provisional)'}</small><div class="big">${ta.value != null ? money(ta.value, cur) : '—'}</div><small>${tb.value != null ? nf(tb.value) + ' ' + esc(pl(t.item_unit)) : ''}${F.box_quantity.value != null ? ' · ' + nf(F.box_quantity.value) + ' ' + esc(pl(t.package_unit)) : ''}</small><div class="row mt"><a class="btn small" style="background:#fff" href="#/summary/${t.id}">Open verified summary</a></div></div></div>
    <div class="card mt" id="lab"><h2>Contradiction detection</h2><span class="tag sim">Limited rule-based detection</span>
      <p class="hint mt">This module looks for the same field (box quantity, bottles per box or price) mentioned twice and for explicit revision phrases such as "make it". It is not a general contradiction detector and can miss or misread unusual phrasing. When it is not sure it asks you.</p>
      <label for="labtext">Test sentence (not saved)</label><textarea id="labtext" style="min-height:80px">Deliver 25 boxes, 10 bottles in each box, at ₹50 per bottle. Actually, the price is ₹55 per bottle.</textarea>
      <div class="row mt"><button class="btn navy" id="labrun">Run detection</button><button class="btn" id="labmake">Create test transaction from this sentence</button></div><div id="labout" class="mt" aria-live="polite"></div></div>`;
    $$('[data-rev]').forEach(b => b.onclick = () => {
      const n = b.dataset.rev, tr = $(`[data-ar=${n}]`), cell = tr.firstElementChild;
      if (!tr.hidden) { tr.hidden = true; return; }
      cell.innerHTML = ''; cell.appendChild(fieldActions(t, n, nt => draw(nt))); tr.hidden = false;
    });
    conflicts.forEach(n => { const w = $(`[data-w=${n}]`); const a = fieldActions(t, n, nt => draw(nt)); w.appendChild(a); a.style.width = '100%'; });
    const lab = async make => {
      const text = $('#labtext').value;
      try {
        if (make) { const nt = await api('/api/transactions', { method: 'POST', json: { customer_name: 'Contradiction test', transcript: text } }); setCur(nt.id); refreshBadge(); toast('Test transaction created. Confirm a price in the Clarification Centre.'); location.hash = '#/clarify'; return; }
        const r = await api('/api/analyze', { method: 'POST', json: { transcript: text } });
        const f = r.fields;
        $('#labout').innerHTML = (r.warnings.length ? r.warnings.map(w => `<div class="alert warn"><b>${esc(w.message)}</b><br>Earlier price: ${money(w.earlier, 'INR')}. Later price: ${money(w.later, 'INR')}. Status: requires confirmation.</div>`).join('') : '<div class="alert ok">No conflict detected by the rules.</div>')
          + `<div class="scroll"><table><thead><tr><th>Field</th><th>Value</th><th>Status</th></tr></thead><tbody>${Object.values(f).map(x => `<tr><td>${esc(x.label)}</td><td>${x.value != null ? esc(x.value) : (x.earlier != null ? esc(x.earlier) + ' or ' + esc(x.later) : '—')}</td><td>${pill(x.status)}</td></tr>`).join('')}</tbody></table></div>`;
      } catch (e) { fail(e); }
    };
    $('#labrun').onclick = () => lab(false); $('#labmake').onclick = () => lab(true);
  };
  const id = await txnPicker(root, { title: 'Transaction Verification', sub: 'Review extracted fields, calculations and conflicts.', arg }, async i => draw(await api('/api/transactions/' + i)));
  if (id) draw(await api('/api/transactions/' + id));
}

async function viewGraph(root, arg) {
  let sel = 'total_amount';
  const draw = t => {
    setCur(t.id);
    $('#body').innerHTML = `<div class="card"><div class="row" style="justify-content:space-between"><div>${legend()}</div><span>${tpill(t.status)}</span></div></div>
    <div class="split mt"><div class="card" id="gbox" style="padding:12px" aria-label="Interactive dependency graph"></div><div class="card detail" id="nd" aria-live="polite"></div></div>
    <div class="card mt"><h2>Relationships</h2><div class="calc">${esc(t.fields.total_bottles.formula)}</div><div class="calc">${esc(t.fields.total_amount.formula)}</div><p class="hint">Select a node, then edit an extracted input to see its dependents recalculate. Uncertainty only flows along the arrows: an uncertain price makes the total provisional but leaves total ${esc(pl(t.item_unit))} calculated.</p></div>`;
    const show = n => {
      sel = n;
      $('#nd').innerHTML = nodeDetail(t, n);
      if (t.fields[n].kind === 'extracted') $('#nd').appendChild(fieldActions(t, n, nt => draw(nt)));
      else $('#nd').insertAdjacentHTML('beforeend', '<p class="hint mt">Calculated fields cannot be typed over. Change one of the inputs instead.</p>');
      $$('.nd', $('#gbox')).forEach(g => g.classList.toggle('sel', g.dataset.n === n));
    };
    mountGraph($('#gbox'), t, sel, show);
    show(sel);
  };
  const id = await txnPicker(root, { title: 'Dependency Graph', sub: 'How each field depends on the others.', arg }, async i => draw(await api('/api/transactions/' + i)));
  if (id) draw(await api('/api/transactions/' + id));
}

async function viewClarify(root) {
  const list = await api('/api/clarifications');
  const open = list.filter(c => c.status !== 'answered'), done = list.filter(c => c.status === 'answered');
  const card = c => {
    const price = c.field_name === 'price_per_bottle', fmt = v => v == null ? '—' : (price ? money(v, 'INR') : nf(v));
    const conflict = c.field_status === 'conflicting';
    return `<div class="qcard ${c.status === 'deferred' ? 'deferred' : ''}" data-c="${c.id}" data-t="${c.transaction_id}" data-f="${c.field_name}">
      <div class="row"><span class="tag">${esc(c.code)}</span>${c.status === 'deferred' ? pill('uncertain', 'Postponed') : pill('uncertain', 'Open')}</div>
      <div class="q mt">${esc(c.question)}</div><dl class="detail" style="display:grid;grid-template-columns:auto 1fr;gap:4px 14px;margin:0 0 12px">
      <dt class="muted">Reason</dt><dd style="margin:0">${esc(c.reason)}</dd><dt class="muted">Original value</dt><dd style="margin:0">${fmt(c.original)}</dd>
      <dt class="muted">Alternative value</dt><dd style="margin:0">${c.alternative != null ? fmt(c.alternative) : 'None detected'}</dd>
      <dt class="muted">Fields affected</dt><dd style="margin:0">${c.affects.length ? c.affects.map(esc).join(', ') : 'None'}</dd></dl>
      <label for="a${c.id}">Your answer</label><input id="a${c.id}" type="number" min="0" step="any" inputmode="decimal" value="${esc(c.original ?? '')}">
      <div class="row mt">${conflict ? `<button class="btn primary" data-v="${c.original}" data-a="confirm">Confirm ${esc(fmt(c.original))}</button><button class="btn primary" data-v="${c.alternative}" data-a="confirm">Confirm ${esc(fmt(c.alternative))}</button>` : (c.original != null ? `<button class="btn primary" data-v="${c.original}" data-a="confirm">Confirm</button>` : '')}
      <button class="btn navy" data-a="edit">Edit Value</button>${c.status === 'open' ? '<button class="btn" data-a="later">Ask Later</button>' : ''}</div></div>`;
  };
  root.innerHTML = `<div class="page-head"><div><h1>Clarification Centre</h1><p>Focused questions about unresolved inputs only. Calculated totals are never asked about.</p></div></div>
  <div class="alert info"><b>Research objective (not a proven result):</b> VERA tries to ask the question whose answer clears the most downstream uncertainty with few interactions. Whether this beats asking about every field is a hypothesis that needs testing.</div>
  ${open.length ? `<div class="grid g2">${open.map(card).join('')}</div>` : `<div class="card">${emptyState('No open questions', 'Every unresolved input has been answered. Create a transaction with an unclear price to see a clarification.', '<a class="btn primary" href="#/new">Create New Transaction</a>')}</div>`}
  ${done.length ? `<div class="card mt"><h2>Answered</h2><ul class="log">${done.slice(0, 15).map(c => `<li><b>${esc(c.code)}</b> · ${esc(c.question)} → ${c.corrected != null ? esc(c.corrected) : 'resolved'} · ${fmtDate(c.answered_at)} UTC</li>`).join('')}</ul></div>` : ''}`;
  $$('.qcard button', root).forEach(b => b.onclick = async () => {
    const q = b.closest('.qcard'), tid = q.dataset.t, f = q.dataset.f;
    try {
      b.disabled = true;
      if (b.dataset.a === 'later') { await api(`/api/transactions/${tid}/clarifications/${q.dataset.c}/defer`, { method: 'POST', json: {} }); toast('Postponed. The transaction stays provisional until answered.'); }
      else { await api(`/api/transactions/${tid}/fields/${f}`, { method: 'POST', json: { action: b.dataset.a, value: b.dataset.v !== undefined ? b.dataset.v : $('input', q).value } }); toast('Answer recorded. Dependent values were recalculated.'); }
      refreshBadge(); route();
    } catch (e) { b.disabled = false; fail(e); }
  });
}

async function viewHistory(root) {
  let filter = 'all', q = '';
  root.innerHTML = `<div class="page-head"><div><h1>Transaction History</h1><p>Search and filter every saved transaction.</p></div></div>
  <div class="card"><div class="row" style="margin-bottom:12px"><div style="flex:1 1 240px"><label for="q">Search customer, product or ID</label><input id="q" type="search" placeholder="Search…"></div></div>
  <div class="filters" role="group" aria-label="Status filter">${[['all', 'All Transactions'], ['verified', 'Verified'], ['needs_clarification', 'Needs Clarification'], ['draft', 'Draft'], ['provisional', 'Provisional']].map(([k, l]) => `<button class="chip" data-f="${k}" aria-pressed="${k === 'all'}">${l}</button>`).join('')}</div>
  <div class="scroll mt" id="tbl"></div></div>`;
  const load = async () => {
    const rows = await api(`/api/transactions?status=${filter}&q=${encodeURIComponent(q)}`);
    $('#tbl').innerHTML = rows.length ? `<table class="rtable"><thead><tr><th>ID</th><th>Customer</th><th>Date</th><th class="num">Amount</th><th>Status</th><th class="num">Clarifications</th></tr></thead><tbody>${rows.map(r => `<tr class="click" data-id="${r.id}" tabindex="0"><td data-label="ID" class="mono">${esc(r.code)}</td><td data-label="Customer">${esc(r.customer_name || '—')}</td><td data-label="Date">${esc(r.transaction_date)}</td><td data-label="Amount" class="num">${esc(money(r.total_amount, r.currency))}${r.amount_state === 'provisional' ? ' <span class="hint">(provisional)</span>' : ''}</td><td data-label="Status">${tpill(r.status)}</td><td data-label="Clarifications" class="num">${r.clarification_events}</td></tr>`).join('')}</tbody></table>` : emptyState('No matching transactions', filter === 'all' && !q ? 'Nothing has been created yet.' : 'Try a different search or filter.', '');
    $$('tr.click', root).forEach(tr => { const go = () => { setCur(tr.dataset.id); location.hash = '#/summary/' + tr.dataset.id; }; tr.onclick = go; tr.onkeydown = e => e.key === 'Enter' && go(); });
  };
  $$('.chip', root).forEach(c => c.onclick = () => { filter = c.dataset.f; $$('.chip', root).forEach(x => x.setAttribute('aria-pressed', x === c)); load(); });
  let tm; $('#q').oninput = e => { clearTimeout(tm); tm = setTimeout(() => { q = e.target.value.trim(); load(); }, 200); };
  await load();
}

async function viewSummary(root, arg) {
  const draw = t => {
    setCur(t.id);
    const F = t.fields, cur = t.currency, ta = F.total_amount, tb = F.total_bottles;
    const canVerify = t.unresolved.length === 0 && t.customer_name.trim();
    const banner = t.status === 'verified' ? '<div class="alert ok"><b>Verified.</b> All required fields are resolved and the transaction was saved.</div>'
      : `<div class="alert warn"><b>${t.status === 'provisional' ? 'Provisional' : t.status === 'needs_clarification' ? 'Needs clarification' : 'Draft'}: not verified.</b> ${t.unresolved.length ? 'Unresolved: ' + t.unresolved.map(n => esc(F[n].label)).join(', ') + '.' : !t.customer_name.trim() ? 'A customer name is required.' : 'All fields are resolved. Press Save Transaction to mark it verified.'}</div>`;
    const evs = t.events.filter(e => e.field_name && ['field_confirmed', 'field_corrected', 'marked_uncertain', 're_extracted', 'revision_detected', 'conflict_detected'].includes(e.event_type));
    root.innerHTML = `<div class="page-head"><div><h1>Transaction ${esc(t.code)}</h1><p>${esc(t.customer_name || 'No customer name')} · ${esc(t.transaction_date)}</p></div>
      <div class="row noprint"><button class="btn primary" id="save" ${t.saved && t.status === 'verified' ? 'disabled' : ''}>Save Transaction</button><button class="btn" id="edit">Edit Transaction</button><button class="btn" id="print">Print Summary</button><a class="btn" href="/api/transactions/${t.id}/export.csv">Export CSV</a><button class="btn danger" id="del">Delete</button></div></div>
    ${banner}
    <div class="grid g2"><div class="summary-hero"><small>${ta.status === 'calculated' ? 'Total transaction amount' : 'Total transaction amount (provisional)'}</small><div class="big">${ta.value != null ? money(ta.value, cur) : (ta.options.length ? ta.options.map(o => money(o.value, cur)).join(' or ') : '—')}</div><div class="mt">${tpill(t.status)}</div></div>
    <div class="card"><h2>Customer and product</h2><div class="detail"><dl><dt>Customer</dt><dd>${esc(t.customer_name || '—')}</dd><dt>Product</dt><dd>${esc(t.product_name || '—')}</dd><dt>Final quantity</dt><dd>${esc(fieldValue(F.box_quantity, cur, t))}</dd><dt>Per ${esc(t.package_unit)}</dt><dd>${esc(fieldValue(F.bottles_per_box, cur, t))}</dd><dt>Unit price</dt><dd>${esc(fieldValue(F.price_per_bottle, cur, t))}</dd><dt>Total quantity</dt><dd>${esc(fieldValue(tb, cur, t))}</dd><dt>Delivery</dt><dd>${esc(t.delivery_date || 'No date')}${t.instructions ? '<br>' + esc(t.instructions) : ''}</dd><dt>Verification</dt><dd>${tpill(t.status)}</dd></dl></div></div></div>
    <div class="card mt"><h2>Field values</h2><div class="scroll"><table class="rtable"><thead><tr><th>Field</th><th>Type</th><th class="num">Original</th><th class="num">Revised</th><th class="num">Correction</th><th class="num">Final</th><th>Status</th></tr></thead><tbody>${Object.values(F).map(f => `<tr><td data-label="Field">${esc(f.label)}</td><td data-label="Type">${f.kind === 'calculated' ? 'Calculated' : 'Extracted'}</td><td data-label="Original" class="num">${nf(f.extracted_value)}</td><td data-label="Revised" class="num">${nf(f.revised_value)}</td><td data-label="Correction" class="num">${nf(f.corrected_value)}</td><td data-label="Final" class="num"><b>${f.kind === 'calculated' && f.value == null ? '—' : f.name.includes('price') || f.name === 'total_amount' ? money(f.value, cur) : nf(f.value)}</b></td><td data-label="Status">${pill(f.status)}</td></tr>`).join('')}</tbody></table></div></div>
    <div class="grid g2 mt"><div class="card"><h2>Clarification history</h2>${t.clarifications.length ? `<ul class="log">${t.clarifications.map(c => `<li><b>${esc(c.question)}</b><br>${esc(c.status === 'answered' ? 'Answered' : c.status === 'deferred' ? 'Postponed' : 'Open')}${c.answer ? ' with ' + esc(c.answer) : ''} · ${fmtDate(c.created_at)} UTC</li>`).join('')}</ul>` : '<p class="muted">No clarification was needed.</p>'}</div>
    <div class="card"><h2>Field correction history</h2>${evs.length ? `<ul class="log">${evs.map(e => `<li><b>${esc(EVL[e.event_type])}</b> · ${esc(e.label)}${e.previous_value != null || e.confirmed_value != null ? '<br>' + esc(e.previous_value ?? '—') + ' → ' + esc(e.confirmed_value ?? '—') : ''} · ${fmtDate(e.timestamp)} UTC</li>`).join('')}</ul>` : '<p class="muted">No corrections.</p>'}</div></div>
    <div class="card mt"><h2>Transcript and recordings</h2><div class="quote">${esc(t.transcript || 'No transcript.')}</div>${t.recordings.map(r => `<audio controls preload="none" class="noprint" src="/api/recordings/${r.id}/file"></audio>`).join('')}</div>
    <div class="card mt"><h2>Full event log</h2><ul class="log">${t.events.slice().reverse().map(e => `<li><b>${esc(EVL[e.event_type] || e.event_type)}</b>${e.label ? ' · ' + esc(e.label) : ''} · ${fmtDate(e.timestamp)} UTC${e.detail ? '<br>' + esc(e.detail) : ''}</li>`).join('')}</ul></div>`;
    $('#save').onclick = async () => { try { const nt = await api(`/api/transactions/${t.id}/save`, { method: 'POST', json: {} }); toast(nt.status === 'verified' ? 'Saved and verified.' : 'Saved as ' + TSTAT[nt.status].toLowerCase() + '. It is not verified yet.'); refreshBadge(); draw(nt); } catch (e) { fail(e); } };
    $('#edit').onclick = async () => { try { if (t.saved) await api(`/api/transactions/${t.id}/reopen`, { method: 'POST', json: {} }); location.hash = '#/verify/' + t.id; } catch (e) { fail(e); } };
    $('#print').onclick = () => window.print();
    $('#del').onclick = async () => { if (await confirmDialog('Delete transaction?', `This permanently deletes ${t.code}, its audio and its history.`, 'Delete', true)) { try { await api('/api/transactions/' + t.id, { method: 'DELETE' }); toast('Deleted.'); refreshBadge(); location.hash = '#/history'; } catch (e) { fail(e); } } };
  };
  let id = +arg || getCur();
  if (!id) { const l = await api('/api/transactions'); id = l[0] && l[0].id; }
  if (!id) { root.innerHTML = `<div class="card">${emptyState('No transaction selected', 'Create one first.', '<a class="btn primary" href="#/new">Create New Transaction</a>')}</div>`; return; }
  try { draw(await api('/api/transactions/' + id)); } catch (e) { root.innerHTML = `<div class="card">${emptyState('Transaction not found', e.message, '<a class="btn primary" href="#/history">Go to history</a>')}</div>`; }
}

async function viewReports(root) {
  const a = await api('/api/analytics');
  const cards = [['Transactions', a.total], ['Verified', a.verified], ['Unresolved', a.unresolved], ['Clarification questions', a.clarification_questions], ['Corrected fields', a.corrected_fields], ['Avg questions per transaction', a.avg_questions == null ? '—' : a.avg_questions]];
  root.innerHTML = `<div class="page-head"><div><h1>Reports and Analytics</h1><p>Calculated from the records stored in this prototype. These are counts, not accuracy or performance claims.</p></div></div>
  <div class="grid g3">${cards.map(c => `<div class="card stat"><span class="n">${c[1]}</span><span class="l">${c[0]}</span></div>`).join('')}</div>
  ${a.total === 0 ? `<div class="card mt">${emptyState('No data to chart', 'Charts appear once transactions exist.', '<a class="btn primary" href="#/new">Create New Transaction</a>')}</div>` : `<div class="grid g2 mt"><div class="card"><h2>Transactions by status</h2><div class="chartbox"><canvas id="c1" aria-label="Transactions by status"></canvas></div></div>
  <div class="card"><h2>Verification events</h2><div class="chartbox"><canvas id="c2" aria-label="Events by type"></canvas></div></div>
  <div class="card"><h2>Clarification questions per transaction</h2><div class="chartbox"><canvas id="c3" aria-label="Questions per transaction"></canvas></div></div></div>
  <p class="hint mt">This prototype does not measure extraction accuracy or error-detection rates. Those need a labelled test set (see the README).</p>`}`;
  if (a.total) {
    const c = chartColors(), keys = Object.keys(a.status_counts);
    charts.push(new Chart($('#c1'), { type: 'doughnut', data: { labels: keys.map(k => TSTAT[k]), datasets: [{ data: keys.map(k => a.status_counts[k]), backgroundColor: keys.map(k => c[k]) }] }, options: { maintainAspectRatio: false, plugins: { legend: { position: 'bottom' } } } }));
    const ek = Object.keys(a.event_counts).filter(k => !['created', 'extracted', 'audio_attached'].includes(k));
    charts.push(new Chart($('#c2'), { type: 'bar', data: { labels: ek.map(k => EVL[k] || k), datasets: [{ label: 'Events', data: ek.map(k => a.event_counts[k]), backgroundColor: '#0B8F84' }] }, options: { maintainAspectRatio: false, indexAxis: 'y', plugins: { legend: { display: false } }, scales: { x: { ticks: { precision: 0 } } } } }));
    charts.push(new Chart($('#c3'), { type: 'bar', data: { labels: a.per_transaction.map(p => p.code), datasets: [{ label: 'Questions', data: a.per_transaction.map(p => p.questions), backgroundColor: '#12335F' }] }, options: { maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { y: { beginAtZero: true, ticks: { precision: 0 } } } } }));
  }
}

async function viewSettings(root) {
  const me = await api('/api/me');
  let cur = 'INR'; try { cur = localStorage.getItem('vera.currency') || 'INR'; } catch (e) { /* ignore */ }
  root.innerHTML = `<div class="page-head"><div><h1>Settings</h1><p>Preferences, speech engine and demo data.</p></div></div>
  <div class="grid g2"><div class="card"><h2>Profile</h2><p><b>${esc(me.name)}</b><br>${esc(me.email)}</p><p class="hint">Demo account. This prototype has no passwords or sign-in; the server creates a demo session automatically. Audio files are only served to this session.</p></div>
  <div class="card"><h2>Default currency</h2><label for="cur">Used for new transactions</label><select id="cur">${cfg.currencies.map(c => `<option ${c === cur ? 'selected' : ''}>${c}</option>`).join('')}</select></div>
  <div class="card"><h2>Speech recognition</h2><p>${cfg.stt.available ? '<span class="tag real">Vosk configured</span>' : '<span class="tag sim">Not configured</span>'}</p><p class="hint">${cfg.stt.available ? 'Recorded or uploaded audio can be transcribed on the Audio Recording page.' : esc(cfg.stt.reason) + ' Manual transcripts still work. See the README to enable Vosk.'}</p></div>
  <div class="card"><h2>Demo data</h2><p class="hint">Adds the three example transactions: the 25-box order, the uncertain price and the ₹50 / ₹55 conflict.</p><button class="btn navy" id="demo">Load demo examples</button></div>
  <div class="card"><h2>Delete all data</h2><p class="hint">Permanently removes every transaction, recording and history entry.</p><button class="btn danger" id="wipe">Delete all data…</button></div></div>`;
  $('#cur').onchange = e => { try { localStorage.setItem('vera.currency', e.target.value); } catch (x) { /* ignore */ } toast('Default currency saved.'); };
  $('#demo').onclick = async () => { try { await api('/api/demo/load', { method: 'POST', json: { scenario: 'all' } }); toast('Three demo transactions added.'); refreshBadge(); } catch (e) { fail(e); } };
  $('#wipe').onclick = () => {
    const d = dialog(`<h3>Delete all data?</h3><p>This cannot be undone. Type <b>DELETE</b> to confirm.</p><label for="cf">Confirmation</label><input id="cf" autocomplete="off"><div class="row mt" style="justify-content:flex-end"><button class="btn" id="n">Cancel</button><button class="btn danger" id="y">Delete everything</button></div>`);
    $('#n', d).onclick = () => d.close();
    $('#y', d).onclick = async () => { try { await api('/api/data', { method: 'DELETE', json: { confirm: $('#cf', d).value } }); d.close(); toast('All data deleted.'); refreshBadge(); } catch (e) { fail(e); } };
  };
}

function viewAbout(root) {
  root.innerHTML = `<div class="page-head"><div><h1>About VERA</h1><p>Speak. Verify. Confirm. Transact.</p></div></div>
  <div class="card"><p>VERA 2.0 is a <b>proposed</b> dependency-aware voice transaction verification system. This application is an early prototype built to demonstrate the idea. It is not a granted patent, and its proposed technical contribution has not been shown to be new or better than existing systems.</p>
  <h2>Research direction</h2><ul><li><b>Relationships between transaction fields.</b> Totals depend on quantities, pack sizes and prices.</li><li><b>Propagation of uncertainty.</b> If an input is doubtful, only the calculations that depend on it become provisional.</li><li><b>Targeted clarification questions.</b> Ask about the unresolved input, not about every field. Whether this reduces effort is a hypothesis to test.</li><li><b>Traceable field-level evidence.</b> Each field links back to the transcript sentence it came from.</li><li><b>Correction history.</b> Original values, corrections and confirmations are stored, never overwritten.</li></ul>
  <h2>Possible business uses</h2><p>Retail shops, wholesale businesses, distributors, warehouses and service companies that take orders by voice.</p>
  <h2>What this prototype does and does not do</h2><ul><li>Extraction uses transparent regular-expression rules. It handles simple English phrasing and will miss or misread many sentences.</li><li>Contradiction detection is limited and rule-based. When unsure it asks you.</li><li>Speech recognition runs only if Vosk is configured. Otherwise you type the transcript, and the app says so.</li><li>No accuracy figures are shown because none have been measured.</li></ul></div>`;
}

/* ---------- router ---------- */
const ROUTES = { dashboard: viewDashboard, new: viewNew, audio: viewAudio, verify: viewVerify, graph: viewGraph, clarify: viewClarify, history: viewHistory, summary: viewSummary, reports: viewReports, settings: viewSettings, about: viewAbout };
async function route() {
  killCharts();
  const [name, arg] = location.hash.replace(/^#\/?/, '').split('/');
  const key = ROUTES[name] ? name : 'dashboard';
  $$('#nav a').forEach(a => a.classList.toggle('on', a.dataset.r === key || (key === 'summary' && a.dataset.r === 'history')));
  closeNav();
  const root = $('#view');
  try { await ROUTES[key](root, arg); } catch (e) { root.innerHTML = `<div class="card">${emptyState('Something went wrong', e.message, '<a class="btn primary" href="#/dashboard">Back to dashboard</a>')}</div>`; }
  window.scrollTo(0, 0);
}
async function refreshBadge() {
  try {
    const l = await api('/api/clarifications'), n = l.filter(c => c.status !== 'answered').length, b = $('#clBadge');
    b.textContent = n; b.hidden = n === 0;
  } catch (e) { /* badge is optional */ }
}
function closeNav() { $('#side').classList.remove('open'); $('#scrim').hidden = true; $('#menuBtn').setAttribute('aria-expanded', 'false'); }
$('#menuBtn').onclick = () => { const o = $('#side').classList.toggle('open'); $('#scrim').hidden = !o; $('#menuBtn').setAttribute('aria-expanded', String(o)); };
$('#scrim').onclick = closeNav;
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeNav(); });
window.addEventListener('hashchange', route);
(async () => { try { cfg = await api('/api/config'); } catch (e) { /* use defaults */ } refreshBadge(); route(); })();
