(() => {
'use strict';
const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmtDate = t => t ? new Date(t).toLocaleString('en-PH', {timeZone: 'Asia/Manila', dateStyle: 'medium', timeStyle: 'short'}) : '—';
let TOKEN = sessionStorage.getItem('bg_token'), ME = null;
const A = {routes: [], stops: [], dests: []};
const F = {page: 1, route: '', q: ''}, L_ = {page: 1, q: ''};
let toastTimer, pickMapObj = null;

class ApiError extends Error { constructor(status, data) { super(msgOf(data, status)); this.status = status; this.data = data; } }
function msgOf(d, status) {
  if (d && d.detail) return String(d.detail);
  if (d && typeof d === 'object') {
    const out = [];
    for (const [k, v] of Object.entries(d)) out.push((k === 'non_field_errors' ? '' : k.replace(/_/g, ' ') + ': ') + [].concat(v).join(' '));
    if (out.length) return out.join(' · ');
  }
  return status === 429 ? 'Too many attempts. Please wait a minute.' : 'Request failed (' + status + ').';
}
async function api(path, {method = 'GET', body} = {}) {
  const headers = {'Content-Type': 'application/json'};
  if (TOKEN) headers.Authorization = 'Token ' + TOKEN;
  let r;
  try { r = await fetch('/api' + path, {method, headers, body: body === undefined ? undefined : JSON.stringify(body)}); }
  catch { throw new ApiError(0, {detail: 'Cannot reach the server. Check your connection.'}); }
  let data = null; try { data = await r.json(); } catch { /* 204 */ }
  if (r.status === 401 && path !== '/auth/login/') { signOut('Your session expired. Please sign in again.'); throw new ApiError(401, {detail: 'Session expired.'}); }
  if (!r.ok) throw new ApiError(r.status, data);
  return data;
}
function toast(s) { const t = $('#toast'); t.textContent = s; t.classList.add('show'); clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove('show'), 3200); }
const fail = e => toast(e.message || 'Something went wrong.');

// ---------------------------------------------------------------- navigation
const TITLES = {dashboard: 'Admin Overview', routes: 'Route Management', stops: 'Stops & Terminals', fares: 'Fare Matrix', destinations: 'Destinations', tools: 'Routing & Accuracy', audit: 'Audit Log', staff: 'Staff Accounts'};
function view(n) {
  if (n === 'staff' && !(ME && ME.is_admin)) n = 'dashboard';
  $$('.view').forEach(x => x.classList.remove('active-view'));
  $('#view-' + n).classList.add('active-view');
  $$('.nav-link').forEach(x => x.classList.toggle('active', x.dataset.view === n));
  $('#crumb').textContent = TITLES[n]; $('#sidebar').classList.remove('open');
  if (n === 'fares') loadFares(); if (n === 'audit') loadAudit(); if (n === 'staff') loadStaff(); if (n === 'tools') loadGraphInfo(); if (n === 'dashboard') loadOverview();
}
$$('.nav-link').forEach(b => b.onclick = () => view(b.dataset.view));
$$('[data-goto]').forEach(b => b.onclick = () => view(b.dataset.goto));
$('#menu').onclick = () => $('#sidebar').classList.toggle('open');

// ---------------------------------------------------------------- auth
function signOut(msg) {
  TOKEN = null; ME = null; sessionStorage.removeItem('bg_token');
  closeModal(); $('#login').classList.remove('hidden');
  const e = $('#loginErr'); if (msg) { e.textContent = msg; e.classList.remove('hidden'); } else e.classList.add('hidden');
}
$('#logout').onclick = async () => { try { await api('/auth/logout/', {method: 'POST'}); } catch { /* ignore */ } signOut(); };
$('#loginForm').onsubmit = async ev => {
  ev.preventDefault();
  const btn = $('#loginBtn'), err = $('#loginErr'); btn.disabled = true; err.classList.add('hidden');
  try {
    const r = await api('/auth/login/', {method: 'POST', body: {username: $('#lu').value, password: $('#lp').value}});
    TOKEN = r.token; sessionStorage.setItem('bg_token', TOKEN); $('#lp').value = '';
    await start(r.user);
  } catch (e) { err.textContent = e.message; err.classList.remove('hidden'); }
  finally { btn.disabled = false; }
};
async function start(user) {
  ME = user || await api('/auth/me/');
  $('#login').classList.add('hidden');
  $('#avatar').textContent = ME.username[0].toUpperCase(); $('#whoName').textContent = ME.username; $('#whoRole').textContent = ME.role_label;
  $$('.adminOnly').forEach(x => x.classList.toggle('hidden', !ME.is_admin));
  $$('.editOnly').forEach(x => x.classList.toggle('hidden', !ME.can_edit));
  $('#roBanner').classList.toggle('hidden', ME.can_edit);
  await refreshAll(); view('dashboard');
}

// ---------------------------------------------------------------- modal helpers
function closeModal() { if (pickMapObj) { pickMapObj.remove(); pickMapObj = null; } $('#modalRoot').innerHTML = ''; document.removeEventListener('keydown', escClose); }
function escClose(e) { if (e.key === 'Escape') closeModal(); }
function modal(html) {
  closeModal();
  $('#modalRoot').innerHTML = '<div class="modal-bg"><div class="modal" role="dialog" aria-modal="true">' + html + '</div></div>';
  $('.modal-bg').addEventListener('mousedown', e => { if (e.target.classList.contains('modal-bg')) closeModal(); });
  document.addEventListener('keydown', escClose);
  return $('.modal');
}
function fieldHtml(f, v) {
  const id = 'f_' + f.k, cls = f.span2 ? ' class="span2"' : '';
  let inner;
  if (f.type === 'checkbox') return '<label class="check' + (f.span2 ? ' span2' : '') + '"><input type="checkbox" id="' + id + '"' + (v ? ' checked' : '') + '> ' + esc(f.label) + '</label>';
  if (f.type === 'select') inner = '<select id="' + id + '">' + (f.blank ? '<option value="">' + esc(f.blank) + '</option>' : '') + f.opts.map(o => '<option value="' + esc(o[0]) + '"' + (String(o[0]) === String(v) ? ' selected' : '') + '>' + esc(o[1]) + '</option>').join('') + '</select>';
  else inner = '<input id="' + id + '" type="' + (f.type || 'text') + '" value="' + esc(v ?? '') + '"' + (f.step ? ' step="' + f.step + '"' : '') + (f.max ? ' maxlength="' + f.max + '"' : '') + (f.type === 'password' ? ' autocomplete="new-password"' : '') + (f.req ? ' required' : '') + '>';
  return '<div' + cls + '><label for="' + id + '">' + esc(f.label) + '</label>' + inner + '<div class="field-err" id="e_' + f.k + '"></div></div>';
}
function openForm({title, sub, fields, values = {}, onSubmit, submitLabel = 'Save', pickMap, after}) {
  const m = modal('<h2>' + esc(title) + '</h2><p class="muted-note" style="font-size:11px;margin:0 0 6px">' + esc(sub || '') + '</p><form class="form-grid" id="theForm" novalidate>' +
    fields.map(f => fieldHtml(f, values[f.k])).join('') +
    (pickMap ? '<div class="span2"><label>LOCATION — click the map to set coordinates</label><div id="pickMap"></div></div>' : '') +
    '<div class="span2" id="slot"></div><div class="span2 banner-err hidden" id="formErr" role="alert"></div><div class="span2 modal-actions"><button type="button" class="ghost-btn" id="cancelBtn">Cancel</button><button class="primary-btn" id="saveBtn" type="submit">' + esc(submitLabel) + '</button></div></form>');
  $('#cancelBtn').onclick = closeModal;
  if (pickMap) initPickMap(values);
  if (after) after(m);
  $('#theForm').onsubmit = async ev => {
    ev.preventDefault();
    const out = {};
    fields.forEach(f => {
      const el = $('#f_' + f.k); let v;
      if (f.type === 'checkbox') v = el.checked;
      else { v = el.value; if (f.type === 'number') v = v === '' ? null : Number(v); else if (f.num) v = v === '' ? null : Number(v); else if (f.type === 'date') v = v || null; else if (f.optional && v === '') v = undefined; }
      if (v !== undefined) out[f.k] = v;
    });
    $$('.field-err').forEach(x => x.textContent = ''); $('#formErr').classList.add('hidden');
    const btn = $('#saveBtn'); btn.disabled = true;
    try { await onSubmit(out); closeModal(); }
    catch (e) {
      const d = e.data; let shown = false;
      if (d && typeof d === 'object' && !d.detail) Object.entries(d).forEach(([k, v]) => { const t = $('#e_' + k); if (t) { t.textContent = [].concat(v).join(' '); shown = true; } });
      if (!shown) { const fe = $('#formErr'); fe.textContent = e.message; fe.classList.remove('hidden'); }
    } finally { const b = $('#saveBtn'); if (b) b.disabled = false; }
  };
}
function initPickMap(v) {
  if (pickMapObj) { pickMapObj.remove(); pickMapObj = null; }
  const lat = parseFloat(v.latitude) || 8.9475, lng = parseFloat(v.longitude) || 125.5406;
  pickMapObj = L.map('pickMap').setView([lat, lng], v.latitude ? 15 : 12);

  L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}', {
    maxZoom: 19,
    attribution: 'Tiles &copy; Esri'
  }).addTo(pickMapObj);

  let mk = v.latitude ? L.marker([lat, lng]).addTo(pickMapObj) : null;
  const put = (a, b) => { if (!isFinite(a) || !isFinite(b)) return; if (mk) mk.setLatLng([a, b]); else mk = L.marker([a, b]).addTo(pickMapObj); };
  pickMapObj.on('click', e => { $('#f_latitude').value = e.latlng.lat.toFixed(6); $('#f_longitude').value = e.latlng.lng.toFixed(6); put(e.latlng.lat, e.latlng.lng); });
  ['#f_latitude', '#f_longitude'].forEach(s => $(s).addEventListener('change', () => { const a = parseFloat($('#f_latitude').value), b = parseFloat($('#f_longitude').value); put(a, b); if (isFinite(a) && isFinite(b)) pickMapObj.panTo([a, b]); }));
  requestAnimationFrame(() => pickMapObj && pickMapObj.invalidateSize());
  setTimeout(() => pickMapObj && pickMapObj.invalidateSize(), 200);
}

