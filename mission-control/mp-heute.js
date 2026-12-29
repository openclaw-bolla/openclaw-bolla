// Heute-Karte + Suche über alles. Gemeinsam für MP (index.html) und mmp (mobile.html). Daten: scripts/mp_heute.py
(function () {
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const mobil = !document.getElementById('page-dashboard');
  const ICON = {Seite:'📄', Offen:'📌', Erledigt:'✅', Termin:'📅', Geburtstag:'🎂', Projekt:'📁', Notiz:'📝', Makler:'🏡', 'Gedächtnis':'🧠'};
  const css = document.createElement('style');
  css.textContent = `
  .mh{--k:${mobil ? 'var(--card)' : '#1e0a2d'};--k2:${mobil ? 'var(--bg)' : '#2d0f41'};--t:${mobil ? 'var(--text)' : '#fff'};--d:${mobil ? 'var(--text2)' : '#c4b8d4'};--l:${mobil ? 'rgba(128,128,128,.3)' : '#5a3470'};color:var(--t);font-size:16px;line-height:1.4}
  .mh-karte{background:var(--k);border:1px solid var(--l);border-left:6px solid #f59e0b;border-radius:10px;padding:14px 18px;margin-bottom:14px}
  .mh-kopf{display:flex;justify-content:space-between;align-items:center;gap:10px;font-size:19px;font-weight:600;margin-bottom:6px}
  .mh-spalten{display:flex;flex-wrap:wrap;gap:4px 32px}.mh-spalten>div{flex:1 1 300px;min-width:0}
  .mh-z{display:flex;gap:10px;align-items:flex-start;padding:6px 0;overflow-wrap:anywhere}
  .mh-z small,.mh-d{color:var(--d);font-size:14px;display:block}
  ${mobil ? '' : '.mh-geb{font-size:26px;font-weight:600;line-height:1.25;gap:14px;align-items:center}.mh-geb>span{font-size:40px;line-height:1}.mh-z.mh-geb small{font-size:18px;font-weight:400}'}
  .mh-hak{flex:none;width:30px;height:30px;border-radius:8px;border:2px solid var(--d);background:var(--k2);color:var(--t);font-size:17px;cursor:pointer;padding:0}
  .mh-weg{opacity:.55;text-decoration:line-through}
  .mh-link{background:none;border:0;color:${mobil ? 'var(--accent)' : '#ff8fb3'};font:inherit;font-size:15px;cursor:pointer;padding:4px 0;text-align:left}
  .mh-rot{background:#7f1d1d;color:#fff;border-radius:8px;padding:8px 12px;margin:6px 0}
  .mh-such{width:100%;box-sizing:border-box;font:inherit;font-size:18px;padding:12px 14px;border-radius:10px;border:1px solid var(--l);background:var(--k2);color:var(--t)}
  #mh-ov{position:fixed;inset:0;z-index:9000;background:rgba(0,0,0,.75);display:none;justify-content:center;align-items:flex-start;padding:7vh 12px 12px}
  #mh-ov.auf{display:flex}
  .mh-fen{background:var(--k);border:1px solid var(--l);border-radius:14px;padding:16px;width:min(760px,100%);max-height:84vh;display:flex;flex-direction:column;box-sizing:border-box}
  .mh-liste{overflow-y:auto;margin-top:10px}
  .mh-tr{display:block;width:100%;text-align:left;background:none;border:0;border-top:1px solid var(--l);color:var(--t);font:inherit;padding:10px 6px;cursor:pointer;overflow-wrap:anywhere}
  .mh-tr:hover,.mh-tr.an{background:var(--k2)}
  .mh-voll{white-space:pre-wrap;font-size:15px;padding:8px 10px;background:var(--k2);border-radius:8px;overflow-wrap:anywhere}
  #mh-knopf{background:#2d0f41;border:1px solid #5a3470;border-radius:8px;color:#fff;font:inherit;font-size:15px;padding:5px 14px;cursor:pointer;white-space:nowrap}
  @media(max-width:768px){#mh-knopf span{display:none}}`;
  document.head.appendChild(css);

  const gehe = seite => { if (mobil) location.href = '/jobs'; else showPage(seite); };

  // ---------- Heute ----------
  let sig = '';
  async function heute(neu) {
    const el = document.getElementById('mh-heute');
    if (!el) return;
    let d;
    try {
      const r = await fetch('/api/heute', {cache: 'no-store'});
      if (!r.ok) throw 0;
      d = await r.json();
    } catch (e) {
      if (!sig) el.innerHTML = '<div class="mh"><div class="mh-karte">⚠️ „Heute“ ist gerade nicht erreichbar.</div></div>';
      return;
    }
    const s = JSON.stringify(d);
    if (s === sig && !neu) return;
    sig = s;
    const termin = t => `<div class="mh-z"><span>📅</span><div>${esc(t.titel)}<small>${t.tag}${t.zeit ? ', ' + t.zeit + ' Uhr' : ''}${t.ort ? ' · ' + esc(t.ort) : ''}</small></div></div>`;
    const geb = g => `<div class="mh-z mh-geb"><span>🎂</span><div>${esc(g.name)}${g.alter ? ' wird ' + esc(g.alter) : ''}<small>${g.tag}</small></div></div>`;
    const links = d.geburtstage.map(geb).join('') + d.termine.map(termin).join('') ||
      `<div class="mh-z mh-d">${d.kalender_ok ? 'Heute und morgen keine Termine.' : '⚠️ Kalender gerade nicht erreichbar.'}</div>`;
    const rechts = d.punkte.map(p => `<div class="mh-z"><button class="mh-hak" data-id="${esc(p.id)}" title="Erledigt" aria-label="Erledigt"></button><div>${esc(p.titel)}<small>${esc(p.gruppe)}${p.frist ? ' · mit Frist' : ''}</small></div></div>`).join('') ||
      '<div class="mh-z mh-d">Nichts Dringendes 👌</div>';
    el.innerHTML = `<div class="mh"><div class="mh-karte"><div class="mh-kopf"><span>🔥 Heute wichtig</span></div>` +
      (d.stoerungen.length ? `<div class="mh-rot">⚠️ ${d.stoerungen.map(x => esc(x.titel)).join(' · ')}</div>` : '') +
      `<div class="mh-spalten"><div>${rechts}</div><div>${links}</div></div>` +
      `<button class="mh-link" data-jobs>${d.mehr ? d.mehr + ' weitere dringende und ' : ''}alle offenen Punkte ansehen →</button></div></div>`;
  }
  document.addEventListener('click', async ev => {
    if (ev.target.closest('[data-jobs]')) return gehe('jobs');
    const b = ev.target.closest('.mh-hak');
    if (!b || b.disabled) return;
    b.disabled = true;
    try {
      const r = await fetch('/api/offen/toggle', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id: b.dataset.id})});
      if (!r.ok) throw 0;
      const weg = b.nextElementSibling.classList.toggle('mh-weg');
      b.textContent = weg ? '✓' : '';
      b.title = weg ? 'Doch noch offen' : 'Erledigt';
    } catch (e) { b.textContent = '⚠️'; }
    b.disabled = false;
  });
  // Nicht neu zeichnen, solange etwas abgehakt dasteht: so bleibt Zeit zum Zurücknehmen
  setInterval(() => { if (document.getElementById('mh-heute')?.offsetParent && !document.querySelector('#mh-heute .mh-weg')) heute(); }, 120000);

  // ---------- Suche ----------
  let uhr, lauf = 0, treffer = [], an = -1;
  function seiten(q) {
    if (mobil) return [];
    const w = q.toLowerCase().split(/\s+/), aus = [];
    document.querySelectorAll('.nav-item[data-page]').forEach(n => {
      const t = n.querySelector('span:nth-child(2)')?.textContent.trim() || '';
      if (w.every(x => (t + ' ' + n.dataset.page).toLowerCase().includes(x))) aus.push({art: 'Seite', titel: t, text: 'Seite öffnen', seite: n.dataset.page});
    });
    (typeof ARCHIV_ITEMS !== 'undefined' ? ARCHIV_ITEMS : []).forEach(a => {
      const t = a.title || a.titel || a.label || '';
      if (t && w.every(x => t.toLowerCase().includes(x))) aus.push({art: 'Seite', titel: t, text: 'Im Archiv', seite: 'archiv'});
    });
    return aus.slice(0, 6);
  }
  function zeichne(wo, liste, hinweis) {
    treffer = liste; an = -1;
    wo.innerHTML = liste.map((t, i) => `<button class="mh-tr" data-i="${i}">${ICON[t.art] || '•'} ${esc(t.titel)}<span class="mh-d">${esc(t.art)}${t.text ? ' · ' + esc(t.text) : ''}</span></button>`).join('') +
      (hinweis ? `<div class="mh-d" style="padding:10px 6px">${hinweis}</div>` : '');
  }
  async function suche(q, wo) {
    const nr = ++lauf;
    q = q.trim();
    if (q.length < 2) return zeichne(wo, [], '');
    const s = seiten(q);
    zeichne(wo, s, 'Suche …');
    try {
      const r = await fetch('/api/suche?q=' + encodeURIComponent(q), {cache: 'no-store'});
      if (!r.ok) throw 0;
      const d = await r.json();
      if (nr !== lauf) return;
      const alle = s.concat(d.treffer), rest = d.gesamt - d.treffer.length;
      zeichne(wo, alle, !alle.length ? 'Nichts gefunden.' : rest > 0 ? rest + ' weitere Treffer; ein Wort mehr grenzt es ein.' : '');
    } catch (e) { if (nr === lauf) zeichne(wo, s, '⚠️ Suche gerade nicht erreichbar.'); }
  }
  function waehle(knopf) {
    const t = treffer[knopf.dataset.i];
    if (!t) return;
    if (t.voll || mobil || !t.seite) {
      const da = knopf.nextElementSibling;
      if (da && da.classList.contains('mh-voll')) return da.remove();
      const v = document.createElement('div');
      v.className = 'mh-voll';
      v.textContent = t.voll || t.text || t.titel;
      if (t.seite === 'jobs') {
        const l = document.createElement('button');
        l.className = 'mh-link'; l.style.display = 'block'; l.textContent = 'In den Jobs öffnen →';
        l.onclick = () => { zu(); gehe('jobs'); };
        v.appendChild(l);
      }
      return knopf.after(v);
    }
    zu(); gehe(t.seite);
  }
  function verdrahte(feld, wo) {
    feld.addEventListener('input', () => { clearTimeout(uhr); uhr = setTimeout(() => suche(feld.value, wo), 250); });
    feld.addEventListener('keydown', e => {
      const k = [...wo.querySelectorAll('.mh-tr')];
      if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && k.length) {
        e.preventDefault();
        an = (an + (e.key === 'ArrowDown' ? 1 : -1) + k.length) % k.length;
        k.forEach((x, i) => x.classList.toggle('an', i === an));
        k[an].scrollIntoView({block: 'nearest'});
      } else if (e.key === 'Enter' && k.length) { e.preventDefault(); waehle(k[Math.max(an, 0)]); }
    });
    wo.addEventListener('click', e => { const b = e.target.closest('.mh-tr'); if (b) waehle(b); });
  }
  let ov;
  function zu() { if (ov) ov.classList.remove('auf'); }
  function auf() { ov.classList.add('auf'); const f = ov.querySelector('input'); f.focus(); f.select(); }

  function start() {
    const platz = document.getElementById('mh-heute');
    if (mobil) {
      const s = document.getElementById('mh-suche');
      if (s) {
        s.innerHTML = '<div class="mh"><input class="mh-such" type="search" placeholder="🔍 Alles durchsuchen …" autocomplete="off"><div class="mh-liste"></div></div>';
        verdrahte(s.querySelector('input'), s.querySelector('.mh-liste'));
      }
      return;
    }
    if (platz) heute();
    ov = document.createElement('div');
    ov.id = 'mh-ov'; ov.className = 'mh';
    ov.innerHTML = '<div class="mh-fen"><input class="mh-such" type="search" placeholder="Seiten, offene Punkte, Termine, Projekte, Notizen …" autocomplete="off"><div class="mh-liste"></div></div>';
    document.body.appendChild(ov);
    verdrahte(ov.querySelector('input'), ov.querySelector('.mh-liste'));
    ov.addEventListener('mousedown', e => { if (e.target === ov) zu(); });
    document.getElementById('mh-knopf')?.addEventListener('click', auf);
    document.addEventListener('keydown', e => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); ov.classList.contains('auf') ? zu() : auf(); }
      else if (e.key === 'Escape' && ov.classList.contains('auf')) zu();
    });
  }
  window.MPHeute = {laden: heute};
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();

