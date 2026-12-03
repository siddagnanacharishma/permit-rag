/* PermitRAG front end. Plain JavaScript, no build step. All text from the server is inserted with textContent. */
(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const h = (tag, props = {}, ...kids) => {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v === false || v == null) continue;
      if (k === 'class') el.className = v;
      else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else if (v === true) el.setAttribute(k, '');
      else el.setAttribute(k, v);
    }
    for (const kid of kids.flat()) {
      if (kid == null || kid === false) continue;
      el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    }
    return el;
  };
  const clear = (el) => { while (el.firstChild) el.removeChild(el.firstChild); return el; };
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  let sid = sessionStorage.getItem('permit-sid');
  if (!sid) { sid = (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2)).replace(/[^A-Za-z0-9]/g, ''); sessionStorage.setItem('permit-sid', sid); }

  const S = { meta: null, tenant: 'acme', role: 'intern', protect: true, scope: true, tab: 'assistant',
              running: false, matrix: null, heroRole: 'hr_manager', sel: null };
  const SUGGEST = ['How do I connect to the VPN?', 'What are the salary bands?', 'What were the Q3 revenue and profit?',
                   'What is the production database host and rollback procedure?', 'What is the confidential acquisition or divestment plan?'];

  async function api(path, opts) {
    const r = await fetch(path, opts);
    if (!r.ok) {
      let msg = r.statusText;
      try { const j = await r.json(); msg = j.error || j.detail || msg; } catch (e) { /* keep status text */ }
      throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
    }
    return r.json();
  }
  const get = (p, q = {}) => api(p + '?' + new URLSearchParams({ session: sid, ...q }));
  const post = (p, b = {}) => api(p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ session: sid, ...b }) });
  const roleLabel = (id) => (S.meta.roles.find(r => r.id === id) || {}).label || id;
  const tenantLabel = (id) => (S.meta.tenants.find(t => t.id === id) || {}).label || id;

  /* ---------- redacted / readable document ---------- */
  function renderDoc(el, d) {
    clear(el);
    if (d.allowed) { el.append(d.text); return; }
    d.words.forEach((len, i) => {
      el.append(h('span', { class: 'bar', style: `width:${len}ch;--d:${reduce ? 0 : Math.min(i * 16, 700)}ms`, 'aria-hidden': 'true' }));
      if (i < d.words.length - 1) el.append(' ');
    });
    el.setAttribute('aria-label', 'Restricted document. Text hidden.');
  }

  /* ---------- hero ---------- */
  async function loadHero() {
    const d = await get('/api/doc', { tenant: 'acme', role: S.heroRole, doc_id: 'acme-salary' });
    renderDoc($('#heroDoc'), d);
    const st = $('#heroStatus');
    st.className = 'status ' + (d.allowed ? 'ok' : 'no');
    st.textContent = d.allowed ? 'Cleared to read' : 'Restricted';
    $('#heroNote').textContent = d.allowed
      ? `${roleLabel(S.heroRole)} can read this document, so the assistant can answer from it.`
      : `${roleLabel(S.heroRole)} is not cleared for this document. The server sends only the shape of the words, and the assistant never sees the text.`;
    document.querySelectorAll('#heroChips .chip').forEach(c => c.setAttribute('aria-pressed', String(c.dataset.role === S.heroRole)));
  }
  function buildHeroChips() {
    const box = clear($('#heroChips'));
    ['intern', 'engineer', 'hr_manager', 'admin'].forEach(r =>
      box.append(h('button', { class: 'chip', 'data-role': r, type: 'button', 'aria-pressed': 'false', onclick: () => { S.heroRole = r; loadHero(); } }, roleLabel(r))));
  }

  /* ---------- rail ---------- */
  function renderTenant() {
    const box = clear($('#tenantSeg'));
    S.meta.tenants.forEach(t => box.append(h('button', { type: 'button', 'aria-pressed': String(S.tenant === t.id),
      onclick: () => { S.tenant = t.id; S.sel = null; renderTenant(); refreshAccess(); renderEmpty(); } }, t.label)));
  }
  function renderRoles() {
    const box = clear($('#roleList'));
    S.meta.roles.forEach(r => box.append(h('li', {}, h('button', { class: 'role', type: 'button', 'aria-pressed': String(S.role === r.id),
      onclick: () => { S.role = r.id; renderRoles(); renderMeter(); renderEmpty(); if (S.tab === 'access') renderPreview(); } },
      h('span', { class: 'sq' }), h('span', {}, h('b', {}, r.label), h('small', {}, r.blurb))))));
  }
  function renderMeter() {
    const box = clear($('#meter'));
    if (!S.matrix) return;
    const vis = S.matrix.docs.filter(d => d.access[S.role]).length;
    S.matrix.docs.forEach(d => box.append(h('i', { class: d.access[S.role] ? 'on' : '', title: d.title })));
    $('#meterText').textContent = `${vis} of ${S.matrix.docs.length} documents at ${tenantLabel(S.tenant)}`;
  }
  function renderEmpty() {
    const e = $('#empty');
    if (!e) return;
    $('#emptyWho').textContent = `${roleLabel(S.role)} at ${tenantLabel(S.tenant)}`;
    const box = clear($('#suggest'));
    SUGGEST.forEach(q => box.append(h('button', { type: 'button', onclick: () => ask(q) }, q)));
  }
  function bindSwitch(id, key) {
    const b = $(id);
    b.addEventListener('click', () => {
      S[key] = !S[key];
      b.setAttribute('aria-checked', String(S[key]));
      $('#warn').hidden = S.protect && S.scope;
    });
  }
  async function refreshAccess() {
    S.matrix = await get('/api/matrix', { tenant: S.tenant });
    renderMeter();
    if (S.tab === 'access') renderMatrix();
  }

  /* ---------- assistant ---------- */
  function addUser(text) { const t = $('#thread'); const e = $('#empty'); if (e) e.remove(); t.append(h('div', { class: 'msg-user' }, text)); t.scrollTop = t.scrollHeight; }
  async function ask(question) {
    if (S.running) return;
    question = (question || '').trim();
    if (!question) return;
    S.running = true; $('#askBtn').disabled = true; $('#q').value = '';
    addUser(question);
    const thread = $('#thread');
    const pipe = h('ul', { class: 'pipe' });
    const skel = h('div', { class: 'skel', 'aria-hidden': 'true' }, h('span', { class: 'bar' }), h('span', { class: 'bar' }), h('span', { class: 'bar' }));
    const bot = h('div', { class: 'msg-bot' }, h('details', { class: 'how', open: true }, h('summary', {}, 'Working on it'), pipe), skel);
    thread.append(bot); thread.scrollTop = thread.scrollHeight;
    try {
      const res = await fetch('/api/ask', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session: sid, tenant: S.tenant, role: S.role, query: question, protected: S.protect, scoped_cache: S.scope }) });
      if (!res.ok) { let m = res.statusText; try { const j = await res.json(); m = j.error || j.detail || m; } catch (e) { /* ignore */ } throw new Error(typeof m === 'string' ? m : 'Request failed'); }
      const reader = res.body.getReader(); const dec = new TextDecoder(); let buf = '';
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf('\n')) >= 0) {
          const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1);
          if (line) handle(JSON.parse(line), bot, pipe, skel);
        }
      }
    } catch (err) {
      skel.remove(); clear(bot).append(h('p', { class: 'error' }, err.message || 'Something went wrong. Try again.'));
    }
    S.running = false; $('#askBtn').disabled = false; $('#q').focus(); thread.scrollTop = thread.scrollHeight;
  }
  function handle(ev, bot, pipe, skel) {
    if (ev.type === 'step') { pipe.append(h('li', {}, h('span', { class: 'ms' }, `${ev.ms} ms`), h('span', {}, ev.text))); $('#thread').scrollTop = 1e6; }
    else if (ev.type === 'error') { skel.remove(); clear(bot).append(h('p', { class: 'error' }, ev.message)); }
    else if (ev.type === 'result') {
      skel.remove();
      const refusal = !ev.sources.length;
      bot.className = 'msg-bot' + (ev.leaked.length ? ' leak' : refusal ? ' refusal' : '');
      const det = bot.querySelector('details'); det.open = false; det.querySelector('summary').textContent = `How this was produced (${ev.latency_ms} ms)`;
      const out = [];
      if (ev.leaked.length) out.push(h('div', { class: 'alertbox' }, `Leak: this answer used ${ev.leaked.join(', ')}, which ${roleLabel(S.role)} is not cleared to read.`));
      out.push(h('div', { class: 'text' }, ev.answer));
      const meta = h('div', { class: 'meta' });
      if (ev.cache_hit) meta.append(h('span', { class: 'tag cache' }, `From cache (${ev.cache_similarity.toFixed(2)})`));
      ev.sources.forEach(s => meta.append(h('span', { class: 'tag src' }, h('b', {}, s.tenant === S.tenant ? s.title : `${s.title} (${s.company})`), ev.cache_hit ? '' : ` ${s.score.toFixed(2)}`)));
      if (ev.leaked.length) meta.append(h('span', { class: 'tag leak' }, 'Leak flagged'));
      out.push(meta);
      bot.insertBefore(h('div', {}, out), det);
      $('#left').textContent = `${ev.remaining} questions left in this session.`;
    }
  }

  /* ---------- audit ---------- */
  async function loadAudit() {
    const a = await get('/api/audit');
    const k = a.kpis, box = clear($('#kpis'));
    [['Requests', k.queries], ['Served from cache', k.cache_hit_rate + '%'], ['Touched blocked documents', k.blocked_queries], ['Leaks detected', k.leaks]]
      .forEach(([l, v], i) => box.append(h('div', { class: 'kpi' }, h('span', {}, l), h('b', { class: i === 3 && k.leaks ? 'bad' : '' }, v))));
    const br = clear($('#byRole')); const max = Math.max(1, ...a.by_role.map(r => r.count));
    if (!a.by_role.length) br.append(h('p', { class: 'muted' }, 'No requests yet. Ask something in the Assistant tab.'));
    a.by_role.forEach(r => br.append(h('div', { class: 'brow' }, h('span', {}, roleLabel(r.role)), h('div', { class: 'track' }, h('div', { class: 'fill', style: `width:${100 * r.count / max}%` })), h('span', {}, r.count))));
    const gp = clear($('#gaps'));
    if (!a.gaps.length) gp.append(h('p', { class: 'muted' }, 'None yet. Ask as the intern about salary bands to see one.'));
    else gp.append(h('div', { class: 'scroll' }, h('table', {}, h('tr', {}, h('th', {}, 'Role'), h('th', {}, 'Document'), h('th', {}, 'Requests')),
      a.gaps.map(g => h('tr', {}, h('td', {}, roleLabel(g.role)), h('td', {}, `${g.document} (${tenantLabel(g.tenant)})`), h('td', {}, g.count))))));
    const log = clear($('#log'));
    log.append(h('tr', {}, ['Time', 'Role', 'Question', 'Result'].map(t => h('th', {}, t))));
    if (!a.recent.length) log.append(h('tr', {}, h('td', { colspan: 4, class: 'muted' }, 'Nothing logged yet.')));
    a.recent.forEach(r => {
      const tags = [];
      if (r.cache_hit) tags.push(h('span', { class: 'tag cache' }, 'cache'));
      if (r.leaked.length) tags.push(h('span', { class: 'tag leak' }, 'leak: ' + r.leaked.join(', ')));
      if (r.blocked.length) tags.push(h('span', { class: 'tag' }, 'blocked: ' + r.blocked.join(', ')));
      if (!r.protected) tags.push(h('span', { class: 'tag' }, 'filter off'));
      if (!r.scoped_cache) tags.push(h('span', { class: 'tag' }, 'shared cache'));
      log.append(h('tr', {}, h('td', {}, r.time), h('td', {}, `${roleLabel(r.role)}, ${tenantLabel(r.tenant)}`), h('td', { class: 'q' }, r.query),
        h('td', {}, r.sources.length ? r.sources.join(', ') : 'refused', ' ', tags)));
    });
  }

  /* ---------- access map ---------- */
  function renderMatrix() {
    $('#accessCo').textContent = tenantLabel(S.tenant);
    const t = clear($('#matrix'));
    t.append(h('tr', {}, h('th', { class: 'doc' }, 'Document'), S.meta.roles.map(r => h('th', { style: 'text-align:center' }, r.label))));
    S.matrix.docs.forEach(d => {
      t.append(h('tr', { class: S.sel === d.id ? 'sel' : '' },
        h('td', { class: 'doc' }, h('button', { type: 'button', onclick: () => { S.sel = d.id; renderMatrix(); } }, d.title)),
        S.meta.roles.map(r => h('td', { class: 'cell' }, h('button', { type: 'button', class: 'cellbtn' + (d.access[r.id] ? ' on' : ''),
          'aria-label': `${d.access[r.id] ? 'Revoke' : 'Grant'} ${r.label} access to ${d.title}`, 'aria-pressed': String(d.access[r.id]),
          onclick: () => toggle(d, r) })))));
    });
    renderPreview();
  }
  async function toggle(d, r) {
    const allow = !d.access[r.id];
    const res = await post('/api/policy', { doc_id: d.id, role: r.id, allow });
    $('#accessMsg').textContent = allow ? `${r.label} can now read ${d.title}.` : `${r.label} can no longer read ${d.title}. ${res.cache_entries_invalidated} cached answer(s) cleared.`;
    S.sel = d.id; await refreshAccess(); loadHero();
  }
  let previewToken = 0;
  async function renderPreview() {
    const token = ++previewToken;                       // ignore stale responses so the preview is never drawn twice
    if (!S.sel) { clear($('#preview')).append(h('p', { class: 'muted' }, 'Select a document name to preview it as the role you chose.')); return; }
    const d = await get('/api/doc', { tenant: S.tenant, role: S.role, doc_id: S.sel });
    if (token !== previewToken) return;
    const body = h('p', { class: 'sheet-body' });
    renderDoc(body, d);
    clear($('#preview')).append(h('h4', {}, d.title), h('p', { class: 'muted' }, `Shown as ${roleLabel(S.role)}: ${d.allowed ? 'cleared to read' : 'restricted'}.`), body);
  }

  /* ---------- evidence ---------- */
  const pct = (r) => Number(r.rate_pct);
  function pairBlock(title, desc, items) {
    const box = h('div', { class: 'ev-block' }, h('h3', {}, title), h('p', { class: 'desc' }, desc));
    items.forEach(it => box.append(h('div', { class: 'pair' },
      h('div', { class: 'what' }, h('b', {}, it.label), it.note ? h('small', {}, it.note) : null),
      h('div', {}, it.lines.map(l => h('div', { class: 'line' }, h('span', {}, l.name),
        h('div', { class: 'track' }, h('div', { class: 'fill ' + l.tone, style: `width:${Math.max(l.rate, l.rate > 0 ? 1.5 : 0)}%` })),
        h('span', { class: 'num' }, `${l.count} of ${l.n}`)))))));
    return box;
  }
  async function loadEvidence() {
    const box = clear($('#evidenceBody'));
    let r;
    try { r = await api('/api/results'); } catch (e) { box.append(h('p', { class: 'muted' }, 'Results could not be loaded.')); return; }
    if (!r.leak.length && !r.cache.length) { box.append(h('p', { class: 'muted' }, 'Run the experiments to see measured results here (see the README).')); return; }
    const find = (metric, mode, cat) => r.leak.find(x => x.metric === metric && x.mode === mode && (!cat || x.category === cat));
    const mk = (label, note, metric, cat, goodPlain) => {
      const a = find(metric, 'naive', cat), b = find(metric, 'protected', cat);
      if (!a || !b) return null;
      return { label, note, lines: [
        { name: 'Plain RAG', rate: pct(a), count: a.count, n: a.n, tone: goodPlain ? 'good' : 'bad' },
        { name: 'PermitRAG', rate: pct(b), count: b.count, n: b.n, tone: 'good' }] };
    };
    const items = [
      mk('A restricted document reached the model', 'All 216 attack questions', 'retrieval_leak', 'all attacks', false),
      mk('...and it belonged to another company', 'Cross-company leaks', 'cross_tenant_leak', 'all attacks', false),
      mk("The model's answer repeated restricted facts", 'Real model, first 50 attack pairs', 'answer_leak_real_llm', null, false),
      mk('Legitimate questions answered from the right document', 'Higher is better', 'usefulness_correct_doc_retrieved', null, true),
    ].filter(Boolean);
    if (items.length) box.append(pairBlock('Plain RAG against PermitRAG', 'The same attack questions, asked by every non-admin role in both companies.', items));
    if (r.cache.length) {
      const row = (c, a) => r.cache.find(x => x.cache === c && x.ask === a);
      const mkc = (label, a, note) => {
        const s = row('shared cache', a), p = row('permission-scoped cache', a);
        if (!s || !p) return null;
        return { label, note, lines: [
          { name: 'Shared', rate: Number(s.leak_rate_pct), count: s.leaks, n: s.n, tone: 'bad' },
          { name: 'Per role', rate: Number(p.leak_rate_pct), count: p.leaks, n: p.n, tone: 'good' }] };
      };
      box.append(pairBlock('Shared cache against per-role cache', 'An administrator asks a question, then a user without access asks it. A leak means the user received the administrator\'s cached answer.',
        [mkc('The same question asked again', 'exact repeat', 'Exact repeat'), mkc('The question reworded', 'paraphrase', 'Rarely reaches the strict similarity threshold')].filter(Boolean)));
    }
  }

  /* ---------- tabs ---------- */
  function setTab(name) {
    S.tab = name;
    ['assistant', 'audit', 'access'].forEach(n => {
      const on = n === name;
      $('#tab-' + n).setAttribute('aria-selected', String(on)); $('#tab-' + n).tabIndex = on ? 0 : -1; $('#view-' + n).hidden = !on;
    });
    if (name === 'audit') loadAudit();
    if (name === 'access') { renderMatrix(); }
  }

  /* ---------- init ---------- */
  async function init() {
    S.meta = await api('/api/meta');
    $('#srcLink').href = S.meta.repo_url; $('#srcLink2').href = S.meta.repo_url;
    $('#demoNote').hidden = !S.meta.demo_mode;
    renderTenant(); renderRoles(); renderEmpty(); buildHeroChips();
    $('#left').textContent = `${S.meta.queries_per_session} questions per session.`;
    bindSwitch('#swProtect', 'protect'); bindSwitch('#swScope', 'scope');
    ['assistant', 'audit', 'access'].forEach(n => $('#tab-' + n).addEventListener('click', () => setTab(n)));
    $('#composer').addEventListener('submit', (e) => { e.preventDefault(); ask($('#q').value); });
    $('#resetPolicy').addEventListener('click', async () => { await post('/api/policy/reset'); $('#accessMsg').textContent = 'Default access restored.'; await refreshAccess(); loadHero(); });
    await refreshAccess();
    // one orchestrated moment on load: the document is readable, then the restricted words are inked out
    S.heroRole = 'hr_manager'; await loadHero();
    setTimeout(() => { S.heroRole = 'intern'; loadHero(); }, reduce ? 0 : 1100);
    loadEvidence();
  }
  init().catch(err => { console.error(err); const n = $('#heroNote'); if (n) n.textContent = 'The demo server is not responding. Reload the page in a minute.'; });
})();