const tags = o => (o.is_active === false ? '<span class="tag off">Archived</span>' : '') + (o.is_verified ? '<span class="tag ok">Verified</span>' : '<span class="tag warn">Unverified</span>');
const canEdit = () => ME && ME.can_edit;
const emptyRow = (n, t) => '<tr><td colspan="' + n + '" style="text-align:center;padding:22px;color:#93a0af">' + esc(t) + '</td></tr>';
async function del(url, label) {
  if (!confirm('Delete ' + label + '? This cannot be undone.')) return;
  try { await api(url, {method: 'DELETE'}); toast('Deleted.'); await refreshAll(); } catch (e) { fail(e); }
}

// ---------------------------------------------------------------- data loading
async function refreshAll() {
  try {
    const [r, s, d] = await Promise.all([api('/admin/routes/'), api('/admin/stops/'), api('/admin/destinations/')]);
    A.routes = r; A.stops = s; A.dests = d;
  } catch (e) { if (e.status !== 401) fail(e); return; }
  renderRoutes(); renderStops(); renderDests(); fillRouteFilter();
  const active = ($('.view.active-view') || {}).id;
  if (active === 'view-dashboard') loadOverview(); if (active === 'view-fares') loadFares(); if (active === 'view-audit') loadAudit();
}
async function loadOverview() {
  try {
    const o = await api('/admin/overview/'), u = o.unverified, nu = u.routes + u.stops + u.fares + u.destinations;
    const k = (t, v, s) => '<article class="admin-kpi"><small>' + t + '</small><strong>' + v + '</strong><span>' + s + '</span></article>';
    $('#kpis').innerHTML = k('ACTIVE ROUTES', o.routes, o.routes_archived + ' archived') + k('STOP RECORDS', o.stops, 'Boarding points') + k('FARE RECORDS', o.fares, 'Matrix entries') + k('DESTINATIONS', o.destinations, 'Directory entries');
    $('#unverified').innerHTML = nu ? '<strong>' + nu + ' unverified record(s)</strong> — routes ' + u.routes + ', stops ' + u.stops + ', fares ' + u.fares + ', destinations ' + u.destinations + '. Commuters see a “sample data” warning until all records are marked verified.' : '<strong>All records are marked verified.</strong>';
    $('#recent').innerHTML = o.recent.map(a => '<div class="activity-item"><b>' + esc(a.action_type) + ' · ' + esc(a.target_entity) + '</b>' + esc(a.detail) + ' — ' + esc(a.staff_username || 'system') + ', ' + esc(fmtDate(a.action_timestamp)) + '</div>').join('') || '<p class="muted-note">No activity yet.</p>';
  } catch (e) { if (e.status !== 401) fail(e); }
}