// Internationale Ortssuche fürs Wetter (Chris 29.12.2026), gemeinsam für MP (index.html) und Handy (mobile.html).
// Quelle: Open-Meteo Geocoding, kostenlos, ohne Schlüssel. Zuletzt gewählte Orte liegen im Browser.
(function () {
  const KEY = 'wetterOrte', MAX = 6;
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const norm = s => String(s || '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');
  const flagge = cc => /^[A-Z]{2}$/.test(cc || '') ? String.fromCodePoint(...[...cc].map(c => 127397 + c.charCodeAt(0))) : '🌍';
  const gemerkt = () => { try { const a = JSON.parse(localStorage.getItem(KEY)); return Array.isArray(a) ? a : []; } catch (e) { return []; } };
  const speichern = a => { try { localStorage.setItem(KEY, JSON.stringify(a.slice(0, MAX))); } catch (e) {} };

  async function suchen(text) {
    // "Paris, Texas": gesucht wird der erste Teil, der Rest filtert nach Land/Region
    const [name, ...rest] = text.split(',').map(t => t.trim()).filter(Boolean);
    if (!name || name.length < 2) return [];
    const r = await fetch('https://geocoding-api.open-meteo.com/v1/search?language=de&format=json&count=' + (rest.length ? 50 : 8) + '&name=' + encodeURIComponent(name));
    if (!r.ok) throw new Error('HTTP ' + r.status);
    let L = ((await r.json()).results || []).map(o => ({
      name: o.name, sub: [o.admin1 !== o.name ? o.admin1 : '', o.country].filter(Boolean).join(', '),
      cc: o.country_code, lat: o.latitude, lon: o.longitude }));
    if (rest.length) L = L.filter(o => rest.every(t => norm(o.sub + ' ' + o.cc).includes(norm(t))));
    return L.slice(0, 8);
  }

  function mount(el, onWahl) {
    if (!el || el.dataset.fertig) return;
    el.dataset.fertig = '1';
    el.innerHTML = `<style>
      .ws-feld{width:100%;box-sizing:border-box;font:inherit;font-size:16px;padding:11px 14px;border-radius:12px;border:1px solid var(--border,var(--sep,#8886));background:var(--card,#fff);color:var(--bright,var(--text,inherit))}
      .ws-liste:not(:empty){margin-top:6px;border:1px solid var(--border,var(--sep,#8886));border-radius:12px;overflow:hidden;background:var(--card,#fff)}
      .ws-liste button{display:block;width:100%;text-align:left;font:inherit;font-size:16px;padding:11px 14px;border:0;background:none;color:var(--bright,var(--text,inherit));cursor:pointer}
      .ws-liste button+button{border-top:1px solid var(--border,var(--sep,#8886))}
      .ws-liste button:hover,.ws-liste button.an{background:rgba(129,140,248,.2)}
      .ws-liste small{font-size:14px;opacity:.75}.ws-info{font-size:15px;padding:11px 14px;opacity:.8}
      .ws-orte{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}
      .ws-orte button{font:inherit;font-size:14px;padding:7px 13px;border-radius:18px;border:1px solid var(--border,var(--sep,#8886));background:var(--card,#fff);color:var(--bright,var(--text,inherit));cursor:pointer}
    </style><input class="ws-feld" type="search" placeholder="🔍 Ort weltweit suchen …" aria-label="Ort suchen" autocomplete="off"><div class="ws-liste"></div><div class="ws-orte"></div>`;
    const feld = el.querySelector('input'), liste = el.querySelector('.ws-liste'), orte = el.querySelector('.ws-orte');
    let treffer = [], an = 0, timer, lauf = 0;
    const chips = () => { orte.innerHTML = gemerkt().map((o, i) => `<button data-c="${i}">${flagge(o.cc)} ${esc(o.name)}</button>`).join(''); };
    const zu = () => { lauf++; clearTimeout(timer); treffer = []; liste.innerHTML = ''; };
    const zeigen = () => { liste.innerHTML = treffer.map((o, i) => `<button data-t="${i}" class="${i === an ? 'an' : ''}">${flagge(o.cc)} <b>${esc(o.name)}</b> <small>${esc(o.sub)}</small></button>`).join(''); };
    const waehle = o => {
      if (!o) return;
      speichern([o, ...gemerkt().filter(x => x.lat !== o.lat || x.lon !== o.lon)]);
      zu(); feld.value = ''; feld.blur(); chips(); onWahl(o);
    };
    const los = async sofort => {
      const n = ++lauf;
      try {
        const L = await suchen(feld.value);
        if (n !== lauf) return;
        treffer = L; an = 0;
        if (sofort && L.length) return waehle(L[0]);
        if (L.length) zeigen(); else liste.innerHTML = '<div class="ws-info">Kein Ort gefunden</div>';
      } catch (e) { if (n === lauf) { treffer = []; liste.innerHTML = '<div class="ws-info">⚠️ Ortssuche gerade nicht erreichbar</div>'; } }
    };
    feld.addEventListener('input', () => { zu(); if (feld.value.trim().length >= 2) timer = setTimeout(los, 300); });
    feld.addEventListener('keydown', e => {
      if (e.key === 'Enter') { e.preventDefault(); if (treffer.length) waehle(treffer[an]); else if (feld.value.trim().length >= 2) { clearTimeout(timer); los(true); } }
      else if (e.key === 'Escape') zu();
      else if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && treffer.length) { e.preventDefault(); an = (an + (e.key === 'ArrowDown' ? 1 : -1) + treffer.length) % treffer.length; zeigen(); }
    });
    liste.addEventListener('click', e => { const b = e.target.closest('[data-t]'); if (b) waehle(treffer[+b.dataset.t]); });
    orte.addEventListener('click', e => { const b = e.target.closest('[data-c]'); if (b) waehle(gemerkt()[+b.dataset.c]); });
    chips();
  }
  window.WetterSuche = { mount, flagge, esc };
})();
