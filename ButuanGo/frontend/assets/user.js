(() => {
'use strict';
const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const S = {meta: null, routes: [], stops: [], dests: []};
const pins = {o: null, d: null};
let maps = [], map1, map2, netLayer1, netLayer2, planLayer, pinLayer, pickMode = null;

function errText(d, status) {
  if (d && d.detail) return String(d.detail);
  if (d && typeof d === 'object') {
    const flat = [];
    (function walk(v, k) { if (Array.isArray(v)) v.forEach(x => walk(x, k)); else if (v && typeof v === 'object') Object.entries(v).forEach(([kk, vv]) => walk(vv, kk)); else flat.push((k && k !== 'non_field_errors' ? k + ': ' : '') + v); })(d);
    if (flat.length) return flat.join(' ');
  }
  return status === 429 ? 'Too many requests. Please wait a moment and try again.' : 'Request failed (' + status + ').';
}
async function api(path, opts = {}) {
  let r;
  try { r = await fetch('/api' + path, {headers: {'Content-Type': 'application/json'}, ...opts}); }
  catch { throw new Error('Cannot reach the ButuanGo server. Check your connection.'); }
  let data = null; try { data = await r.json(); } catch { /* empty body */ }
  if (!r.ok) throw new Error(errText(data, r.status));
  return data;
}
let toastTimer;
function toast(s) { const t = $('#toast'); t.textContent = s; t.classList.add('show'); clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove('show'), 2800); }

const TITLES = {home: 'My Dashboard', planner: 'Plan a Trip', routes: 'DATSCO Routes', places: 'Destinations'};
function view(n) {
  $$('.view').forEach(x => x.classList.remove('active-view'));
  $('#view-' + n).classList.add('active-view');
  $$('.nav-link').forEach(x => x.classList.toggle('active', x.dataset.view === n));
  $('#crumb').textContent = TITLES[n];
  $('#sidebar').classList.remove('open');
  setTimeout(() => maps.forEach(m => m.invalidateSize()), 80);
}
$$('.nav-link').forEach(b => b.onclick = () => view(b.dataset.view));
$('#menu').onclick = () => $('#sidebar').classList.toggle('open');
$('#help').onclick = () => toast('Enter an origin and destination, then choose Find my route.');

// ------------------------------------------------------------ points
function setPoint(el, label, payload) { el.value = label; el._pt = {label, payload}; }
function resolve(el) {
  const text = el.value.trim();
  if (!text) return null;
  if (el._pt && el._pt.label === text) return el._pt.payload;
  const n = text.toLowerCase();
  const d = S.dests.find(x => x.name.toLowerCase() === n); if (d) return {destination_id: d.destination_id};
  const s = S.stops.find(x => x.name.toLowerCase() === n); if (s) return {stop_id: s.stop_id};
  const m = text.match(/^(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)$/);
  if (m) return {lat: +m[1], lng: +m[2], label: 'Selected point'};
  return null;
}

// ------------------------------------------------------------ maps

// ------------------------------------------------------------
// MAPS - CARTO VOYAGER BASEMAP
// ------------------------------------------------------------

// Replace this with your own free CARTO API key
const CARTO_API_KEY = 'cb1_5q15_1_b463778d8df31845d981c5e2';

const CARTO_TILES =
  'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png?key=' +
  CARTO_API_KEY;

function mkMap(id, scroll) {

  const m = L.map(id, {
    scrollWheelZoom: scroll,
    zoomControl: true
  }).setView(
    S.meta?.center || [8.9475, 125.5406],
    12
  );

  L.tileLayer(CARTO_TILES, {
    attribution:
      '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors, ' +
      '&copy; <a href="https://carto.com/attribution/">CARTO</a>',

    subdomains: 'abcd',
    maxZoom: 20,
    maxNativeZoom: 18,
    tileSize: 256,
    updateWhenIdle: true,
    keepBuffer: 2
  }).addTo(m);

  maps.push(m);

  return m;
}

function drawNetwork(layer, weight) {
  layer.clearLayers();
  S.routes.forEach(r => L.polyline(r.path, {color: r.color, weight, opacity: .6}).bindTooltip(esc(r.code + ' · ' + r.name)).addTo(layer));
  S.stops.forEach(s => L.circleMarker([s.lat, s.lng], {radius: 5, color: '#fff', weight: 2, fillColor: '#2864d8', fillOpacity: 1})
    .bindPopup('<strong>' + esc(s.name) + '</strong><br>' + esc(s.type)).addTo(layer));
}
const dot = c => L.divIcon({className: '', html: '<div class="dot-marker" style="background:' + c + '"></div>', iconSize: [16, 16], iconAnchor: [8, 8]});

function clearPlan() { planLayer.clearLayers(); }

// ------------------------------------------------------------ planning
const PEOPLE = {matrix: 'Fare matrix', matrix_discount: 'Matrix fare less 20% discount', formula: 'Formula estimate (no matrix row)', formula_discount: 'Formula estimate less 20% discount'};
function legHtml(l) {
  if (l.type === 'walk') return '<li class="leg"><span class="leg-ico">W</span><div><b>Walk about ' + Math.max(1, Math.round(l.minutes)) + ' min</b><small>' + esc(l.from) + ' → ' + esc(l.to) + ' · ' + l.km + ' km</small></div></li>';
  if (l.type === 'transfer') {
    const what = l.same_stop ? 'Transfer at ' + esc(l.to) + ' to ' + esc(l.to_route) : 'Walk to ' + esc(l.to) + ' to transfer to ' + esc(l.to_route);
    return '<li class="leg"><span class="leg-ico">⇄</span><div><b>' + what + '</b><small>About ' + Math.max(1, Math.round(l.minutes)) + ' min including waiting allowance</small></div></li>';
  }
  const stops = l.stops.map(s => '<li>' + esc(s.name) + '</li>').join('');
  return '<li class="leg ride"><span class="leg-ico" style="background:' + esc(l.color) + '">R</span><div><b>Ride ' + esc(l.route_code) + ' · ' + esc(l.route_name) + '</b>' +
    '<small>Board at <strong>' + esc(l.board.name) + '</strong>, get off at <strong>' + esc(l.alight.name) + '</strong><br>' + l.stop_count + ' stops · ' + l.km + ' km · about ' + Math.max(1, Math.round(l.minutes)) + ' min · ₱' + l.fare_php.toFixed(2) +
    ' <span class="tag' + (l.fare_source.startsWith('formula') ? ' warn' : '') + '">' + esc(PEOPLE[l.fare_source] || l.fare_source) + '</span></small><details><summary>Show all stops</summary><ol>' + stops + '</ol></details></div></li>';
}
function renderPlan(r) {
  clearPlan();
  const box = $('#result2');
  if (!r.found) { box.innerHTML = '<div class="banner-err">' + esc(r.message) + '</div>'; return; }
  const s = r.summary, b = [];
  r.legs.forEach(l => {
    if (l.path && l.path.length > 1) L.polyline(l.path, l.type === 'ride' ? {color: l.color, weight: 6, opacity: .9} : {color: '#6b7c93', weight: 3, dashArray: '6 8'}).addTo(planLayer);
    (l.path || []).forEach(p => b.push(p));
  });
  L.marker([r.origin.lat, r.origin.lng], {icon: dot('#2c69dc')}).bindTooltip('From: ' + esc(r.origin.label)).addTo(planLayer);
  L.marker([r.destination.lat, r.destination.lng], {icon: dot('#ef9c3d')}).bindTooltip('To: ' + esc(r.destination.label)).addTo(planLayer);
  if (b.length) map2.fitBounds(L.latLngBounds(b), {padding: [30, 30], maxZoom: 16});
  const head = r.mode === 'walk'
    ? '<div class="result-summary"><span class="eyebrow">WALKABLE</span><div class="big">About ' + s.minutes + ' min on foot</div><small>These places are close enough to walk — no DATSCO ride needed.</small></div>'
    : '<div class="result-summary"><span class="eyebrow">SUGGESTED ROUTE</span><div class="big">' + esc(s.routes.join(' → ')) + '</div><small>' + esc(r.origin.label) + ' → ' + esc(r.destination.label) + '</small></div>' +
      '<div class="result-metrics three"><div><small>Estimated time</small><strong>~' + s.minutes + ' min</strong></div><div><small>Estimated fare (' + esc(r.passenger_type) + ')</small><strong>₱' + s.fare_php.toFixed(2) + '</strong></div><div><small>Transfers</small><strong>' + s.transfers + '</strong></div></div>';
  const warn = r.mode === 'transit' && !r.data_verified ? '<div class="banner-warn" style="margin:12px 0 0"><strong>Unverified data.</strong> This result uses route, stop or fare data that has not been verified by DATSCO.</div>' : '';
  box.innerHTML = head + warn + '<ol class="legs">' + r.legs.map(legHtml).join('') + '</ol>' +
    '<p class="fine-print">Estimates only. Time = distance ÷ average route speed plus transfer allowances; fares come from the DATSCO fare matrix where available. No real-time vehicle tracking.</p>';
}
async function runPlan() {
  const oEl = $('#origin2'), dEl = $('#destination2'), box = $('#result2');
  const o = resolve(oEl), d = resolve(dEl);
  if (!oEl.value.trim() || !dEl.value.trim()) { box.innerHTML = '<div class="banner-err">Enter both an origin and a destination.</div>'; return; }
  if (!o || !d) {
    const bad = !o ? oEl.value : dEl.value;
    box.innerHTML = '<div class="banner-err">We could not find “' + esc(bad) + '”. Choose a suggestion from the list, type “lat, lng”, or pick a point on the map.</div>'; return;
  }
  const btn = $('#search2'); btn.disabled = true;
  box.innerHTML = '<p class="fine-print"><span class="spinner"></span>Finding the best route…</p>';
  try { renderPlan(await api('/plan/', {method: 'POST', body: JSON.stringify({origin: o, destination: d, passenger_type: $('#ptype').value})})); }
  catch (e) { box.innerHTML = '<div class="banner-err">' + esc(e.message) + '</div>'; }
  finally { btn.disabled = false; }
}
$('#search2').onclick = runPlan;
$('#search').onclick = () => {
  if (!$('#origin').value.trim() || !$('#destination').value.trim()) { toast('Enter both origin and destination.'); return; }
  [['origin', 'origin2'], ['destination', 'destination2']].forEach(([a, b]) => { const A = $('#' + a), B = $('#' + b); B.value = A.value; B._pt = A._pt; });
  view('planner'); runPlan();
};
$('#swap').onclick = () => { const a = $('#origin2'), b = $('#destination2'); [a.value, b.value] = [b.value, a.value]; [a._pt, b._pt] = [b._pt, a._pt]; };

// ------------------------------------------------------------ location + map picking
function locate(el, after) {
  if (!navigator.geolocation) { toast('Location is not available in this browser.'); return; }
  toast('Finding your location…');
  navigator.geolocation.getCurrentPosition(p => {
    const lat = p.coords.latitude, lng = p.coords.longitude;
    setPoint(el, 'My location', {lat, lng, label: 'My location'});
    toast('Location added.');
    if (after) after(lat, lng);
  }, err => toast(err.code === 1 ? 'Location permission was not granted.' : 'Could not get your location.'), {enableHighAccuracy: true, timeout: 10000, maximumAge: 30000});
}
async function showNearby(lat, lng) {
  try {
    const list = await api('/nearby/?lat=' + lat + '&lng=' + lng + '&radius_km=1.5');
    $('#nearbyBox').classList.remove('hidden');
    $('#nearbyList').innerHTML = list.length
      ? list.map(s => '<li><span><strong>' + esc(s.name) + '</strong><br>' + esc(s.routes.join(', ')) + '</span><span>' + s.distance_km + ' km</span></li>').join('')
      : '<li>No DATSCO boarding point within 1.5 km.</li>';
  } catch (e) { toast(e.message); }
}
$('#locate').onclick = () => locate($('#origin'));
$('#locate2').onclick = () => locate($('#origin2'), showNearby);
function setPick(mode) {
  pickMode = pickMode === mode ? null : mode;
  $('#pickO').classList.toggle('on', pickMode === 'o'); $('#pickD').classList.toggle('on', pickMode === 'd');
  $('#mapHint').textContent = pickMode ? 'Click the map to set the ' + (pickMode === 'o' ? 'origin' : 'destination') + '.' : 'Tip: use “Pick on map”, then click the map to set a point.';
  map2.getContainer().style.cursor = pickMode ? 'crosshair' : '';
}
$('#pickO').onclick = () => setPick('o'); $('#pickD').onclick = () => setPick('d');

// ------------------------------------------------------------ directories
function renderRoutes() {
  $('#routeChips').innerHTML = S.routes.map(r => '<span style="border-color:' + esc(r.color) + '55">' + esc(r.name) + '</span>').join('') || '<span>No active routes</span>';
  $('#routeCards').innerHTML = S.routes.map((r, i) => {
    const first = r.stops[0], last = r.stops[r.stops.length - 1];
    return '<article class="route-card"><div class="stripe" style="background:' + esc(r.color) + '"></div><span class="route-number">' + esc(r.code) + '</span> ' +
      (r.is_verified ? '<span class="tag ok">Verified</span>' : '<span class="tag warn">Unverified</span>') +
      '<h3>' + esc(r.name) + '</h3><p>' + (first ? esc(first.name) + ' ⇄ ' + esc(last.name) : 'No stops yet') + '</p><small>' + r.stops.length + ' stops · about ' + r.length_km + ' km · avg ' + r.avg_speed_kmh + ' km/h</small>' +
      '<details><summary>Stops in order</summary><ol>' + r.stops.map(s => '<li>' + esc(s.name) + '</li>').join('') + '</ol></details>' +
      '<div class="card-actions"><button class="chip-btn" data-show="' + i + '">Show on map</button></div></article>';
  }).join('') || '<p>No active routes yet.</p>';
  $$('[data-show]').forEach(b => b.onclick = () => {
    const r = S.routes[+b.dataset.show]; view('planner'); clearPlan();
    L.polyline(r.path, {color: r.color, weight: 7, opacity: .9}).addTo(planLayer);
    map2.fitBounds(L.latLngBounds(r.path), {padding: [30, 30]});
    $('#mapHint').textContent = 'Showing ' + r.code + ' · ' + r.name + '.';
  });
}
function renderPlaces() {
  const q = $('#filter').value.trim().toLowerCase(), c = $('#catFilter').value;
  const list = S.dests.filter(d => (!c || d.category === c) && (!q || (d.name + ' ' + d.municipality_city).toLowerCase().includes(q)));
  $('#placesGrid').innerHTML = list.map(d => '<article class="destination-card"><span class="dest-icon">◇</span><strong>' + esc(d.name) + '</strong><small>' + esc(d.category) + ' · ' + esc(d.municipality_city) + '</small><small>Nearest stop: ' + esc(d.nearest_stop) + '</small>' +
    '<div class="card-actions"><button class="chip-btn" data-go="' + d.destination_id + '">Go here</button></div></article>').join('') || '<p>No matching destination.</p>';
  $$('[data-go]').forEach(b => b.onclick = () => {
    const d = S.dests.find(x => x.destination_id === +b.dataset.go);
    setPoint($('#destination2'), d.name, {destination_id: d.destination_id}); view('planner'); toast('Destination set to ' + d.name + '.');
  });
}
$('#filter').oninput = renderPlaces; $('#catFilter').onchange = renderPlaces;
$$('[data-goto]').forEach(b => b.onclick = () => view(b.dataset.goto));

// ------------------------------------------------------------ boot
async function boot() {
  try {
    const [meta, routes, stops, dests] = await Promise.all([api('/meta/'), api('/routes/'), api('/stops/'), api('/destinations/')]);
    Object.assign(S, {meta, routes, stops, dests});
  } catch (e) { const b = $('#apiError'); b.textContent = e.message; b.classList.remove('hidden'); S.meta = {center: [8.9475, 125.5406]}; }
  $('#st-routes').textContent = S.meta.routes ?? '–'; $('#st-stops').textContent = S.meta.stops ?? '–';
  $('#st-dests').textContent = S.meta.destinations ?? '–'; $('#st-fares').textContent = S.meta.fares ?? '–';
  if (S.meta.routes !== undefined && !S.meta.data_verified) $('#dataBanner').classList.remove('hidden');
  const names = [...new Set([...S.dests.map(d => d.name), ...S.stops.map(s => s.name)])].sort();
  $('#places').innerHTML = names.map(n => '<option value="' + esc(n) + '"></option>').join('');
  (S.meta.categories || []).forEach(c => $('#catFilter').insertAdjacentHTML('beforeend', '<option>' + esc(c) + '</option>'));
  map1 = mkMap('map', false); map2 = mkMap('map2', true);
  netLayer1 = L.layerGroup().addTo(map1); netLayer2 = L.layerGroup().addTo(map2);
  planLayer = L.layerGroup().addTo(map2); pinLayer = L.layerGroup().addTo(map2);
  drawNetwork(netLayer1, 4); drawNetwork(netLayer2, 3);
  map2.on('click', e => {
    if (!pickMode) return;
    const el = pickMode === 'o' ? $('#origin2') : $('#destination2');
    const lat = +e.latlng.lat.toFixed(6), lng = +e.latlng.lng.toFixed(6);
    setPoint(el, lat + ', ' + lng, {lat, lng, label: 'Pinned location'});
    if (pins[pickMode]) pinLayer.removeLayer(pins[pickMode]); pins[pickMode] = L.marker([lat, lng], {icon: dot(pickMode === 'o' ? '#2c69dc' : '#ef9c3d')}).addTo(pinLayer);
    setPick(pickMode);
  });
  renderRoutes(); renderPlaces();
}
boot();
})();