// ---------------------------------------------------------------- routes
function renderRoutes() {
  $('#routeRows').innerHTML = A.routes.map(r => '<tr><td><strong style="color:' + esc(r.line_color_hex) + '">' + esc(r.route_code) + '</strong></td><td>' + esc(r.route_name) + '</td><td>' + r.avg_speed_kmh + ' km/h</td><td>' + r.stop_count + '</td><td>' + tags(r) + '</td><td>' +
    (canEdit() ? '<button class="edit-btn" data-act="edit" data-id="' + r.route_id + '">Edit</button><button class="edit-btn" data-act="stops" data-id="' + r.route_id + '">Stops</button><button class="edit-btn" data-act="arch" data-id="' + r.route_id + '">' + (r.is_active ? 'Archive' : 'Restore') + '</button><button class="danger-btn" data-act="del" data-id="' + r.route_id + '">Delete</button>' : '—') + '</td></tr>').join('') || emptyRow(6, 'No routes yet.');
  $$('#routeRows [data-act]').forEach(b => b.onclick = () => routeAction(b.dataset.act, A.routes.find(r => r.route_id === +b.dataset.id)));
}
const routeFields = [
  {k: 'route_code', label: 'ROUTE CODE', req: true, max: 20}, {k: 'route_name', label: 'ROUTE NAME', req: true, max: 120},
  {k: 'operator', label: 'OPERATOR', max: 60}, {k: 'avg_speed_kmh', label: 'AVERAGE SPEED (KM/H)', type: 'number', step: 'any', req: true},
  {k: 'line_color_hex', label: 'MAP COLOR', type: 'color'}, {k: 'is_active', label: 'Active (visible to commuters)', type: 'checkbox'}, {k: 'is_verified', label: 'Data verified by DATSCO', type: 'checkbox', span2: true}];
