{
const D = window.HUNTR_DATA;
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const safeUrl = u => /^https?:\/\//i.test(u || '') ? u : '#';

if (!D) {
  $('loading').textContent = 'No data yet. Run aggregate.py first (see README).';
  throw new Error('no data');
}

const PALETTE = ['#4f7bff','#ff6b6b','#ffd84a','#3fd5c4','#c084fc','#ff9f43','#5fe3a1','#f472b6','#94a3b8','#7dd3fc'];
const ZONES = D.zones.filter(z => D.jobs.some(j => j.zone === z));
const COLOR = Object.fromEntries(ZONES.map((z, i) => [z, PALETTE[i % PALETTE.length]]));
const LEVELS = [['entry','Entry level (title or ≤2 yrs)'],['unstated','Level not stated'],['mid-title','“II” titles (review)'],['internship','Internship']];
const FLAG_NAMES = {
  dod_8570_8140:'DoD 8570/8140 cert (often with clearance)', defense_contractor:'Defense contractor',
  work_auth_only:'Says “authorized to work” (sponsorship unclear)', staffing_c2c:'Staffing / contract wording',
  onsite_government:'Government site', level_ii_title:'“II” in title', opt_cpt_friendly:'Mentions OPT/CPT/F-1',
  will_sponsor:'Says it sponsors visas',
  board_only:'Only on job boards: not found on employer site (check it is real)'
};

// ---------- saved state (filters + per-job marks), kept in this browser only
const KEY = 'huntr:v1';
let store = {f:{}, marks:{}};
try { store = Object.assign(store, JSON.parse(localStorage.getItem(KEY) || '{}')); } catch (e) {}
const save = () => { try { localStorage.setItem(KEY, JSON.stringify(store)); } catch (e) {} };
const mark = k => store.marks[k] || (store.marks[k] = {});

// "new since last visit": a visit counts once per 30 min of inactivity
const NOW = Date.now();
if (!store.visitStart || NOW - (store.lastSeenAt || 0) > 30 * 60e3) { store.prevVisit = store.visitStart || 0; store.visitStart = NOW; }
store.lastSeenAt = NOW;
const NEW_CUT = store.prevVisit || NOW - 24 * 3600e3;
const firstSeen = j => Date.parse(j.first_seen || j.posted || 0) || 0;
const isNew = j => firstSeen(j) > NEW_CUT;
const freshTs = j => Math.max(firstSeen(j), Date.parse(j.posted || 0) || 0);

// ---------- personal ranking from "My skills"
const norm = x => x.toLowerCase().replace(/[^a-z0-9+#]/g, '');
let MINE = new Set();
const fit = j => j.skills.filter(k => MINE.has(norm(k)));
const pscore = j => {
  if (!MINE.size) return j.score;
  const ratio = j.skills.length ? Math.min(1, fit(j).length / Math.min(j.skills.length, 5)) : 0.3;  // no skills listed: neutral-low
  return Math.round((j.score * 0.65 + 35 * ratio) * 10) / 10;
};

// ---------- filter controls
const defaults = {sort:'blend', onlynew:false, myskills:'', q:'', zones:ZONES.slice(), levels:['entry','unstated','mid-title','internship'], age:60, minscore:0,
  remote:false, states:'', noflags:false, posonly:false, nolinkedinonly:false, saved:false, hideapplied:true, hidehidden:true, simlinks:true};
let F = Object.assign({}, defaults, store.f);
F.zones = F.zones.filter(z => ZONES.includes(z));
if (!F.zones.length) F.zones = ZONES.slice();

const zc = z => D.jobs.filter(j => j.zone === z).length;
$('zones').innerHTML = ZONES.map(z => `<label class="row"><input type="checkbox" data-zone="${esc(z)}"><span class="sw" style="background:${COLOR[z]}"></span>${esc(z)}<span class="cnt">${zc(z)}</span></label>`).join('');
$('levels').innerHTML = LEVELS.filter(([k]) => D.jobs.some(j => j.level === k)).map(([k, n]) => `<label class="row"><input type="checkbox" data-level="${k}">${esc(n)}<span class="cnt">${D.jobs.filter(j => j.level === k).length}</span></label>`).join('');

function paint() {
  for (const id of ['sort','myskills','q','age','minscore','states']) if ($(id).value !== String(F[id])) $(id).value = F[id];
  $('agev').textContent = F.age; $('scorev').textContent = F.minscore;
  for (const id of ['nolinkedinonly','onlynew','remote','noflags','posonly','saved','hideapplied','hidehidden','simlinks']) $(id).checked = F[id];
  document.querySelectorAll('[data-zone]').forEach(e => e.checked = F.zones.includes(e.dataset.zone));
  document.querySelectorAll('[data-level]').forEach(e => e.checked = F.levels.includes(e.dataset.level));
}

const blend = j => pscore(j) * 0.7 + 30 * Math.exp(-(NOW - freshTs(j)) / 864e5 / 3);
const SORTS = {
  blend: (a, b) => blend(b) - blend(a),
  new: (a, b) => freshTs(b) - freshTs(a) || pscore(b) - pscore(a),
  match: (a, b) => pscore(b) - pscore(a),
};

function visible() {
  MINE = new Set(F.myskills.split(/[,;\n]+/).map(norm).filter(Boolean));
  const q = F.q.trim().toLowerCase();
  const st = F.states.toUpperCase().split(/[^A-Z]+/).filter(Boolean);
  return D.jobs.filter(j => {
    const m = store.marks[j.key] || {};
    if (!F.zones.includes(j.zone) || !F.levels.includes(j.level)) return false;
    if (j.age_days != null && j.age_days > F.age) return false;
    if (pscore(j) < F.minscore) return false;
    if (F.remote && !j.remote) return false;
    if (F.onlynew && !isNew(j)) return false;
    if (st.length && !(j.states.some(s => st.includes(s)) || (j.remote && st.includes('REMOTE')))) return false;
    if (F.noflags && j.flags.length) return false;
    if (F.posonly && !j.positives.length) return false;
    if (F.nolinkedinonly && (j.flags || []).includes('board_only')) return false;
    if (F.saved && !m.saved) return false;
    if (F.hideapplied && m.applied) return false;
    if (F.hidehidden && m.hidden) return false;
    if (q && !(j.title + ' ' + j.company + ' ' + j.snippet + ' ' + j.skills.join(' ') + ' ' + j.locations.join(' ')).toLowerCase().includes(q)) return false;
    return true;
  }).sort(SORTS[F.sort] || SORTS.blend);
}

// ---------- 3D graph
const R = 210;
const hubs = ZONES.map((z, i) => {  // spread zone centres evenly over a sphere
  const y = 1 - (i + 0.5) / ZONES.length * 2, r = Math.sqrt(1 - y * y), a = i * Math.PI * (3 - Math.sqrt(5));
  return {id:'zone:' + z, zone:z, hub:true, fx:Math.cos(a) * r * R, fy:y * R * 0.8, fz:Math.sin(a) * r * R};
});
let G = null, current = [];

function graphData(jobs) {
  const keys = new Set(jobs.map(j => j.key));
  const zonesUsed = new Set(jobs.map(j => j.zone));
  const nodes = hubs.filter(h => zonesUsed.has(h.zone)).concat(jobs.map(j => ({id:j.key, job:j, zone:j.zone})));
  const links = jobs.map(j => ({source:j.key, target:'zone:' + j.zone, kind:'zone'}));
  if (F.simlinks) for (const l of D.links) if (keys.has(l.source) && keys.has(l.target)) links.push({source:l.source, target:l.target, kind:'sim', sim:l.sim});
  return {nodes, links};
}

function initGraph() {
  const el = $('graph');
  G = ForceGraph3D()(el)
    .backgroundColor('#0a0d18')
    .showNavInfo(false)
    .nodeRelSize(4)
    .nodeVal(n => n.hub ? 10 : 0.6 + (pscore(n.job) / 100) ** 2 * 3)
    .nodeColor(n => n.hub ? COLOR[n.zone] : ((store.marks[n.id] || {}).saved ? '#ffffff' : COLOR[n.zone]))
    .nodeOpacity(0.92)
    .nodeLabel(n => n.hub ? `<b>${esc(n.zone)}</b>` :
      `<div style="font:13px Inter,sans-serif;background:#11162a;border:1px solid #232b4a;padding:6px 9px;border-radius:8px;max-width:320px"><b>${esc(n.job.title)}</b><br>${esc(n.job.company)} · ${esc(n.job.locations.slice(0,2).join(' / '))}<br>${isNew(n.job) ? '<b style="color:#ffd84a">New</b> · ' : ''}Score ${pscore(n.job)}${n.job.posted ? ' · posted ' + esc(n.job.posted) : ''}</div>`)
    .linkColor(l => l.kind === 'sim' ? '#ffd84a' : '#3a4675')
    .linkOpacity(0.35)
    .linkWidth(l => l.kind === 'sim' ? 0.6 : 0)
    .onNodeClick(n => { if (n.hub) { soloZone(n.zone); } else { openJob(n.job); focus(n); } })
    .onBackgroundClick(closeJob);
  G.d3Force('link').distance(l => l.kind === 'zone' ? 28 : 70).strength(l => l.kind === 'zone' ? 0.9 : 0.04);
  G.d3Force('charge').strength(-22);
  new ResizeObserver(() => G.width(el.clientWidth).height(el.clientHeight)).observe(el);
  G.cameraPosition({x:0, y:260, z:420});
  $('loading').remove();
  requestAnimationFrame(drawLabels);
}

function drawLabels() {
  if (G && $('v3d').getAttribute('aria-pressed') === 'true') {
    const used = new Set(current.map(j => j.zone));
    $('labels').innerHTML = hubs.filter(h => used.has(h.zone)).map(h => {
      const p = G.graph2ScreenCoords(h.fx, h.fy, h.fz);
      const n = current.filter(j => j.zone === h.zone).length;
      return `<div style="left:${p.x}px;top:${p.y}px;color:${COLOR[h.zone]}">${esc(h.zone)} · ${n}</div>`;
    }).join('');
  } else $('labels').innerHTML = '';
  requestAnimationFrame(drawLabels);
}

function focus(n) {
  const d = 90, r = 1 + d / Math.hypot(n.x || 1, n.y || 1, n.z || 1);
  G.cameraPosition({x:(n.x || 0) * r, y:(n.y || 0) * r, z:(n.z || 0) * r}, n, 900);
}

function soloZone(z) { F.zones = [z]; apply(); }

// ---------- list view
function renderList(jobs) {
  $('list').innerHTML = jobs.length ? jobs.map(j => {
    const m = store.marks[j.key] || {};
    return `<div class="card" data-key="${esc(j.key)}" tabindex="0"><span class="bar" style="background:${COLOR[j.zone]}"></span>
      <div><h3>${esc(j.title)}</h3><div class="meta">${esc(j.company)} · ${esc(j.locations.slice(0,3).join(' / '))}${j.posted ? ' · ' + esc(j.posted) : ''}</div>
      ${isNew(j) ? '<span class="tag new">New</span>' : ''}<span class="tag">${esc(j.zone)}</span>${(j.also_on || []).map(p => `<span class="tag">${esc(p)}</span>`).join('')}${m.saved ? '<span class="tag good">Saved</span>' : ''}${m.applied ? '<span class="tag good">Applied</span>' : ''}
      ${j.positives.map(p => `<span class="tag good">${esc(FLAG_NAMES[p] || p)}</span>`).join('')}${j.flags.map(f => `<span class="tag warn">${esc(FLAG_NAMES[f] || f)}</span>`).join('')}</div>
      <span class="score">${pscore(j)}</span></div>`;
  }).join('') : '<p class="small">No postings match these filters. Try widening the zones, age or score.</p>';
}
$('list').addEventListener('click', e => { const c = e.target.closest('.card'); if (c) openJob(D.jobs.find(j => j.key === c.dataset.key)); });
$('list').addEventListener('keydown', e => { if (e.key === 'Enter') { const c = e.target.closest('.card'); if (c) openJob(D.jobs.find(j => j.key === c.dataset.key)); } });

// ---------- detail panel
let openKey = null;
const repaintMarks = () => { if (G) G.nodeColor(G.nodeColor()); renderList(current); updateFigs(); };
function openJob(j) {
  if (!j) return;
  openKey = j.key;
  const m = store.marks[j.key] || {};
  const yrs = j.years_required != null ? `${j.years_required} yrs required` : 'not stated';
  const more = (j.other_urls || []).map((u, i) => `<a href="${esc(safeUrl(u))}" target="_blank" rel="noopener">Other location ${i + 1}</a>`).join(' · ');
  $('detail').innerHTML = `<button class="close" id="dclose" aria-label="Close">×</button>
    <span class="tag" style="border-color:${COLOR[j.zone]};color:${COLOR[j.zone]}">${esc(j.zone)}</span>
    <h2>${esc(j.title)}</h2><div class="co">${esc(j.company)}</div>
    <div style="margin-top:12px"><a class="apply" href="${esc(safeUrl(j.apply_url))}" target="_blank" rel="noopener">${/linkedin\.com/.test(j.apply_url || '') ? 'Apply on LinkedIn' : 'Apply on employer site'}</a>
    <a href="${esc(safeUrl(j.url))}" target="_blank" rel="noopener" class="small">View posting</a>
    ${j.linkedin_url ? ` · <a href="${esc(safeUrl(j.linkedin_url))}" target="_blank" rel="noopener" class="small">Also on LinkedIn</a>` : ''}</div>
    <div class="acts">
      <button class="btn" data-m="saved" aria-pressed="${!!m.saved}">Save</button>
      <button class="btn" data-m="applied" aria-pressed="${!!m.applied}">Applied</button>
      <button class="btn" data-m="hidden" aria-pressed="${!!m.hidden}">Dismiss</button>
      <button class="btn primary" id="dtailor">Tailor my resume</button>
    </div>
    <p class="err" id="dmsg" aria-live="polite"></p>
    <dl>
      <dt>Match score</dt><dd>${pscore(j)} / 100${MINE.size && j.skills.length ? ` (you have ${fit(j).length} of ${j.skills.length} listed skills)` : ''}</dd>
      ${j.skills.length ? `<dt>Skills asked</dt><dd>${j.skills.map(k => `<span class="tag${MINE.has(norm(k)) ? ' good' : ''}">${esc(k)}</span>`).join('')}</dd>` : ''}
      <dt>Location</dt><dd>${esc(j.locations.join(' / ') || 'Not listed')}${j.remote ? ' (remote)' : ''}</dd>
      <dt>Posted</dt><dd>${esc(j.posted || 'unknown')}${j.age_days != null ? ` (${Math.round(j.age_days)} days ago)` : ''}</dd>
      <dt>Level</dt><dd>${esc(j.level)} · ${esc(yrs)}${j.years_preferred != null ? `, ${j.years_preferred} preferred` : ''}</dd>
      ${j.salary ? `<dt>Pay</dt><dd>${esc(j.salary)}</dd>` : ''}
      <dt>First seen</dt><dd>${j.first_seen ? esc(new Date(j.first_seen).toLocaleString()) : 'unknown'}${isNew(j) ? ' <span class="tag new">New</span>' : ''}</dd>
      <dt>Source</dt><dd>${esc(j.source === 'jsearch' ? 'Google Jobs (JSearch)' : j.source)}${(j.also_on || []).length ? ' · also on ' + esc(j.also_on.join(', ')) : ''}</dd>
      ${j.positives.length ? `<dt>Good signs</dt><dd>${j.positives.map(p => esc(FLAG_NAMES[p] || p)).join('<br>')}</dd>` : ''}
      ${j.flags.length ? `<dt>Check first</dt><dd>${j.flags.map(f => esc(FLAG_NAMES[f] || f)).join('<br>')}</dd>` : ''}
    </dl>
    ${more ? `<p class="small">${more}</p>` : ''}
    <p>${esc(j.snippet || 'No description in the feed; open the posting for details.')}</p>`;
  $('detail').classList.add('on');
  $('dclose').onclick = closeJob;
  $('dtailor').onclick = () => openTailor(j);
  $('detail').querySelectorAll('[data-m]').forEach(b => b.onclick = () => {
    if (b.dataset.m === 'applied') return toggleApplied(j);
    const mm = mark(j.key); mm[b.dataset.m] = !mm[b.dataset.m]; save();
    b.setAttribute('aria-pressed', !!mm[b.dataset.m]);
    repaintMarks();
  });
}
function closeJob() { $('detail').classList.remove('on'); openKey = null; }
document.addEventListener('keydown', e => { if (e.key === 'Escape') { if ($('tailor').classList.contains('on')) closeTailor(); else closeJob(); } });

// ---------- local server (started by run.bat): saves applications and makes resumes
const SERVER = 'http://127.0.0.1:8765';
const LOCAL = location.origin === SERVER || location.origin === 'http://localhost:8765';
const RESTART = 'Close the "huntr portal" window and double-click run.bat to start it again.';

// ---------- application tracker (table saved by the local server in data/applications.json)
// Each applied mark keeps what the table needs (mark.app) until the server confirms the row (mark.tracked).
let APPS = null, appsError = '';
const STATUSES = [['applied','Applied'],['in process','In process'],['accepted','Accepted'],['rejected','Rejected']];
const today = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };

async function callApps(body) {
  if (!LOCAL) throw new Error('The table is kept by huntr on your PC.');
  let r;
  try {
    r = await fetch('/api/applications', body && {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
  } catch (e) { throw new Error('huntr is not running. Double-click run.bat.'); }
  if (r.status === 404) throw new Error('huntr is still running the older version. ' + RESTART);
  const d = await r.json();
  if (!r.ok) throw new Error(d.error || r.statusText);
  APPS = d.applications; appsError = '';
  // the table decides what counts as applied; marks it has never seen are left for syncApps to add
  const keys = new Set(APPS.map(a => a.key));
  for (const k of keys) { const m = mark(k); m.applied = m.tracked = true; delete m.app; }
  for (const [k, m] of Object.entries(store.marks)) if (m.tracked && !keys.has(k)) { m.applied = false; delete m.tracked; }
  save();
}

// load the table and add any job marked applied that isn't in it yet (older marks, or marked while huntr was off)
async function syncApps() {
  try {
    await callApps();
    const jobs = Object.entries(store.marks).filter(([, m]) => m.applied && !m.tracked).map(([key, m]) => ({key, ...m.app}));
    if (jobs.length) await callApps({action:'add', jobs});
  } catch (e) { appsError = e.message; }
  repaintMarks(); renderApps();
}

async function toggleApplied(j) {
  const m = mark(j.key), row = (APPS || []).find(a => a.key === j.key);
  if (m.applied) {
    if (row) { await removeApp(row); }
    else { m.applied = false; delete m.app; save(); }
  } else {
    m.applied = true;
    m.app = {date_applied:today(), company:j.company, title:j.title, zone:j.zone, url:j.apply_url || j.url};
    save();
    await syncApps();
  }
  repaintMarks();
  if (openKey !== j.key) return;
  const on = !!mark(j.key).applied;
  $('detail').querySelector('[data-m=applied]').setAttribute('aria-pressed', on);
  $('dmsg').textContent = !appsError ? '' : on && !mark(j.key).tracked ? `Marked here, but not in the Applications table yet. ${appsError}` : appsError;
}

async function removeApp(row) {
  if (row.status !== 'applied' && !confirm(`Remove ${row.title} at ${row.company} from your applications? Its status is "${row.status}".`)) return;
  try { await callApps({action:'remove', key:row.key}); } catch (e) { appsError = e.message; }
  repaintMarks(); renderApps();
}

function renderApps() {
  const n = (APPS || []).length;
  $('vapps').textContent = n ? `Applications (${n})` : 'Applications';
  const pending = Object.entries(store.marks).filter(([, m]) => m.applied && !m.tracked), waiting = pending.length;
  const counts = STATUSES.map(([v, name]) => [name, (APPS || []).filter(a => a.status === v).length]).filter(([, c]) => c);
  if (!LOCAL) {  // another address has its own browser storage, so hand its applied marks over in the link
    const hand = waiting ? '#applied=' + encodeURIComponent(JSON.stringify(pending.map(([key, m]) => ({key, ...m.app})))) : '';
    $('apps').innerHTML = `<h2>My applications</h2><p>The table is kept by huntr on your PC. Start huntr with <b>run.bat</b>, then
      <a href="${esc(SERVER + '/portal/index.html' + hand)}">open your applications</a>${waiting ? ` to add the ${waiting} job${waiting > 1 ? 's' : ''} you marked applied here` : ''}.</p>`;
    return;
  }
  const err = appsError;
  $('apps').innerHTML = `<h2>My applications</h2>
    <div class="small">${counts.map(([name, c]) => `${c} ${name.toLowerCase()}`).join(' · ')}</div>
    <p class="err" id="appmsg" role="alert">${esc(err)}${err && waiting ? ` ${waiting} job${waiting > 1 ? 's' : ''} marked applied will be added then.` : ''}</p>` +
    (n ? `<div class="wrap"><table><thead><tr><th>Sr. no.</th><th>Company</th><th>Job role</th><th>Zone</th><th>Status</th><th>Date applied</th><th><span class="small">Remove</span></th></tr></thead><tbody>${APPS.map((a, i) => `
      <tr data-key="${esc(a.key)}"><td class="num">${i + 1}</td><td>${esc(a.company)}</td>
      <td>${a.url ? `<a href="${esc(safeUrl(a.url))}" target="_blank" rel="noopener">${esc(a.title)}</a>` : esc(a.title)}</td>
      <td>${a.zone ? `<span class="sw" style="background:${COLOR[a.zone] || '#94a3b8'}"></span>${esc(a.zone)}` : ''}</td>
      <td><select data-f="status" data-v="${esc(a.status)}" aria-label="Status for ${esc(a.title)} at ${esc(a.company)}">${STATUSES.map(([v, name]) => `<option value="${v}"${v === a.status ? ' selected' : ''}>${name}</option>`).join('')}</select></td>
      <td><input type="date" data-f="date_applied" value="${esc(a.date_applied)}" aria-label="Date applied for ${esc(a.title)} at ${esc(a.company)}"></td>
      <td><button class="linkbtn" data-rm aria-label="Remove ${esc(a.title)} at ${esc(a.company)}">Remove</button></td></tr>`).join('')}</tbody></table></div>`
    : err ? '' : '<p>Nothing here yet. Open a posting and click <b>Applied</b> to add it.</p>');
}
const rowOf = e => (APPS || []).find(a => a.key === e.target.closest('tr').dataset.key);
$('apps').addEventListener('change', async e => {
  const f = e.target.dataset.f; if (!f) return;
  const row = rowOf(e);
  try {
    await callApps({action:'update', key:row.key, [f]:e.target.value});
    if (f === 'status') { renderApps(); [...$('apps').querySelectorAll('tr')].find(t => t.dataset.key === row.key)?.querySelector('select').focus(); }
    else $('appmsg').textContent = '';
  } catch (x) { e.target.value = row[f]; $('appmsg').textContent = 'Not saved. ' + x.message; }
});
$('apps').addEventListener('click', e => { if ('rm' in e.target.dataset) removeApp(rowOf(e)); });

// ---------- resume tailor
let tailorState = null;
function closeTailor() { $('tailor').classList.remove('on'); }
$('tclose').onclick = closeTailor;
$('tailor').addEventListener('click', e => { if (e.target.id === 'tailor') closeTailor(); });

const zslug = z => z.replace(/[^A-Za-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 40);
async function openTailor(j) {
  $('tailor').classList.add('on');
  $('tjob').textContent = `${j.title} · ${j.company} · ${j.zone}`;
  if (!LOCAL) {
    const f = `../output/resumes/zones/Rangari_Amey_${zslug(j.zone)}`;
    $('tbody').innerHTML = location.protocol === 'file:'
      ? `<p>Ready-made ${esc(j.zone)} resume: <a class="apply" href="${f}.docx">Download .docx</a><a class="apply" href="${f}.pdf">PDF</a></p>
         <p class="small">To tailor it to this posting, start huntr with <b>run.bat</b> (or open <a href="${SERVER}/portal/index.html">${SERVER}</a> if it is already running).</p>`
      : `<p>Resumes are made by huntr on your PC. Double-click <b>run.bat</b>, or if it is already running open
         <a href="${SERVER}/portal/index.html">${SERVER}</a>, then click Tailor my resume again.</p>`;
    return;
  }
  $('tbody').innerHTML = '<p class="small">Loading…</p>';
  let st = {}, desc = {description: j.snippet || '', source: 'short snippet only'};
  try {
    [st, desc] = await Promise.all([fetch('/api/status').then(r => r.json()), fetch('/api/description?key=' + encodeURIComponent(j.key)).then(r => r.ok ? r.json() : desc)]);
  } catch (e) {
    $('tbody').innerHTML = '<p>huntr is not running. Double-click <b>run.bat</b> and try again.</p>'; return;
  }
  if (!st.master) { $('tbody').innerHTML = '<p>Your master resume is missing: put master_resume.json and template.docx in config/resume (see README).</p>'; return; }
  tailorState = {job: j};
  $('tbody').innerHTML = `
    <h3 style="margin-top:14px">Ready-made ${esc(j.zone)} resume</h3>
    <div id="tzone" class="small">Preparing…</div>
    <h3 style="margin-top:18px">Tailor it to this posting</h3>
    <p class="small">Starts from the ${esc(j.zone)} wording, then picks and orders your projects, skills and coursework for this posting and names the role in the summary. Uses only what is in your resume and CV. Posting text: ${esc(desc.source)}. ${desc.source === 'short snippet only' ? '<b>Paste the full posting below for a much better match.</b>' : 'Edit it if needed.'}</p>
    <label for="tdesc" class="small">Job posting</label>
    <textarea id="tdesc">${esc(desc.description)}</textarea>
    ${st.ai ? '<div class="row2"><label class="row"><input type="checkbox" id="tai"> Also rewrite the lines for this exact posting with Claude (uses your API key)</label></div>' : ''}
    <button class="btn primary" id="tgo">Tailor to this posting</button>
    <div id="tout" aria-live="polite"></div>`;
  $('tgo').onclick = runTailor;
  fetch('/api/zone?zone=' + encodeURIComponent(j.zone)).then(r => r.json()).then(z => {
    if (z.error) throw new Error(z.error);
    $('tzone').innerHTML = `<a class="apply" href="${esc(z.docx_url)}">Download .docx</a>${z.pdf_url ? `<a class="apply" href="${esc(z.pdf_url)}">PDF</a>` : ''}
      <div>Projects: ${esc(z.projects.map(t => t.split(' — ')[0]).join(', '))}${z.zone !== j.zone ? ` (general resume; no ready-made one for ${esc(j.zone)})` : ''}</div>`;
  }).catch(e => { $('tzone').textContent = 'Could not prepare it: ' + e.message; });
}

async function runTailor() {
  const b = $('tgo'), ai = !!($('tai') && $('tai').checked);
  b.disabled = true; b.textContent = ai ? 'Working… (about a minute with Claude)' : 'Working…';
  $('tout').innerHTML = '';
  try {
    const r = await fetch('/api/tailor', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({key: tailorState.job.key, description: $('tdesc').value, ai})});
    const rep = await r.json();
    if (!r.ok) throw new Error(rep.error || r.statusText);
    const mm = mark(tailorState.job.key); mm.resume = rep.docx; mm.saved = true; save();
    const diff = c => `<div class="diff"><div class="small">${esc(c.id)}</div><div class="old">${esc(c.before)}</div><div class="new">${esc(c.after)}</div></div>`;
    const rej = c => `<div class="diff"><div class="small">${esc(c.id)}: kept your original because ${esc(c.why.join('; '))}</div><div class="old">${esc(c.proposed)}</div></div>`;
    $('tout').innerHTML = `
      <p style="margin-top:14px"><a class="apply" href="${esc(rep.docx_url)}">Download .docx</a>${rep.pdf_url ? `<a class="apply" href="${esc(rep.pdf_url)}">Download PDF</a>` : ''}
      <span class="small">${rep.pages ? rep.pages + ' page' + (rep.pages > 1 ? 's' : '') : 'Page count not checked (no Word or LibreOffice found)'} · saved in output/resumes</span></p>
      <p class="small">Wording: ${esc(rep.wording)}</p>
      ${rep.ai.note ? `<p class="small" style="color:#ffcf8a">Claude: ${esc(rep.ai.note)}</p>` : ''}
      <h3 style="margin-top:12px">Projects, in this order</h3>
      <ol>${rep.projects_used.map(p => `<li>${esc(p.title)} <span class="small">matches ${esc(p.matches.join(', '))}</span></li>`).join('')}</ol>
      <p class="small">Left out: ${esc(rep.projects_left_out.map(p => p.title.split(' — ')[0]).join(', '))}</p>
      <p class="small">Posting focus: ${esc(rep.posting_focus.join(', '))} · Skills order: ${esc(rep.skills_order.join(', '))} · Coursework: ${esc(rep.coursework.join(', '))}</p>
      <h3 style="margin-top:12px">Summary</h3><p>${esc(rep.summary)}</p>
      ${rep.changes.length ? `<h3 style="margin-top:12px">Lines that differ from your resume (${rep.changes.length})</h3>${rep.changes.map(diff).join('')}` : ''}
      ${rep.rejected_rewrites.length ? `<h3 style="margin-top:12px">Rewrites thrown out by the fact check (${rep.rejected_rewrites.length})</h3>${rep.rejected_rewrites.map(rej).join('')}` : ''}`;
  } catch (e) {
    $('tout').innerHTML = `<p style="color:#ffb0b0">Could not make the resume: ${esc(e.message)}</p>`;
  }
  b.disabled = false; b.textContent = 'Make again';
}

// ---------- header figures
function updateFigs() {
  const s = D.stats, ex = Object.entries(s).filter(([k]) => k.startsWith('excluded:')).reduce((a, [, v]) => a + v, 0);
  const applied = Object.values(store.marks).filter(m => m.applied).length;
  const nNew = D.jobs.filter(isNew).length;
  const ago = D.generated_ts ? Math.max(0, Math.round((NOW / 1000 - D.generated_ts) / 3600)) : null;
  $('figs').innerHTML = `<span><b>${nNew}</b>new since last visit</span><span><b>${current.length}</b>shown</span><span><b>${D.jobs.length}</b>eligible</span>` +
    `<span><b>${(s.postings_scanned || 0).toLocaleString()}</b>postings scanned</span><span><b>${(s.boards_live || 0).toLocaleString()}</b>employer boards</span>` +
    `<span><b>${ex.toLocaleString()}</b>filtered out for clearance, citizenship, sponsorship, seniority or age</span>` + (applied ? `<span><b>${applied}</b>applied</span>` : '');
  const li = D.linkedin;
  $('linote').textContent = !li ? '' : li.disabled ? 'LinkedIn search is switched off: LinkedIn refused scripted access twice. LinkedIn jobs still arrive through Google Jobs (JSearch).' : li.paused_until && li.paused_until * 1000 > NOW
    ? `LinkedIn paused until ${new Date(li.paused_until * 1000).toLocaleString()} because LinkedIn limited our searches. Other sources still update.`
    : li.last_result && li.last_result !== 'ok' ? `LinkedIn last run: ${li.last_result}.` : '';
  $('gen').textContent = `Last scan ${D.generated}${ago != null ? ` (${ago < 1 ? 'under an hour' : ago + (ago === 1 ? ' hour' : ' hours')} ago)` : ''}. Scans run at 8 AM and 8 PM on your PC.`;
}

// ---------- apply filters
function apply() {
  store.f = F; save(); paint();
  current = visible();
  updateFigs();
  renderList(current);
  if (G) G.graphData(graphData(current));
}

let typing;
$('filters').addEventListener('change', e => { if (e.target.id === 'sort') { F.sort = e.target.value; apply(); } });
$('filters').addEventListener('input', e => {
  if (e.target.id === 'myskills' || e.target.id === 'q') { clearTimeout(typing); F[e.target.id] = e.target.value; typing = setTimeout(apply, 250); return; }
  const t = e.target;
  if (t.dataset.zone) F.zones = [...document.querySelectorAll('[data-zone]:checked')].map(x => x.dataset.zone);
  else if (t.dataset.level) F.levels = [...document.querySelectorAll('[data-level]:checked')].map(x => x.dataset.level);
  else if (t.type === 'checkbox') F[t.id] = t.checked;
  else if (t.type === 'range') F[t.id] = +t.value;
  else F[t.id] = t.value;
  apply();
});
$('zall').onclick = () => { F.zones = ZONES.slice(); apply(); };
$('znone').onclick = () => { F.zones = []; apply(); };
$('reset').onclick = () => { F = Object.assign({}, defaults, {zones:ZONES.slice(), myskills:F.myskills}); apply(); };
function setView(v) {  // v3d, vlist or vapps
  for (const id of ['v3d','vlist','vapps']) $(id).setAttribute('aria-pressed', id === v);
  $('list').classList.toggle('on', v === 'vlist');
  $('apps').classList.toggle('on', v === 'vapps');
  document.querySelector('main').classList.toggle('wide', v === 'vapps');   // filters don't apply to the table
  document.body.classList.toggle('appsview', v === 'vapps');
  $('hint').style.display = v === 'v3d' ? '' : 'none';
  if (v === 'vapps') { closeJob(); syncApps(); }
}
for (const id of ['v3d','vlist','vapps']) $(id).onclick = () => setView(id);
$('ftoggle').onclick = () => { const on = $('filters').classList.toggle('on'); $('ftoggle').setAttribute('aria-pressed', on); };

paint();
try { initGraph(); } catch (e) { $('loading').textContent = '3D view unavailable in this browser; showing the list.'; $('vlist').click(); }
apply();
renderApps();
if (LOCAL && location.hash.startsWith('#applied=')) {  // applied marks handed over from a page opened without the server
  try {
    for (const {key, ...app} of JSON.parse(decodeURIComponent(location.hash.slice(9)))) { const m = mark(key); if (!m.applied) { m.applied = true; m.app = app; } }
    save();
  } catch (e) {}
  history.replaceState(null, '', location.pathname);
  setView('vapps');
} else syncApps();
}