function routeAction(act, r) {
  if (!r) return;
  if (act === 'edit') openForm({title: 'Edit route', fields: routeFields, values: r, onSubmit: async v => { await api('/admin/routes/' + r.route_id + '/', {method: 'PATCH', body: v}); toast('Route saved.'); await refreshAll(); }});
  if (act === 'arch') api('/admin/routes/' + r.route_id + '/', {method: 'PATCH', body: {is_active: !r.is_active}}).then(() => { toast(r.is_active ? 'Route archived.' : 'Route restored.'); return refreshAll(); }).catch(fail);
  if (act === 'del') del('/admin/routes/' + r.route_id + '/', r.route_code);
  if (act === 'stops') editStops(r);
}
$('#addRoute').onclick = () => openForm({title: 'Add route', sub: 'Add the stop sequence afterwards using “Stops”.', fields: routeFields, values: {operator: 'DATSCO', avg_speed_kmh: 20, line_color_hex: '#2864d8', is_active: true},
  onSubmit: async v => { await api('/admin/routes/', {method: 'POST', body: v}); toast('Route created. Now add its stops.'); await refreshAll(); }});
async function editStops(r) {
  let rows;
  try { rows = (await api('/admin/routes/' + r.route_id + '/stops/')).map(s => ({stop_id: s.stop_id, direction: s.direction})); } catch (e) { fail(e); return; }
  const stopOpts = A.stops.map(s => '<option value="' + s.stop_id + '">' + esc(s.stop_name) + '</option>').join('');
  const m = modal('<h2>Stops for ' + esc(r.route_code) + '</h2><p class="muted-note" style="font-size:11px;line-height:1.6">List stops in travel order. Direction: <b>Both</b> = served both ways; <b>Outbound</b> = only in list order; <b>Inbound</b> = only in reverse order.</p><div id="seq"></div><div class="row-actions"><button class="chip-btn" id="addRow" type="button">＋ Add stop</button></div><div class="banner-err hidden" id="formErr"></div><div class="modal-actions"><button class="ghost-btn" id="cancelBtn" type="button">Cancel</button><button class="primary-btn" id="saveBtn" type="button">Save stop sequence</button></div>');
  const draw = () => {
    $('#seq').innerHTML = rows.map((x, i) => '<div class="seq-row"><span>' + (i + 1) + '</span><select data-i="' + i + '" data-k="stop_id">' + stopOpts.replace('value="' + x.stop_id + '"', 'value="' + x.stop_id + '" selected') + '</select><select data-i="' + i + '" data-k="direction">' + ['Both', 'Outbound', 'Inbound'].map(d => '<option' + (d === x.direction ? ' selected' : '') + '>' + d + '</option>').join('') + '</select><span><button class="mini-btn" data-m="up" data-i="' + i + '" type="button" aria-label="Move up">↑</button> <button class="mini-btn" data-m="dn" data-i="' + i + '" type="button" aria-label="Move down">↓</button> <button class="mini-btn" data-m="rm" data-i="' + i + '" type="button" aria-label="Remove">✕</button></span></div>').join('') || '<p class="muted-note">No stops yet.</p>';
    $$('#seq select').forEach(s => s.onchange = () => { rows[+s.dataset.i][s.dataset.k] = s.dataset.k === 'stop_id' ? +s.value : s.value; });
    $$('#seq [data-m]').forEach(b => b.onclick = () => { const i = +b.dataset.i, k = b.dataset.m; if (k === 'rm') rows.splice(i, 1); else { const j = k === 'up' ? i - 1 : i + 1; if (j >= 0 && j < rows.length) [rows[i], rows[j]] = [rows[j], rows[i]]; } draw(); });
  };
  draw();
  $('#addRow').onclick = () => { if (!A.stops.length) { toast('Create stops first.'); return; } rows.push({stop_id: A.stops[0].stop_id, direction: 'Both'}); draw(); };
  $('#cancelBtn').onclick = closeModal;
  $('#saveBtn').onclick = async () => {
    const b = $('#saveBtn'); b.disabled = true;
    try { await api('/admin/routes/' + r.route_id + '/stops/', {method: 'PUT', body: {stops: rows}}); closeModal(); toast('Stop sequence saved.'); await refreshAll(); }
    catch (e) { const fe = $('#formErr'); fe.textContent = e.message; fe.classList.remove('hidden'); b.disabled = false; }
  };
  return m;
}

// ---------------------------------------------------------------- stops
let stopTimer;
$('#stopQ').oninput = () => { clearTimeout(stopTimer); stopTimer = setTimeout(renderStops, 150); };
function renderStops() {
  const q = $('#stopQ').value.trim().toLowerCase();
  const list = A.stops.filter(s => !q || (s.stop_name + ' ' + s.barangay).toLowerCase().includes(q));
  $('#stopRows').innerHTML = list.map(s => '<tr><td>' + s.stop_id + '</td><td><strong>' + esc(s.stop_name) + '</strong></td><td>' + esc(s.stop_type) + '</td><td>' + s.latitude.toFixed(5) + ', ' + s.longitude.toFixed(5) + '</td><td>' + tags(s) + '</td><td>' +
    (canEdit() ? '<button class="edit-btn" data-act="edit" data-id="' + s.stop_id + '">Edit</button><button class="danger-btn" data-act="del" data-id="' + s.stop_id + '">Delete</button>' : '—') + '</td></tr>').join('') || emptyRow(6, 'No stops found.');
  $$('#stopRows [data-act]').forEach(b => b.onclick = () => {
    const s = A.stops.find(x => x.stop_id === +b.dataset.id);
    if (b.dataset.act === 'del') del('/admin/stops/' + s.stop_id + '/', s.stop_name);
    else openForm({title: 'Edit stop', fields: stopFields, values: s, pickMap: true, onSubmit: async v => { await api('/admin/stops/' + s.stop_id + '/', {method: 'PATCH', body: v}); toast('Stop saved.'); await refreshAll(); }});
  });
}
const stopFields = [{k: 'stop_name', label: 'STOP NAME', req: true, max: 120, span2: true}, {k: 'stop_type', label: 'TYPE', type: 'select', opts: [['Stop', 'Stop'], ['Terminal', 'Terminal'], ['Transfer Point', 'Transfer Point']]},
  {k: 'barangay', label: 'BARANGAY', max: 80}, {k: 'latitude', label: 'LATITUDE', type: 'number', step: 'any', req: true}, {k: 'longitude', label: 'LONGITUDE', type: 'number', step: 'any', req: true},
  {k: 'is_verified', label: 'Location verified', type: 'checkbox', span2: true}];
$('#addStop').onclick = () => openForm({title: 'Add stop', fields: stopFields, values: {stop_type: 'Stop'}, pickMap: true, onSubmit: async v => { await api('/admin/stops/', {method: 'POST', body: v}); toast('Stop created.'); await refreshAll(); }});

// ---------------------------------------------------------------- destinations
const stopOptions = () => A.stops.map(s => [s.stop_id, s.stop_name]);
const destFields = () => [{k: 'destination_name', label: 'DESTINATION NAME', req: true, max: 120, span2: true},
  {k: 'category', label: 'CATEGORY', type: 'select', opts: ['Barangay', 'Terminal', 'Market', 'School', 'POI'].map(c => [c, c])}, {k: 'municipality_city', label: 'CITY / MUNICIPALITY', max: 80},
  {k: 'nearest_stop', label: 'NEAREST BOARDING POINT', type: 'select', num: true, opts: stopOptions(), span2: true},
  {k: 'latitude', label: 'LATITUDE', type: 'number', step: 'any', req: true}, {k: 'longitude', label: 'LONGITUDE', type: 'number', step: 'any', req: true}, {k: 'is_verified', label: 'Verified', type: 'checkbox', span2: true}];
function renderDests() {
  $('#destinationRows').innerHTML = A.dests.map(d => '<tr><td>' + d.destination_id + '</td><td><strong>' + esc(d.destination_name) + '</strong><br>' + esc(d.municipality_city) + '</td><td>' + esc(d.category) + '</td><td>' + esc(d.nearest_stop_name) + '</td><td>' + tags(d) + '</td><td>' +
    (canEdit() ? '<button class="edit-btn" data-act="edit" data-id="' + d.destination_id + '">Edit</button><button class="danger-btn" data-act="del" data-id="' + d.destination_id + '">Delete</button>' : '—') + '</td></tr>').join('') || emptyRow(6, 'No destinations yet.');
  $$('#destinationRows [data-act]').forEach(b => b.onclick = () => {
    const d = A.dests.find(x => x.destination_id === +b.dataset.id);
    if (b.dataset.act === 'del') del('/admin/destinations/' + d.destination_id + '/', d.destination_name);
    else openForm({title: 'Edit destination', fields: destFields(), values: d, pickMap: true, onSubmit: async v => { await api('/admin/destinations/' + d.destination_id + '/', {method: 'PATCH', body: v}); toast('Destination saved.'); await refreshAll(); }});
  });
}
$('#addDestination').onclick = () => {
  if (!A.stops.length) { toast('Create at least one stop first.'); return; }
  openForm({title: 'Add destination', fields: destFields(), values: {category: 'POI', municipality_city: 'Butuan City'}, pickMap: true, onSubmit: async v => { await api('/admin/destinations/', {method: 'POST', body: v}); toast('Destination created.'); await refreshAll(); }});
};

// ---------------------------------------------------------------- fares
function fillRouteFilter() {
  const sel = $('#fareRoute'), cur = sel.value;
  sel.innerHTML = '<option value="">All routes</option>' + A.routes.map(r => '<option value="' + r.route_id + '">' + esc(r.route_code) + '</option>').join('');
  sel.value = A.routes.some(r => String(r.route_id) === cur) ? cur : '';
}
$('#fareRoute').onchange = e => { F.route = e.target.value; F.page = 1; loadFares(); };
let fareTimer; $('#fareQ').oninput = e => { clearTimeout(fareTimer); fareTimer = setTimeout(() => { F.q = e.target.value; F.page = 1; loadFares(); }, 300); };
function pager(el, page, count, size, go) {
  const pages = Math.max(1, Math.ceil(count / size));
  el.innerHTML = '<span>' + count + ' record(s)</span><button class="mini-btn" ' + (page <= 1 ? 'disabled' : '') + ' data-p="-1">‹ Prev</button><span>Page ' + page + ' / ' + pages + '</span><button class="mini-btn" ' + (page >= pages ? 'disabled' : '') + ' data-p="1">Next ›</button>';
  el.querySelectorAll('[data-p]').forEach(b => b.onclick = () => go(page + +b.dataset.p));
}
async function loadFares() {
  try {
    const d = await api('/admin/fares/?page=' + F.page + '&route=' + encodeURIComponent(F.route) + '&q=' + encodeURIComponent(F.q));
    $('#fareRows').innerHTML = d.results.map(f => '<tr><td><strong>' + esc(f.route_code) + '</strong></td><td>' + esc(f.boarding_stop_name) + '</td><td>' + esc(f.alighting_stop_name) + '</td><td>' + esc(f.passenger_category) + '</td><td>₱' + esc(f.fare_amount_php) + '</td><td>' + tags(f) + '</td><td>' +
      (canEdit() ? '<button class="edit-btn" data-act="edit" data-id="' + f.fare_id + '">Edit</button><button class="danger-btn" data-act="del" data-id="' + f.fare_id + '">Delete</button>' : '—') + '</td></tr>').join('') || emptyRow(7, 'No fares found.');
    pager($('#farePager'), F.page, d.count, 25, p => { F.page = p; loadFares(); });
    $$('#fareRows [data-act]').forEach(b => b.onclick = () => {
      const f = d.results.find(x => x.fare_id === +b.dataset.id);
      if (b.dataset.act === 'del') del('/admin/fares/' + f.fare_id + '/', 'this fare'); else fareForm(f);
    });
  } catch (e) { if (e.status !== 401) { if (e.status === 404 && F.page > 1) { F.page = 1; loadFares(); } else fail(e); } }
}
async function fareForm(f) {
  const fields = [{k: 'route', label: 'ROUTE', type: 'select', num: true, opts: A.routes.map(r => [r.route_id, r.route_code + ' · ' + r.route_name]), span2: true},
    {k: 'boarding_stop', label: 'BOARDING STOP', type: 'select', num: true, opts: []}, {k: 'alighting_stop', label: 'ALIGHTING STOP', type: 'select', num: true, opts: []},
    {k: 'passenger_category', label: 'PASSENGER TYPE', type: 'select', opts: ['Regular', 'Student', 'Senior', 'PWD'].map(c => [c, c])},
    {k: 'fare_amount_php', label: 'FARE (₱)', type: 'number', step: '0.01', req: true}, {k: 'distance_km', label: 'DISTANCE (KM, OPTIONAL)', type: 'number', step: 'any'},
    {k: 'effective_date', label: 'EFFECTIVE DATE', type: 'date'}, {k: 'is_verified', label: 'Approved fare', type: 'checkbox'}];
  if (!A.routes.length) { toast('Create a route first.'); return; }
  const values = f || {route: F.route || A.routes[0].route_id, passenger_category: 'Regular'};
  const fillStops = async () => {
    const rid = $('#f_route').value; let list = [];
    try { list = await api('/admin/routes/' + rid + '/stops/'); } catch (e) { fail(e); }
    ['boarding_stop', 'alighting_stop'].forEach((k, n) => {
      const el = $('#f_' + k), keep = el.value || String(values[k] || '');
      el.innerHTML = list.map(s => '<option value="' + s.stop_id + '">' + esc(s.name) + '</option>').join('');
      el.value = list.some(s => String(s.stop_id) === keep) ? keep : (list[n] ? String(list[n].stop_id) : '');
    });
    if (!list.length) toast('This route has no stops yet.');
  };
  openForm({title: f ? 'Edit fare' : 'Add fare', fields, values, after: () => { $('#f_route').onchange = fillStops; fillStops(); },
    onSubmit: async v => { if (!v.distance_km && v.distance_km !== 0) delete v.distance_km;
      await api(f ? '/admin/fares/' + f.fare_id + '/' : '/admin/fares/', {method: f ? 'PATCH' : 'POST', body: v}); toast('Fare saved.'); await loadFares(); loadOverview(); }});
}
$('#addFare').onclick = () => fareForm(null);

// ---------------------------------------------------------------- audit
let auditTimer; $('#auditQ').oninput = e => { clearTimeout(auditTimer); auditTimer = setTimeout(() => { L_.q = e.target.value; L_.page = 1; loadAudit(); }, 300); };
async function loadAudit() {
  try {
    const d = await api('/admin/audit-logs/?page=' + L_.page + '&q=' + encodeURIComponent(L_.q));
    $('#auditRows').innerHTML = d.results.map(a => '<tr><td>' + esc(fmtDate(a.action_timestamp)) + '</td><td>' + esc(a.staff_username || '—') + '</td><td><span class="tag">' + esc(a.action_type) + '</span></td><td>' + esc(a.target_entity) + '</td><td>' + esc(a.detail) + '</td></tr>').join('') || emptyRow(5, 'No activity recorded.');
    pager($('#auditPager'), L_.page, d.count, 25, p => { L_.page = p; loadAudit(); });
  } catch (e) { if (e.status === 404 && L_.page > 1) { L_.page = 1; loadAudit(); } else if (e.status !== 401) fail(e); }
}

// ---------------------------------------------------------------- staff
async function loadStaff() {
  try {
    const list = await api('/admin/staff/');
    $('#staffRows').innerHTML = list.map(u => '<tr><td><strong>' + esc(u.username) + '</strong></td><td>' + esc({ADMIN: 'Admin Staff', DATSCO: 'DATSCO', CTTMD: 'CTTMD / LTFRB'}[u.office_role] || u.office_role) + '</td><td>' + (u.is_active ? '<span class="tag ok">Active</span>' : '<span class="tag off">Disabled</span>') + '</td><td>' + esc(fmtDate(u.last_login)) + '</td><td><button class="edit-btn" data-act="edit" data-id="' + u.id + '">Edit</button><button class="danger-btn" data-act="del" data-id="' + u.id + '">Delete</button></td></tr>').join('');
    $$('#staffRows [data-act]').forEach(b => b.onclick = () => {
      const u = list.find(x => x.id === +b.dataset.id);
      if (b.dataset.act === 'del') { if (confirm('Delete account ' + u.username + '?')) api('/admin/staff/' + u.id + '/', {method: 'DELETE'}).then(() => { toast('Account deleted.'); loadStaff(); }).catch(fail); }
      else staffForm(u);
    });
  } catch (e) { if (e.status !== 401) fail(e); }
}
function staffForm(u) {
  const fields = [{k: 'username', label: 'USERNAME', req: true, max: 150}, {k: 'office_role', label: 'ROLE', type: 'select', opts: [['ADMIN', 'Admin Staff'], ['DATSCO', 'DATSCO'], ['CTTMD', 'CTTMD / LTFRB (read-only)']]},
    {k: 'password', label: u ? 'NEW PASSWORD (LEAVE BLANK TO KEEP)' : 'PASSWORD (MIN. 10 CHARACTERS)', type: 'password', optional: !!u, span2: true}, {k: 'is_active', label: 'Account active', type: 'checkbox', span2: true}];
  openForm({title: u ? 'Edit staff account' : 'Add staff account', fields, values: u || {office_role: 'DATSCO', is_active: true},
    onSubmit: async v => { await api(u ? '/admin/staff/' + u.id + '/' : '/admin/staff/', {method: u ? 'PATCH' : 'POST', body: v}); toast('Account saved.'); loadStaff(); }});
}
$('#addStaff').onclick = () => staffForm(null);

// ---------------------------------------------------------------- tools
async function loadGraphInfo() {
  try { const o = await api('/admin/overview/'); $('#graphInfo').textContent = 'Current graph: ' + o.graph.nodes + ' nodes and ' + o.graph.edges + ' edges (route segments, transfer links and walking links).'; } catch (e) { if (e.status !== 401) fail(e); }
}
$('#rebuild').onclick = async () => { const b = $('#rebuild'); b.disabled = true; try { const r = await api('/admin/graph/rebuild/', {method: 'POST'}); toast('Graph rebuilt: ' + r.nodes + ' nodes, ' + r.edges + ' edges.'); loadGraphInfo(); } catch (e) { fail(e); } finally { b.disabled = false; } };
function pointFrom(text) {
  const t = text.trim().toLowerCase();
  const d = A.dests.find(x => x.destination_name.toLowerCase() === t); if (d) return {destination_id: d.destination_id};
  const s = A.stops.find(x => x.stop_name.toLowerCase() === t); if (s) return {stop_id: s.stop_id};
  const m = text.trim().match(/^(-?\d+(?:\.\d+)?)\s*[,\s]\s*(-?\d+(?:\.\d+)?)$/); if (m) return {lat: +m[1], lng: +m[2]};
  return null;
}
$('#accRun').onclick = async () => {
  const out = $('#accOut'), trips = [];
  const lines = $('#accIn').value.split('\n').map(l => l.trim()).filter(Boolean);
  if (!lines.length) { out.innerHTML = '<div class="banner-err">Enter at least one trip.</div>'; return; }
  for (let i = 0; i < lines.length; i++) {
    const p = lines[i].split('|').map(x => x.trim()), o = p[0] && pointFrom(p[0]), d = p[1] && pointFrom(p[1]);
    if (!o || !d) { out.innerHTML = '<div class="banner-err">Line ' + (i + 1) + ': could not find “' + esc(!o ? p[0] : p[1]) + '”.</div>'; return; }
    const num = x => x === undefined || x === '' ? null : Number(x);
    const af = num(p[4]), am = num(p[5]);
    if ((af !== null && !isFinite(af)) || (am !== null && !isFinite(am))) { out.innerHTML = '<div class="banner-err">Line ' + (i + 1) + ': fare and minutes must be numbers.</div>'; return; }
    trips.push({origin: o, destination: d, passenger_type: p[2] || 'Regular', expected_routes: p[3] ? p[3].split(';').map(x => x.trim()).filter(Boolean) : [], actual_fare: af, actual_minutes: am});
  }
  const btn = $('#accRun'); btn.disabled = true;
  try {
    const r = await api('/admin/accuracy/', {method: 'POST', body: {trips}});
    const m = (t, v) => '<div><small>' + t + '</small><strong>' + v + '</strong></div>', st = x => x ? [x.mae, x.rmse, x.n] : ['–', '–', 0];
    const f = st(r.fare), t = st(r.time);
    out.innerHTML = '<div class="metric-grid">' + m('ROUTE-MATCH RATE', r.route_match_rate === null ? '–' : r.route_match_rate + '% (' + r.route_match_n + ' trips)') + m('FARE MAE (₱)', f[0]) + m('FARE RMSE (₱)', f[1]) + m('TIME MAE (MIN)', t[0]) + m('TIME RMSE (MIN)', t[1]) + '</div>' +
      '<div class="table-scroll" style="margin-top:14px"><table><thead><tr><th>#</th><th>SYSTEM ROUTE</th><th>EXPECTED</th><th>MATCH</th><th>SYSTEM FARE</th><th>SYSTEM TIME</th></tr></thead><tbody>' +
      r.trips.map(x => '<tr><td>' + x.trip + '</td><td>' + (x.found ? esc((x.system_routes || []).join(' → ') || 'walk') : 'No route') + '</td><td>' + esc((x.expected_routes || []).join(' → ') || '—') + '</td><td>' + (x.route_match === undefined ? '—' : x.route_match ? '✓' : '✗') + '</td><td>' + (x.found ? '₱' + x.system_fare.toFixed(2) : '—') + '</td><td>' + (x.found ? x.system_minutes + ' min' : '—') + '</td></tr>').join('') + '</tbody></table></div>';
  } catch (e) { out.innerHTML = '<div class="banner-err">' + esc(e.message) + '</div>'; }
  finally { btn.disabled = false; }
};

// ---------------------------------------------------------------- boot
(async () => {
  if (!TOKEN) return;
  try { await start(); } catch (e) { if (e.status !== 401) { signOut(); $('#loginErr').textContent = e.message; $('#loginErr').classList.remove('hidden'); } }
})();
})();
