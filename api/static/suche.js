/* Suche und Sammlung. Wird von index.html eingebunden. */

const S = s => document.querySelector(s);
let suchTimer = null, letzteTreffer = [];

function stern(w) { return w ? '★ ' + Number(w).toFixed(1) : ''; }

// Namen anklickbar machen -- ein Tipp zeigt alles von der Person
function namen(liste) {
  return (liste || '').split(', ').filter(Boolean)
    .map(n => `<a class="person" data-person="${n.replace(/"/g,'')}">${n}</a>`).join(', ');
}

function trefferKarte(f) {
  // Ungeprüfte Hüllen tauchen mit auf -- sie sind ja gescannt. Nur klar
  // gekennzeichnet, damit man weiß warum kein Regalplatz dabeisteht.
  const offen = f.bestaetigt === false;
  const wo = offen ? 'noch in der Prüfliste — bestätigen, dann bekommt sie einen Platz'
                   : (f.wo || 'noch nicht einsortiert');
  // In einer Box steht der Platz der HUELLE, nicht des einzelnen Films --
  // sonst sucht man Disc 3 an einem Platz, an dem nur die Box steht.
  const nachbarn = f.in_box
    ? `in der Box <b>${f.box_titel}</b> · Disc ${f.disc_nr}`
    : ((f.davor || f.danach)
        ? `zwischen <b>${f.davor || '—'}</b> und <b>${f.danach || '—'}</b>` : '');
  const specs = [f.medium && f.medium.toUpperCase(), f.aufloesung, f.seitenverhaeltnis,
                 f.laufzeit_min && f.laufzeit_min + ' Min'].filter(Boolean).join(' · ');
  const ton = f.ton ? `<div class="ton ${f.ton_strittig ? 'strittig' : ''}">${f.ton}
      ${f.ton_strittig ? '<span class="warnung">Zuordnung unklar — klärt nur der Rip</span>' : ''}</div>` : '';
  return `
  <article class="treffer${offen ? ' unbestaetigt' : ''}">
    <div class="poster">${f.poster_pfad
        ? `<img src="${f.poster_pfad}" loading="lazy" alt="">`
        : `<span class="kein">${(f.titel || f.produkttitel || '?')[0]}</span>`}</div>
    <div class="inhalt">
      <h3>${f.titel || f.produkttitel}${offen ? ' <span class="marke">ungeprüft</span>' : ''}</h3>
      <div class="unter">${[f.jahr, (f.genres || []).slice(0,3).join(', '), stern(f.tmdb_wertung)]
          .filter(Boolean).join(' · ')}</div>
      ${f.regie ? `<div class="unter klein">Regie ${namen(f.regie)}</div>` : ''}
      ${f.besetzung ? `<div class="unter klein">${namen(f.besetzung)}</div>` : ''}
      <div class="ort">
        <span class="zonecode">${f.in_box ? '□' : ''}${f.zone || '—'}</span>
        <div><b>${wo}</b>${nachbarn ? `<span>${nachbarn}</span>` : ''}</div>
      </div>
      <div class="unter klein">${specs}</div>
      ${ton}
      <div class="kartenknoepfe">
        <button data-korr-rid="${f.release_id}" data-titel="${(f.titel||'').replace(/"/g,'')}">Korrigieren</button>
        <button class="blog ${f.blog_status==='entwurf'?'an':''}"
                data-blog="${f.sammlung_id}">${f.blog_status==='entwurf'?'Blog-Entwurf':'Für Blog'}</button>
      </div>
    </div>
  </article>`;
}

async function suchen(q) {
  const ziel = S('#treffer');
  // Leeres Suchfeld = Cover-Wand. Sobald getippt wird, uebernimmt die
  // ausfuehrliche Trefferliste -- die zeigt Ton, Regie und Nachbarn.
  const wand = S('#wand'), kopf = S('#wandkopf');
  if (!q.trim()) {
    ziel.innerHTML = ''; S('#trefferZahl').textContent = '';
    if (wand) { wand.style.display = ''; kopf.style.display = ''; filmwand(); }
    return;
  }
  if (wand) { wand.style.display = 'none'; kopf.style.display = 'none'; }
  try {
    const r = await fetch(`/api/suche?q=${encodeURIComponent(q)}`);
    letzteTreffer = await r.json();
    S('#trefferZahl').textContent = letzteTreffer.length
      ? `${letzteTreffer.length} Treffer` : '';
    ziel.innerHTML = letzteTreffer.length
      ? letzteTreffer.map(trefferKarte).join('')
      : `<div class="leer">${q ? 'Nichts gefunden.' : 'Noch nichts in der Sammlung — erst bestätigen.'}</div>`;
  } catch (e) { ziel.innerHTML = `<div class="leer">Suche nicht erreichbar.</div>`; }
}

async function uebersicht() {
  try {
    const u = await (await fetch('/api/sammlung/uebersicht')).json();
    S('#zonen').innerHTML = u.zonen.map(z => {
      const p = z.fuellgrad !== null ? Math.round(z.fuellgrad * 100) : 0;
      const eng = z.fuellgrad !== null && z.ziel_fuellgrad !== null && z.fuellgrad > z.ziel_fuellgrad;
      return `<div class="zone">
        <div class="kopf"><b>${z.code}</b> ${z.name}<span>${z.standort}</span></div>
        <div class="balken"><i class="${eng ? 'eng' : ''}" style="width:${Math.min(p,100)}%"></i></div>
        <div class="fuss">${z.belegt} von ${z.plaetze} Plätzen${z.halter ? ` · ${z.halter} Halter` : ''}
          ${eng ? ' · <b class="warn">neuen Halter drucken</b>' : ''}</div>
      </div>`;
    }).join('');
    S('#gesamt').textContent = u.gesamt;
    S('#genres').innerHTML = u.genres.map(g =>
      `<span class="genrepill" data-g="${g.genre}">${g.genre} <b>${g.n}</b></span>`).join('');
  } catch {}
}

function suchInit() {
  const feld = S('#q');
  feld.addEventListener('input', () => {
    clearTimeout(suchTimer);
    suchTimer = setTimeout(() => suchen(feld.value), 220);
  });
  S('#genres').addEventListener('click', e => {
    const g = e.target.closest('.genrepill'); if (!g) return;
    feld.value = g.dataset.g; suchen(feld.value);
  });
  suchen(''); uebersicht();
}


/* ---------------- Korrigieren mit Blick auf die eigenen Fotos ------------- */
let korrRid = null, korrT = null;

async function korrigierenOeffnen(rid, titel) {
  korrRid = rid;
  S('#korrQ').value = titel || '';
  S('#korrTreffer').innerHTML = '';
  S('#korrFotos').innerHTML = '<div class="leer">Fotos werden geladen …</div>';
  S('#korrModal').classList.add('on');
  try {
    const fs = await (await fetch(`/api/release/${rid}/fotos`)).json();
    S('#korrFotos').innerHTML = fs.length
      ? fs.map(f => `<a href="/fotos/${f.pfad}">
           <img src="/fotos/${f.pfad}" loading="lazy"><span>${f.rolle}</span></a>`).join('')
      : '<div class="leer">Keine Fotos hinterlegt.</div>';
  } catch { S('#korrFotos').innerHTML = '<div class="leer">Fotos nicht ladbar.</div>'; }
  if (titel) tmdbSuchen(titel);
}

async function tmdbSuchen(q) {
  if (!q || q.trim().length < 2) { S('#korrTreffer').innerHTML = ''; return; }
  if (typeof korrModus !== 'undefined' && korrModus === 'reihe') {
    try {
      const tr = await (await fetch('/api/tmdb_reihen?q=' + encodeURIComponent(q))).json();
      S('#korrTreffer').innerHTML = tr.map(c => `
        <div class="tr" data-coll="${c.collection_id}">
          ${c.poster ? `<img src="${c.poster}">` : '<span style="width:40px"></span>'}
          <div><b>${c.name}</b><span>ganze Reihe übernehmen</span></div>
        </div>`).join('') || '<div class="leer">Keine Reihe gefunden.</div>';
    } catch { S('#korrTreffer').innerHTML = '<div class="leer">TMDB nicht erreichbar.</div>'; }
    return;
  }
  try {
    const tr = await (await fetch('/api/tmdb_suche?q=' + encodeURIComponent(q))).json();
    S('#korrTreffer').innerHTML = tr.map(f => `
      <div class="tr" data-tmdb="${f.tmdb_id}">
        ${f.poster ? `<img src="${f.poster}">` : '<span style="width:40px"></span>'}
        <div><b>${f.titel}</b><span>${f.jahr || '?'}${f.originaltitel && f.originaltitel !== f.titel ? ' · ' + f.originaltitel : ''}</span></div>
      </div>`).join('') || '<div class="leer">Nichts gefunden.</div>';
  } catch { S('#korrTreffer').innerHTML = '<div class="leer">TMDB nicht erreichbar.</div>'; }
}

/* ---------------- Blog-Fragebogen ---------------- */
let blogSid = null;

async function blogOeffnen(sid) {
  blogSid = sid;
  S('#blogModal').classList.add('on');
  S('#blogEntwurf').style.display = 'none';
  try {
    const e = await (await fetch(`/api/sammlung/${sid}`)).json();
    S('#blogTitel').textContent = e.titel || e.produkttitel;
    const t = e.test || {};
    S('#bPersoenlich').value = t.persoenlich || '';
    S('#bOled').value = t.oled_text || '';
    S('#bBeamer').value = t.beamer_text || '';
    S('#bTon').value = t.ton_text || '';
    S('#bUrteil').value = t.urteil || '';
    // Die Tonspur-Frage mit dem beantworten, was schon bekannt ist
    S('#bTonHilfe').textContent = e.ton
      ? (e.ton_strittig ? `Hülle sagt: ${e.ton} — Zuordnung unklar, Rip klärt es.`
                        : `Erfasst: ${e.ton}`)
      : 'Noch keine Tonspuren erfasst.';
  } catch {}
}

async function blogSpeichern(mitEntwurf, nurSichern) {
  const daten = {
    persoenlich: S('#bPersoenlich').value.trim(),
    oled_text: S('#bOled').value.trim(),
    beamer_text: S('#bBeamer').value.trim(),
    ton_text: S('#bTon').value.trim(),
    urteil: S('#bUrteil').value.trim(),
    status: 'entwurf',
  };
  await fetch(`/api/sammlung/${blogSid}/test`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(daten),
  });
  if (nurSichern) return;
  if (!mitEntwurf) { S('#blogModal').classList.remove('on'); suchen(S('#q').value || ''); return; }
  const e = await (await fetch(`/api/sammlung/${blogSid}/blogentwurf`)).json();
  S('#blogText').value = e.markdown;
  S('#blogEntwurf').style.display = 'block';
  S('#blogText').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}


/* ---------------- Lücken in Reihen ---------------- */
async function luecken() {
  const ziel = S('#luecken');
  if (!ziel) return;
  try {
    const r = await (await fetch('/api/luecken')).json();
    if (!r.length) { ziel.innerHTML = '<div class="leer">Keine Lücken — alle Reihen vollständig.</div>'; return; }
    ziel.innerHTML = r.map(x => `
      <div class="reihenkasten">
        <div class="kopf"><b>${x.reihe}</b>
          <span>${x.habe} von ${x.habe + x.fehlt}${x.kommt ? ` · ${x.kommt} kommt noch` : ''}</span></div>
        ${x.teile.map(t => `
          <div class="teil ${t.habe_ich ? 'habe' : (t.kommt_noch ? 'kommt' : 'fehlt')}">
            <span class="haken">${t.habe_ich ? '✓' : (t.kommt_noch ? '◷' : '○')}</span>
            <span class="t">${t.titel}</span>
            <span class="j">${t.jahr || '?'}</span>
          </div>`).join('')}
      </div>`).join('');
  } catch { ziel.innerHTML = '<div class="leer">Nicht ladbar.</div>'; }
  franchiseLuecken(); pruefliste(); boxVerdacht(); dubletten();
}

async function franchiseLuecken() {
  const ziel = S('#franchises');
  if (!ziel) return;
  try {
    const r = await (await fetch('/api/franchise_luecken')).json();
    if (!r.length) { ziel.innerHTML = '<div class="leer">Noch keine Franchises erkannt.</div>'; return; }
    ziel.innerHTML = r.map(x => {
      const fehlt = x.teile.filter(t => !t.habe_ich && !t.kommt_noch);
      return `<div class="reihenkasten">
        <div class="kopf"><b>${x.franchise}</b>
          <span>${x.habe} von ${x.habe + x.fehlt}</span></div>
        ${x.teile.filter(t => t.habe_ich).map(t =>
          `<div class="teil habe"><span class="haken">✓</span>
             <span class="t">${t.titel}</span><span class="j">${t.jahr||'?'}</span></div>`).join('')}
        <details><summary>${fehlt.length} fehlen</summary>
          ${fehlt.map(t => `<div class="teil fehlt"><span class="haken">○</span>
             <span class="t">${t.titel}</span><span class="j">${t.jahr||'?'}</span></div>`).join('')}
        </details>
      </div>`;
    }).join('');
  } catch { ziel.innerHTML = '<div class="leer">Nicht ladbar.</div>'; }
}


/* ---------------- Prüfliste: unsicherste Zuordnung zuerst ---------------- */
async function pruefliste() {
  const ziel = S('#pruefen');
  if (!ziel) return;
  try {
    const d = (await (await fetch('/api/pruefen?limit=60')).json()).filter(x => x.verdacht >= 18);
    S('#pruefZahl').textContent = d.length ? `${d.length} offen` : 'nichts offen';
    if (!d.length) { ziel.innerHTML = '<div class="leer">Alles plausibel.</div>'; return; }
    ziel.innerHTML = d.map(x => `
      <div class="reihe" data-korr-rid="${x.release_id}" data-titel="${(x.titel||'').replace(/"/g,'')}">
        <img src="/fotos/${x.erstes_foto||''}" onerror="this.style.visibility='hidden'">
        <span class="t"><b>${x.titel || '?'}</b>
          <span>${x.jahr || 'ohne Jahr'} · ${x.treffer_punkte ? 'Güte ' + Number(x.treffer_punkte).toFixed(2) : 'kein Treffer'}</span></span>
        <span class="pill ${x.verdacht >= 40 ? 'bad' : 'amb'}">${x.verdacht >= 40 ? 'prüfen' : 'unsicher'}</span>
      </div>`).join('');
  } catch { ziel.innerHTML = '<div class="leer">Nicht ladbar.</div>'; }
}


/* ---------------- Vermutete Boxen ---------------- */
async function boxVerdacht() {
  const ziel = S('#boxen');
  if (!ziel) return;
  try {
    const d = await (await fetch('/api/box_verdacht')).json();
    S('#boxZahl').textContent = d.length ? `${d.length} prüfen` : 'nichts offen';
    if (!d.length) { ziel.innerHTML = '<div class="leer">Keine unerkannten Boxen.</div>'; return; }
    ziel.innerHTML = d.map(x => `
      <div class="reihe" data-korr-rid="${x.release_id}" data-titel="${(x.titel||'').replace(/"/g,'')}">
        <img src="/fotos/${x.erstes_foto||''}" onerror="this.style.visibility='hidden'">
        <span class="t"><b>${x.titel}</b><span>${x.gruende.join(' · ')}</span></span>
        <span class="pill ${x.gewicht > 1 ? 'bad' : 'amb'}">Box?</span>
      </div>`).join('');
  } catch { ziel.innerHTML = '<div class="leer">Nicht ladbar.</div>'; }
}


/* ---------------- Dubletten ---------------- */
async function dubletten() {
  const ziel = S('#dubletten');
  if (!ziel) return;
  try {
    const d = await (await fetch('/api/dubletten')).json();
    S('#dubZahl').textContent = d.length ? `${d.length} prüfen` : 'keine';
    if (!d.length) { ziel.innerHTML = '<div class="leer">Keine Dubletten.</div>'; return; }
    ziel.innerHTML = d.map(g => `
      <div class="reihenkasten">
        <div class="kopf"><b>${g.titel}</b>
          <span>${g.gleiches_medium ? 'gleiches Medium' : 'BD + UHD'}</span></div>
        <div class="hinweiszeile ${g.gleiches_medium ? 'warn' : ''}">
          ${g.gleiches_medium ? 'Vermutlich zweimal gescannt' : 'Vermutlich echt — zwei Ausgaben'}
        </div>
        ${!g.gleiches_medium ? `<button class="behalten" data-behalten="${g.film_id}">
             Beide behalten — nicht mehr fragen</button>` : ''}
        ${g.exemplare.map(e => `
          <div class="reihe dub">
            <img src="/fotos/${e.foto||''}" onerror="this.style.visibility='hidden'">
            <span class="t"><b>${e.medium ? e.medium.toUpperCase() : '?'}</b>
              <span>EAN ${e.ean || 'nicht gelesen'}</span></span>
            <button class="pill bad" data-weg="${e.release_id}">verwerfen</button>
          </div>`).join('')}
      </div>`).join('');
  } catch { ziel.innerHTML = '<div class="leer">Nicht ladbar.</div>'; }
}


/* ---------------- Kontrolle: Medium und Verpackung ---------------- */
const VERPACKUNGEN = [
  ['amaray','Amaray'], ['slim','Slim'], ['doppel','Doppel'],
  ['steelbook','Steelbook'], ['mediabook','Mediabook'], ['digibook','Digibook'],
  ['schuber','Schuber'], ['box','Box'],
];
const MEDIEN = [['uhd','UHD'], ['bd','Blu-ray'], ['dvd','DVD']];

async function kontrolle(nur) {
  const ziel = S('#kontrolle');
  if (!ziel) return;
  ziel.innerHTML = '<div class="leer">wird geladen …</div>';
  try {
    const d = await (await fetch('/api/kontrolle?limit=400' + (nur ? '&nur=' + nur : ''))).json();
    S('#kontrollZahl').textContent = `${d.length} Hüllen`;
    ziel.innerHTML = d.map(x => `
      <div class="kzeile" data-rid="${x.release_id}">
        <img src="${x.poster || '/fotos/' + (x.foto || '')}" loading="lazy"
             class="kbild" data-gross="/fotos/${x.foto || ''}" data-titel="${(x.produkttitel||'').replace(/"/g,'')}"
             onerror="this.style.visibility='hidden'">
        <div class="kt">
          <b>${x.produkttitel}</b>
          <span>${x.anzahl_discs > 1 ? x.anzahl_discs + ' Filme · ' : ''}Zone ${x.zone || '—'}</span>
        </div>
        <select class="kmed">${MEDIEN.map(([v,t]) =>
          `<option value="${v}" ${x.medium===v?'selected':''}>${t}</option>`).join('')}</select>
        <select class="kver">${VERPACKUNGEN.map(([v,t]) =>
          `<option value="${v}" ${x.verpackung===v?'selected':''}>${t}</option>`).join('')}</select>
        <button class="kkorr" data-korr-rid="${x.release_id}"
                data-titel="${(x.produkttitel||'').replace(/"/g,'')}"
                title="Falscher Film? Hier korrigieren">Film?</button>
      </div>`).join('');
  } catch { ziel.innerHTML = '<div class="leer">Nicht ladbar.</div>'; }
}


/* ---------------- Zonen-Tabelle im Sortier-Reiter ---------------- */
const ZONEN = [['W1','UHD'],['K1','Blu-ray'],['S1','Steelbooks'],
               ['M1','Mediabooks'],['W2','Boxen'],['K2','Übergröße']];

async function zonenTabelle() {
  const ziel = S('#sZonen');
  if (!ziel) return;
  const zeilen = await Promise.all(ZONEN.map(async ([code, name]) => {
    try {
      const frei = S('#sFrei') ? S('#sFrei').value : 0;
      const d = await (await fetch(
        `/api/sortierplan?zone=${code}&gruppierung=reihe&luecken=true&frei=${frei}`)).json();
      const noetig = d.huellen + d.freigelassen + (d.luft_plaetze || 0);
      const eng = d.module_fehlen > 0;
      return `<tr class="${eng ? 'eng' : ''}">
        <td class="z">${code}</td><td>${name}</td>
        <td class="n">${noetig} Plätze</td>
        <td class="n">${d.tuerme_noetig ? d.tuerme_noetig + ' Türme' : d.module_noetig + ' Halter'}${
          d.module_fehlen ? ` (${d.module_fehlen} drucken)` : ''}</td></tr>`;
    } catch { return ''; }
  }));
  ziel.innerHTML = `<table class="ztab">${zeilen.join('')}</table>
    <div class="erklaerung" style="margin-top:8px">
      Rechts, wie viele Halter die Zone braucht. Rot heißt, die musst du noch drucken —
      geplant wird trotzdem bis zum letzten Film.
      Wohnzimmer-Module fassen 8 und brauchen gut 20 h Druck, Keller-Halter 10 bei 3,5 h.
      <b id="sDruckSumme"></b></div>`;
  // Gesamte Druckzeit ueber alle Zonen
  try {
    const alle = await Promise.all(ZONEN.map(([c]) =>
      fetch(`/api/sortierplan?zone=${c}&gruppierung=reihe&luecken=true&frei=${S('#sFrei').value}`)
        .then(r => r.json())));
    const h = alle.reduce((n, d) => n + (d.druckzeit_h || 0), 0);
    const m = alle.reduce((n, d) => n + (d.module_fehlen || 0), 0);
    if (m) S('#sDruckSumme').innerHTML =
      `<br>Zusammen fehlen <b>${m} Halter</b> — rund <b>${Math.round(h)} h</b> Druckzeit.`;
  } catch {}
}


/* ---------------- Schnellprüfung ----------------
   267 Hüllen einzeln aufklappen ist ein Abend Arbeit. Nach dem Bilddurchlauf
   stimmen die Titel meistens; offen ist die Verpackung, und die sieht man
   dem Foto in einer Sekunde an. Also: Bild groß, Knöpfe drunter, ein Tipp. */
async function schnellpruefung() {
  const ziel = S('#schnell'); if (!ziel) return;
  let d = [];
  try { d = await (await fetch('/api/schnellpruefung')).json(); }
  catch { ziel.innerHTML = '<div class="leer">nicht erreichbar</div>'; return; }
  const z = S('#schnellZahl'); if (z) z.textContent = d.length ? d.length + ' offen' : 'alles durch';
  if (!d.length) { ziel.innerHTML = '<div class="leer">Nichts offen — alles übernommen.</div>'; return; }

  ziel.innerHTML = d.map(x => `
    <div class="sp" data-vid="${x.vorgang_id}" data-rid="${x.release_id}" data-titel="${(x.produkttitel||'').replace(/"/g,'&quot;')}">
      <div class="bild">
        <img src="/fotos/${x.foto}" loading="lazy" alt="" data-gross="/fotos/${x.foto}">
        ${x.foto_hinten && x.foto_hinten !== x.foto
          ? `<img class="zweit" src="/fotos/${x.foto_hinten}" loading="lazy" alt="" data-gross="/fotos/${x.foto_hinten}">` : ''}
      </div>
      <div class="rechts">
        <h4>${x.produkttitel || '?'}</h4>
        <div class="meta">${[x.jahr, (x.medium||'').toUpperCase(), 'Zone ' + (x.zone||'?'),
             x.filme > 1 ? x.filme + ' Filme' : null].filter(Boolean).join(' · ')}</div>
        ${x.filme > 1 ? `<div class="inhalt">${x.enthalten}</div>` : ''}
        <div class="med" data-med="${x.medium || 'bd'}">
          ${MEDIEN.map(([w,t]) =>
            `<button data-setmed="${w}" class="${w === (x.medium||'bd') ? 'an' : ''}">${t}</button>`).join('')}
        </div>
        <div class="vpk">
          ${VERPACKUNGEN.map(([w, t]) =>
            `<button data-vpk="${w}" class="${w==='box'||w==='schuber'?'box':''}${w===x.verpackung?' an':''}">${t}</button>`).join('')}
          <button class="falsch" data-korr="1">Falscher Film</button>
        </div>
      </div>
    </div>`).join('');
}

document.addEventListener('click', async e => {
  const zeile = e.target.closest('.sp'); if (!zeile) return;
  const gross = e.target.closest('[data-gross]');
  if (gross) { bildAnsicht(gross.dataset.gross, zeile.dataset.titel); return; }
  const korr = e.target.closest('[data-korr]');
  if (korr) { korrigierenOeffnen(zeile.dataset.rid, zeile.dataset.titel); return; }
  // Medium nur auswaehlen, nicht abschicken -- erst der Verpackungsknopf
  // uebernimmt die Huelle. So sind es zwei Tipps statt sechs Kombiknoepfe.
  const m = e.target.closest('[data-setmed]');
  if (m) {
    const leiste = zeile.querySelector('.med');
    leiste.dataset.med = m.dataset.setmed;
    leiste.querySelectorAll('button').forEach(x => x.classList.toggle('an', x === m));
    return;
  }
  const b = e.target.closest('[data-vpk]'); if (!b) return;

  const vpk = b.dataset.vpk;
  const medium = zeile.querySelector('.med')?.dataset.med || '';
  zeile.classList.add('weg');
  try {
    const r = await fetch(
      `/api/schnellpruefung/${zeile.dataset.vid}?verpackung=${vpk}`
      + (medium ? `&medium=${medium}` : ''), {method: 'POST'});
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const j = await r.json();
    const titel = zeile.querySelector('.tit,h3,b')?.textContent?.trim()
                  || j.einraeum?.zone_name || 'Film';
    zeile.querySelector('.vpk').innerHTML = j.box_offen
      ? '<span class="erledigt">Box übernommen — Mac mini sucht die Filme.</span>'
      : `<span class="erledigt">Übernommen · ${j.wo || j.zone || 'einsortiert'}</span>`;
    if (!j.box_offen) einraeumEintrag(titel, j.einraeum);
    const z = S('#schnellZahl');
    if (z) { const n = Math.max(0, (parseInt(z.textContent) || 1) - 1);
             z.textContent = n ? n + ' offen' : 'alles durch'; }
  } catch (err) {
    zeile.classList.remove('weg');
    zeile.querySelector('.vpk').insertAdjacentHTML('beforeend',
      `<span style="color:var(--alert);font-size:12px">Fehler: ${err.message}</span>`);
  }
});

/* Einraeum-Assistent: haengt einen bestaetigten Film als Checklisten-Eintrag
   oben in die Schnellpruefung. Sagt wo er hingehoert (Plan) und wo die
   naechste freie Luecke ist -- damit Marco mit wenig Aufwand einraeumt. */
function einraeumEintrag(titel, ei) {
  const box = S('#einraeumListe'), items = S('#elItems');
  if (!box || !items) return;
  const esc = s => (s || '').replace(/[&<>"]/g, c =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  let ort, neben = '', luecke = '';
  if (ei && ei.gefunden) {
    ort = (ei.zone_name ? ei.zone_name + ' · ' : '') + ei.ort;
    if (ei.vor || ei.nach)
      neben = `zwischen „${esc(ei.vor || '—')}" und „${esc(ei.nach || '—')}"`;
    if (ei.luecke_ort && ei.luecke_entfernung === 0)
      luecke = '↳ liegt auf einer freien Lücke — kein Verschieben nötig';
    else if (ei.luecke_ort)
      luecke = `↳ wenig Aufwand: nächste freie Lücke ${esc(ei.luecke_ort)}`
             + (ei.luecke_entfernung != null ? ` (${ei.luecke_entfernung} Plätze entfernt)` : '');
  } else {
    ort = (ei && ei.zone_name ? ei.zone_name + ' — ' : '')
        + 'Platz wird beim nächsten Sortieren berechnet';
  }
  const el = document.createElement('div');
  el.className = 'el-item';
  el.innerHTML = `<div class="el-titel">${esc(titel)}</div>`
    + `<div class="el-ort">${esc(ort)}</div>`
    + (neben ? `<div class="el-neben">${neben}</div>` : '')
    + (luecke ? `<div class="el-luecke">${esc(luecke)}</div>` : '');
  items.prepend(el);
  box.hidden = false;
  const zahl = S('#elZahl');
  if (zahl) { const n = items.children.length;
              zahl.textContent = n === 1 ? '1 Film' : n + ' Filme'; }
}


/* ---------------- Wunschliste ----------------
   Drei Wege rein, weil im Laden ein anderer Griff zaehlt als auf dem Sofa:
   Foto (ein Tipp, Titel kommt spaeter vom Mac mini), Shop-Link (bringt den
   Preis gleich mit) oder von Hand getippt. */
function euro(cent) { return cent == null ? '—' : (cent / 100).toFixed(2) + ' €'; }

async function wunschliste() {
  const ziel = S('#wunschliste'); if (!ziel) return;
  let d = [];
  try { d = await (await fetch('/api/wunschliste')).json(); }
  catch { ziel.innerHTML = '<div class="leer">nicht erreichbar</div>'; return; }
  const z = S('#wunschZahl'); if (z) z.textContent = d.length ? d.length + ' Filme' : 'leer';
  if (!d.length) { ziel.innerHTML = '<div class="leer">Noch nichts gemerkt.</div>'; return; }

  // Gruppiert wie im Entwurf: was jetzt zu kaufen ist, steht oben.
  const kaufen = d.filter(w => (w.rat || '').startsWith('kaufen'));
  const warten = d.filter(w => !(w.rat || '').startsWith('kaufen'));
  ziel.innerHTML =
    (kaufen.length ? `<div class="wgruppe">Jetzt kaufen · ${kaufen.length}</div>`
                     + kaufen.map(wunschKarte).join('') : '')
    + (warten.length ? `<div class="wgruppe">Noch warten · ${warten.length}</div>`
                     + warten.map(wunschKarte).join('') : '');
}

/* Der Balkenverlauf aus dem Entwurf: je Messung ein Kaestchen, Hoehe nach
   Preis, der guenstigste gruen. Bewusst keine Kurve -- bei vier Messungen
   sieht eine Kurve nach mehr Wissen aus als da ist. */
function preisBalken(w) {
  const p = (w.verlauf || []).map(x => x.cent).filter(Boolean);
  if (!p.length) return '';
  const hoch = Math.max(...p), tief = Math.min(...p);
  const spanne = Math.max(1, hoch - tief);
  return `<div class="wbalken">${p.map(c => {
    const h = 30 + Math.round((c - tief) / spanne * 70);
    const gut = c === tief;
    return `<i style="height:${h}%;background:${gut ? 'var(--ok)' : 'rgba(255,255,255,.14)'}"
              title="${(c/100).toFixed(2)} €"></i>`;
  }).join('')}</div>`;
}

function ratText(w) {
  const kauf = (w.rat || '').startsWith('kaufen');
  if (w.aktuell_cent == null)
    return {klasse: 'neutral', text: w.link
      ? 'Noch kein Preis gelesen — „Preise jetzt nachsehen" antippen.'
      : 'Kein Shop-Link hinterlegt. Ohne Link kann ich keinen Preis beobachten.'};
  if (kauf && w.rat.includes('Zielpreis'))
    return {klasse: 'kauf', text: `Zielpreis erreicht.${w.monate_auf_liste
      ? ` Steht seit ${w.monate_auf_liste} Monaten auf der Liste —` : ''} <b>kauf ihn</b>.`};
  if (kauf)
    return {klasse: 'kauf', text: `Tiefstand seit Beobachtungsbeginn — <b>kauf ihn</b>.`};
  if ((w.rat || '').includes('erfahrungsgemäß'))
    return {klasse: 'warte', text: 'Erst kürzlich erschienen. Preis fällt erfahrungsgemäß noch — <b>warten</b>.'};
  return {klasse: 'warte', text: w.bestpreis_cent && w.aktuell_cent > w.bestpreis_cent
    ? `Schon mal günstiger gewesen (${euro(w.bestpreis_cent)}) — <b>warten</b>.`
    : '<b>Warten</b> — noch keine Bewegung nach unten.'};
}

function medVerdict(cent, best, mess, ziel, frisch) {
  // Empfehlung je Medium, getrennt gerechnet.
  if (cent == null) return null;
  if (ziel && cent <= ziel) return {klasse: 'kauf', kurz: 'kaufen', grund: 'Zielpreis erreicht'};
  if (mess >= 3 && best != null && cent <= best) return {klasse: 'kauf', kurz: 'kaufen', grund: 'Tiefstand'};
  if (frisch) return {klasse: 'warte', kurz: 'warten', grund: 'fällt erfahrungsgemäß noch'};
  if (best != null && cent > best) return {klasse: 'warte', kurz: 'warten', grund: `schon mal ${euro(best)}`};
  return {klasse: 'warte', kurz: 'warten', grund: 'noch zu wenig Verlauf'};
}

function medienPreis(label, cent, haendler, url, v) {
  if (!cent)
    return `<div class="mp leer"><span class="mlabel">${label}</span><span class="mpreis">–</span></div>`;
  const shop = (haendler || '').split(' · ')[0];
  const tag = v ? `<span class="mtag ${v.klasse}">${v.kurz}</span>` : '';
  const inner = `<span class="mpreis">${euro(cent)}</span><span class="klein">${shop}</span>${tag}`;
  const body = url ? `<a href="${url}" target="_blank" rel="noopener">${inner}</a>` : inner;
  return `<div class="mp ${v ? v.klasse : ''}"><span class="mlabel">${label}</span>${body}</div>`;
}

function ratBox(w, vBD, vUHD) {
  if (!vBD && !vUHD)
    return {klasse: 'neutral', text: w.link
      ? 'Noch kein Preis gelesen — „Preise jetzt nachsehen" antippen.'
      : 'Kein Shop-Link hinterlegt. Ohne Link kann ich keinen Preis beobachten.'};
  const kauf = [];
  if (vBD && vBD.klasse === 'kauf') kauf.push(`Blu-ray (${vBD.grund})`);
  if (vUHD && vUHD.klasse === 'kauf') kauf.push(`4K UHD (${vUHD.grund})`);
  if (kauf.length) {
    const seit = w.monate_auf_liste ? ` Steht seit ${w.monate_auf_liste} Monaten auf der Liste.` : '';
    return {klasse: 'kauf', text: `<b>Kaufen</b>: ${kauf.join(' und ')}.${seit}`};
  }
  const teile = [];
  if (vBD) teile.push(`Blu-ray ${vBD.grund}`);
  if (vUHD) teile.push(`4K UHD ${vUHD.grund}`);
  return {klasse: 'warte', text: `<b>Warten</b> — ${teile.join(', ')}.`};
}

function wunschKarte(w) {
  const frisch = w.erschienen_am
    ? (Date.now() - new Date(w.erschienen_am).getTime()) < 1000 * 60 * 60 * 24 * 182
    : false;
  const vBD = medVerdict(w.bd_cent, w.bd_best_cent, w.bd_mess, w.zielpreis_cent, frisch);
  const vUHD = medVerdict(w.uhd_cent, w.uhd_best_cent, w.uhd_mess, w.zielpreis_cent, frisch);
  const r = ratBox(w, vBD, vUHD);
  const kauf = r.klasse === 'kauf';
  const bild = w.poster_pfad || (w.foto_pfad ? '/fotos/' + w.foto_pfad : '');
  const medien = (w.habe_medien || []).map(m => m.toUpperCase());
  return `
  <div class="wk" data-wid="${w.id}">
    ${bild ? `<img class="cov" src="${bild}" loading="lazy" alt="">` : '<div class="cov"></div>'}
    <div class="txt">
      <h4>${w.titel || '?'}</h4>
      <div class="klein">${[w.jahr, (w.medium || '').toUpperCase(), w.verpackung]
        .filter(Boolean).join(' · ')}</div>

      ${medien.length ? `<div class="hastdu">
        <b>Hast du schon</b> — als ${medien.join(' und ')}.
        ${w.medium && !medien.includes(w.medium.toUpperCase())
          ? `Die <b>${w.medium.toUpperCase()}</b> fehlt dir.` : ''}
        ${w.habe_wo ? `<span class="klein">Steht in ${w.habe_wo}</span>` : ''}
      </div>` : ''}

      <div class="wmedien">
        ${medienPreis('Blu-ray', w.bd_cent, w.bd_haendler, w.bd_url, vBD)}
        ${medienPreis('4K UHD', w.uhd_cent, w.uhd_haendler, w.uhd_url, vUHD)}
      </div>
      ${(w.zielpreis_cent || w.bestpreis_cent) ? `<div class="klein" style="margin-top:5px">${[
          w.zielpreis_cent ? 'Ziel ' + euro(w.zielpreis_cent) : null,
          w.bestpreis_cent ? 'Bestpreis ' + euro(w.bestpreis_cent) : null]
          .filter(Boolean).join(' · ')}</div>` : ''}
      ${preisBalken(w)}
      <div class="wrat ${r.klasse}">${r.text}</div>
      ${w.link ? `<div class="klein"><a href="${w.link}" target="_blank" rel="noopener">zum Shop</a></div>` : ''}
    </div>
    <button class="weg" data-wweg="1" title="entfernen">×</button>
  </div>`;
}

async function wunschAnlegen(felder) {
  const fd = new FormData();
  Object.entries(felder).forEach(([k, v]) => { if (v) fd.append(k, v); });
  const r = await fetch('/api/wunsch', {method: 'POST', body: fd});
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return r.json();
}

function wHint(text, klasse) {
  const h = S('#wHint'); if (h) { h.className = 'hint ' + (klasse || ''); h.textContent = text; }
}

document.addEventListener('click', async e => {
  if (e.target.closest('#wFoto')) { S('#wFotoDatei').click(); return; }

  if (e.target.closest('#wAdd')) {
    const titel = S('#wTitel').value.trim(), link = S('#wLink').value.trim();
    if (!titel && !link) { wHint('Titel oder Link fehlt.', 'warn'); return; }
    wHint('wird gesucht …');
    try {
      const j = await wunschAnlegen({titel, link, zielpreis: S('#wZiel').value.trim()});
      S('#wTitel').value = S('#wLink').value = S('#wZiel').value = '';
      wHint(`„${j.titel}" gemerkt`
            + (j.preis ? ` — ${euro(j.preis)} bei ${j.haendler}` : '')
            + (j.film_erkannt ? '' : ' — Film nicht sicher zugeordnet, Titel prüfen')
            + (j.hinweis ? ` (${j.hinweis})` : ''),
            (j.hinweis || !j.film_erkannt) ? 'warn' : '');
      wunschliste();
    } catch (err) { wHint('Fehler: ' + err.message, 'bad'); }
    return;
  }

  if (e.target.closest('#wPruefen')) {
    wHint('Preise werden nachgesehen …');
    try {
      const j = await (await fetch('/api/preise_pruefen', {method: 'POST'})).json();
      wHint(`${j.geprueft} geprüft` + (j.meldungen.length
        ? ` — ${j.meldungen.length}× günstiger: ` + j.meldungen.map(m => m.titel).join(', ')
        : ' — nichts günstiger geworden.'), j.meldungen.length ? '' : 'warn');
      wunschliste();
    } catch (err) { wHint('Fehler: ' + err.message, 'bad'); }
    return;
  }

  const weg = e.target.closest('[data-wweg]');
  if (weg) {
    const k = weg.closest('.wk');
    await fetch('/api/wunsch/' + k.dataset.wid, {method: 'DELETE'});
    k.remove();
  }
});

document.addEventListener('change', async e => {
  if (e.target.id !== 'wFotoDatei') return;
  const f = e.target.files[0]; e.target.value = '';
  if (!f) return;
  wHint('Foto wird übertragen …');
  const fd = new FormData(); fd.append('datei', f, 'wunsch.jpg');
  try {
    await fetch('/api/wunsch/foto', {method: 'POST', body: fd});
    wHint('Foto gemerkt — der Mac mini sucht gleich den Titel dazu.');
    wunschliste();
  } catch (err) { wHint('Fehler: ' + err.message, 'bad'); }
});


/* ---------------- Cover-Wand und Detailblatt ----------------
   Die Wand zeigt einen Eintrag je FILM, nicht je Huelle -- wer "Herr der
   Ringe" sucht, will drei Kacheln sehen, keine Box. Sobald etwas im Suchfeld
   steht, uebernimmt die alte Trefferliste; leer heisst Wand. */
async function filmwand() {
  const ziel = S('#wand'); if (!ziel) return;
  const sort = S('#wSort')?.value || 'titel';
  const nur  = S('#wNur')?.value || '';
  ziel.innerHTML = '<div class="leer">wird geladen …</div>';
  let d = [];
  try { d = await (await fetch(`/api/filmwand?sortierung=${sort}&nur=${nur}`)).json(); }
  catch { ziel.innerHTML = '<div class="leer">nicht erreichbar</div>'; return; }
  const z = S('#wandZahl'); if (z) z.textContent = d.length + ' Filme';

  ziel.innerHTML = d.map(f => `
    <div class="kachel${f.bestaetigt ? '' : ' offen'}"
         data-film="${f.film_id || ''}" data-rel="${f.release_id}">
      ${f.poster_pfad
        ? `<img src="${f.poster_pfad}" loading="lazy" alt="">`
        : `<div class="kein">${(f.titel || '?')[0]}</div>`}
      ${f.medium === 'uhd' ? '<span class="fahne uhd">4K</span>' : ''}
      ${f.in_box ? '<span class="fahne">BOX</span>' : ''}
      ${f.bestaetigt ? '' : '<span class="fahne">offen</span>'}
      <div class="kt">${f.titel || '?'}${f.jahr ? ' <span style="opacity:.6">' + f.jahr + '</span>' : ''}</div>
    </div>`).join('');
}

function blattZu() { S('#filmblatt').classList.remove('on'); document.body.style.overflow = ''; }

const ZONEN_NAMEN = {W1: 'UHD Wohnzimmer', K1: 'Blu-ray Keller', W2: 'Box-Regal',
  S1: 'Steelbooks', M1: 'Mediabooks', K2: 'Übergröße'};
const SPRACHEN = {de:'Deutsch', en:'Englisch', fr:'Französisch', es:'Spanisch',
  it:'Italienisch', ja:'Japanisch', nl:'Niederländisch', pl:'Polnisch', pt:'Portugiesisch',
  ru:'Russisch', cs:'Tschechisch', tr:'Türkisch', hu:'Ungarisch', da:'Dänisch',
  sv:'Schwedisch', no:'Norwegisch', fi:'Finnisch', zh:'Chinesisch', ko:'Koreanisch'};
const spr = k => SPRACHEN[k] || (k || '').toUpperCase();

/* Wie gut ist eine Tonspur? Bestimmt die Laenge des Balkens im Entwurf:
   objektbasiert schlaegt verlustfrei schlaegt komprimiert. */
function tonRang(t) {
  if (!t.codec) return 0.25;
  if (t.objektbasiert) return 1;
  if (t.verlustfrei) return 0.7;
  return 0.45;
}

function tonPanel(h) {
  const ts = h.tonspuren || [];
  if (!ts.length) return '';
  const de = ts.find(t => t.sprache === 'de');
  const strittig = ts.some(t => t.strittig) || (!de && ts.length > 0);
  const zeilen = ts.map(t => `
    <div class="tz">
      <div class="tl">${spr(t.sprache)}</div>
      <div class="tm">
        <div class="tn">${t.codec || 'ungeklärt'}${t.kanaele ? ' ' + t.kanaele : ''}
          ${t.notiz ? `<span class="tnotiz">— ${t.notiz}</span>` : ''}</div>
        <div class="tbar"><i style="width:${Math.round(tonRang(t)*100)}%;
          background:${t.objektbasiert ? 'var(--amber)' : t.verlustfrei ? '#8A7A4A' : '#5A5A62'}"></i></div>
      </div>
      <div class="tr">${t.objektbasiert ? 'objektbasiert'
        : t.verlustfrei ? 'verlustfrei' : 'komprimiert'}</div>
    </div>`).join('');
  const fehlt = !de ? `
    <div class="tz">
      <div class="tl">Deutsch</div>
      <div class="tm">
        <div class="tn"><b>ungeklärt</b> <span class="tnotiz">— das Cover nennt die Spur nicht getrennt</span></div>
        <div class="tbar"><i style="width:42%;background:var(--alert)"></i></div>
      </div>
      <div class="tr" style="color:var(--faint)">nicht belegt</div>
    </div>` : '';
  return `
    <div class="bl-panel">
      <div class="pk"><span>Tonspuren — Deutsch gegen Original</span>
        <span class="qz">Quelle: ${(ts[0].quelle || 'cover').toUpperCase()}</span></div>
      ${zeilen}${fehlt}
      ${strittig ? `<div class="strittig">
        <span class="punkt"></span>
        <div><b>Strittig.</b> Sprachen und Formate stehen auf der Hülle getrennt —
        ob die deutsche Spur wirklich dieses Format hat, klärt nur der Rip.</div>
      </div>` : ''}
    </div>`;
}

function discGitter(h) {
  const felder = [
    [`Disc ${h.disc_nr || 1}`, (h.medium || '').toUpperCase(),
     [h.aufloesung, (h.hdr || []).join(', ')].filter(Boolean).join(' · ') || '—'],
    ['Laufzeit', h.laufzeit_min ? h.laufzeit_min + ' Min' : '—',
     h.verpackung ? h.verpackung : ''],
    ['Untertitel', h.untertitel ? h.untertitel.split(',')[0].trim() : '—',
     h.untertitel && h.untertitel.split(',').length > 1
       ? (h.untertitel.split(',').length - 1) + ' weitere' : 'keine weiteren'],
    ['Extras', h.extras_n ? h.extras_n + (h.extras_n === 1 ? ' Beitrag' : ' Beiträge') : '—',
     h.extras ? h.extras.slice(0, 46) : ''],
  ];
  return `<div class="bl-gitter">${felder.map(([k, v, u]) => `
    <div><span class="gk">${k}</span><b>${v}</b><span class="gu">${u || ''}</span></div>`).join('')}</div>`;
}

function stehtIn(h) {
  if (!h.bestaetigt) return `<div class="steht offen">
    <span class="sl">Noch nicht einsortiert</span>
    <div class="so">In der Prüfliste</div>
    <div class="sn">Bestätigen, dann bekommt die Hülle einen Platz.</div></div>`;
  const teile = (h.wo || '').split(' · ');
  const letzte = teile.length > 1 ? teile.pop() : '';
  return `
    <div class="steht">
      <span class="sl">Steht in</span>
      <div class="so">${teile.join(' · ')}${letzte ? ` <em>${letzte}</em>` : ''}</div>
      <div class="sn">${h.davor || h.danach
        ? `zwischen <b>${h.davor || '—'}</b> und <b>${h.danach || '—'}</b>` : 'einziger Eintrag'}
        ${h.zone_plaetze ? ` · Zone zu ${h.zone_belegt} von ${h.zone_plaetze} belegt` : ''}</div>
      <div class="sz">${h.zone || ''}<span>${ZONEN_NAMEN[h.zone] || 'Zone'}</span></div>
    </div>`;
}

let _blattFid = null;
async function boxBlatt(rid) {
  const blatt = S('#filmblatt'), inhalt = S('#blattInhalt');
  inhalt.innerHTML = '<div class="leer">wird geladen …</div>';
  blatt.classList.add('on'); document.body.style.overflow = 'hidden';
  let d;
  try { d = await (await fetch('/api/box/' + rid)).json(); }
  catch { inhalt.innerHTML = '<div class="leer">nicht ladbar</div>'; return; }
  const esc = s => (s || '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  S('#blattTitel').textContent = d.titel || 'Box';
  const chips = [
    d.medium === 'uhd' ? ['4K UHD', 'tmdb'] : d.medium ? [d.medium.toUpperCase(), 'tmdb'] : null,
    [(d.filme || []).length + ' Filme', 'neutral'],
    d.wo ? ['Zone ' + (d.zone || '') + ' · ' + (d.wo || '').split(' · ')[0], 'cover'] : null,
  ].filter(Boolean);
  const kopf = `<div class="bl-karte">
    <div class="bl-links">${d.cover ? `<img src="${esc(d.cover)}" alt="" data-gross="${esc(d.cover)}">`
        : '<div class="kein"></div>'}</div>
    <div class="bl-rechts">
      <h2>${esc(d.titel)}</h2>
      <div class="bl-unter">Box${d.wo ? ' · ' + esc(d.wo) : ''}</div>
      <div class="chips">${chips.map(([t, k]) => `<span class="chip ${k}">${esc(t)}</span>`).join('')}</div>
    </div></div>`;
  const filme = (d.filme || []).map(f => `<div class="box-film">
      ${f.poster_pfad ? `<img src="${esc(f.poster_pfad)}" loading="lazy" alt="" data-gross="${esc(f.poster_pfad)}">`
                      : '<div class="kein"></div>'}
      <div class="bf-info">
        <h3>${esc(f.titel)}${f.jahr ? ` <span>${f.jahr}</span>` : ''}</h3>
        <div class="bf-meta">${[f.regie, (f.genres || []).join(', '),
            f.laufzeit_tmdb ? f.laufzeit_tmdb + ' Min' : ''].filter(Boolean).map(esc).join(' · ')}</div>
        ${f.beschreibung ? `<p class="bl-text">${esc(f.beschreibung)}</p>` : ''}
        <div class="bf-knoepfe">
          <button data-film="${f.id}">Details</button>
          <button class="haupt" data-jellyfin="${f.id}">▶ In Jellyfin</button>
        </div>
      </div></div>`).join('');
  inhalt.innerHTML = kopf + `<div class="bl-abschnitt"><h3>Enthält ${(d.filme || []).length} Filme</h3>${filme}</div>`;
}

async function filmBlatt(fid, release) {
  _blattFid = fid;
  const blatt = S('#filmblatt'), inhalt = S('#blattInhalt');
  inhalt.innerHTML = '<div class="leer">wird geladen …</div>';
  blatt.classList.add('on'); document.body.style.overflow = 'hidden';
  let d;
  try { d = await (await fetch('/api/film/' + fid + (release ? '?release=' + encodeURIComponent(release) : ''))).json(); }
  catch { inhalt.innerHTML = '<div class="leer">nicht ladbar</div>'; return; }
  const f = d.film, h0 = d.huellen[0] || {};
  S('#blattTitel').textContent = f.titel || '';

  // Chips: blau = TMDB, bernstein = vom Cover, grau = neutral. Dieselbe
  // Farblogik wie im Entwurf, damit man sieht woher eine Angabe stammt.
  const chips = [
    h0.medium === 'uhd' ? ['4K UHD', 'tmdb'] : h0.medium ? [h0.medium.toUpperCase(), 'tmdb'] : null,
    (h0.hdr || []).length ? [(h0.hdr || []).join(' / '), 'cover'] : null,
    h0.aufloesung ? [h0.aufloesung, 'neutral'] : null,
    (h0.laufzeit_min || f.laufzeit_tmdb) ? [(h0.laufzeit_min || f.laufzeit_tmdb) + ' Min', 'neutral'] : null,
    d.huellen.length > 1 ? [d.huellen.length + ' Hüllen', 'neutral'] : null,
    h0.verpackung && h0.verpackung !== 'amaray' ? [h0.verpackung, 'cover'] : null,
    h0.wo ? [`Zone ${h0.zone || ''} · ${(h0.wo || '').split(' · ')[0]}`, 'cover'] : null,
  ].filter(Boolean);

  const kopf = `
    <div class="bl-karte">
      <div class="bl-links">
        ${f.poster_pfad ? `<img src="${f.poster_pfad}" alt="" data-gross="${f.poster_pfad}">`
                        : '<div class="kein"></div>'}
        <div class="bl-fuss">
          ${h0.fotos_n ? `<b>${h0.fotos_n} Fotos</b> · ${h0.foto_rollen || ''}<br>` : ''}
          ${h0.erfasst_am ? `Erfasst ${new Date(h0.erfasst_am).toLocaleString('de-DE',
              {day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit'})}<br>` : ''}
          ${h0.modell ? `Auswertung: <b>${h0.modell === 'apple-vision' ? 'Cover-OCR' : h0.modell}</b>` : ''}
          ${h0.quelle === 'manuell' ? '<br>Zuordnung: <b>von Hand</b>' : ''}
        </div>
      </div>
      <div class="bl-rechts">
        <h2>${f.titel || '?'}</h2>
        <div class="bl-unter">${[f.jahr, f.regie, (f.genres || []).join(', ')]
            .filter(Boolean).join(' · ')}</div>
        <div class="chips">${chips.map(([t, k]) => `<span class="chip ${k}">${t}</span>`).join('')}</div>
        ${f.beschreibung ? `<p class="bl-text">${f.beschreibung}</p>` : ''}
        ${tonPanel(h0)}
        ${discGitter(h0)}
        ${stehtIn(h0)}
        <div class="bl-knoepfe">
          <button class="haupt" data-jellyfin="${f.id}">▶ In Jellyfin</button>
          <button data-korr-rid="${h0.release_id}" data-titel="${(f.titel||'').replace(/"/g,'&quot;')}">Korrigieren</button>
          <button data-rip="${h0.release_id}">Vom Rip lesen</button>
          <button data-blog="${h0.release_id}">Für Blog vormerken</button>
          <span class="ean">${h0.ean ? 'EAN ' + h0.ean : ''}</span>
        </div>
      </div>
    </div>

    ${d.huellen.length > 1 ? `<div class="bl-abschnitt"><h3>Weitere Hüllen</h3>
      ${d.huellen.slice(1).map(h => `<div class="bl-h">
        <div class="z1"><b>${(h.medium||'').toUpperCase()}${
            h.verpackung && h.verpackung!=='amaray' ? ' · '+h.verpackung : ''}</b>
          <span class="ort">${h.bestaetigt ? (h.wo || 'ohne Platz') : 'in der Prüfliste'}</span></div>
        <div class="z2">${[h.laufzeit_min && h.laufzeit_min+' Min', h.aufloesung,
            (h.hdr||[]).join('/'), h.label].filter(Boolean).join(' · ') || 'keine Details'}</div>
        ${h.ton ? `<div class="z2">${h.ton}</div>` : ''}
      </div>`).join('')}</div>` : ''}

    ${d.box_filme && d.box_filme.length > 1 ? `
      <div class="bl-abschnitt">
        <h3>Enthält ${d.box_filme.length} Filme</h3>
        <div class="bl-reihe">${d.box_filme.map(t => `
          <div class="rt" data-film="${t.id}" style="cursor:pointer">
            ${t.poster_pfad ? `<img src="${t.poster_pfad}" loading="lazy" alt="">` : '<div class="kein"></div>'}
            <div>${(t.titel||'').replace(/</g,'&lt;')}${t.jahr ? '<br>'+t.jahr : ''}</div>
          </div>`).join('')}</div>
      </div>` : ''}

    ${f.besetzung ? `<div class="bl-abschnitt"><h3>Besetzung</h3>${namen(f.besetzung)}</div>` : ''}

    ${d.reihe && d.reihe.length > 1 ? `
      <div class="bl-abschnitt">
        <h3>Die Reihe — ${d.reihe.filter(t => t.habe_ich).length} von ${d.reihe.length}</h3>
        <div class="bl-reihe">${d.reihe.map(t => `
          <div class="rt ${t.habe_ich ? '' : 'fehlt'}${t.film_id ? ' klickbar' : ''}"${t.film_id ? ` data-film="${t.film_id}"` : ''}>
            ${t.poster ? `<img src="${t.poster}" loading="lazy" alt="">` : '<div class="kein"></div>'}
            <div>${t.titel}${t.jahr ? '<br>' + t.jahr : ''}</div>
          </div>`).join('')}</div>
      </div>` : ''}

    <div class="legende-farben">
      <span><i class="p-cover"></i>Cover — kann lügen</span>
      <span><i class="p-tmdb"></i>TMDB — Beschreibung, Genre, Cast</span>
      <span><i class="p-rip"></i>Rip — exakt</span>
      <span><i class="p-strittig"></i>Strittig — braucht Klärung</span>
    </div>`;

  inhalt.innerHTML = kopf;
}

document.addEventListener('click', e => {
  // Poster in der Detail-/Box-Seite (Reihe, Enthält, Details-Knopf) -> Detail
  const bf = e.target.closest('#filmblatt [data-film]');
  if (bf && bf.dataset.film) { filmBlatt(bf.dataset.film); return; }
  const k = e.target.closest('.kachel');
  if (k) {
    if (k.dataset.film) filmBlatt(k.dataset.film);
    else korrigierenOeffnen(k.dataset.rel, '');
    return;
  }
  if (e.target.closest('#blattZu')) blattZu();
});

document.addEventListener('change', e => {
  if (e.target.id === 'wSort' || e.target.id === 'wNur') filmwand();
});

document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && S('#filmblatt')?.classList.contains('on')) blattZu();
});


/* ---------------- Abgleich mit Jellyfin ----------------
   Ueber die Ordnernamen der Rips, nicht ueber die Jellyfin-API: fuer die
   braeuchte es einen Schluessel, und lesen reicht hier voellig. */
let jfDaten = null, jfSicht = 'fehlt';

async function jellyfinAbgleich() {
  const ziel = S('#jellyfin'); if (!ziel) return;
  try { jfDaten = await (await fetch('/api/jellyfin')).json(); }
  catch { ziel.innerHTML = '<div class="leer">nicht erreichbar</div>'; return; }
  if (jfDaten.fehler || !jfDaten.rips) {
    ziel.innerHTML = `<div class="leer">${jfDaten.fehler || 'Jellyfin liefert keine Filme.'}</div>`;
    return;
  }
  const z = S('#jfZahl');
  if (z) z.textContent = `${jfDaten.in_beiden} von ${jfDaten.rips} zugeordnet`;
  jfMalen();
}

function jfMalen() {
  const d = jfDaten, ziel = S('#jellyfin');
  const listen = {
    fehlt:   d.nicht_gerippt,
    platte:  d.nur_auf_platte,
    raetsel: d.raetselhaft || [],
  };
  const l = listen[jfSicht] || [];
  ziel.innerHTML = `
    <div class="jf-zahlen">
      <div><b>${d.rips}</b><span>in Jellyfin</span></div>
      <div><b>${d.in_beiden}</b><span>zugeordnet</span></div>
      <div><b>${d.nicht_gerippt.length}</b><span>nicht gerippt</span></div>
      <div><b>${d.nur_auf_platte.length}</b><span>nur Jellyfin</span></div>
    </div>
    <div class="jf-tabs">
      <button data-jf="fehlt" class="${jfSicht==='fehlt'?'an':''}">noch rippen (${d.nicht_gerippt.length})</button>
      <button data-jf="platte" class="${jfSicht==='platte'?'an':''}">nur in Jellyfin (${d.nur_auf_platte.length})</button>
    </div>
    ${jfSicht === 'fehlt' ? `
      <div class="jf-liste">${l.map(f => `
        <div class="kachel" data-film="${f.film_id}">
          ${f.poster_pfad ? `<img src="${f.poster_pfad}" loading="lazy" alt="">`
                          : `<div class="kein">${(f.titel||'?')[0]}</div>`}
          ${f.hat_uhd ? '<span class="fahne uhd">4K</span>' : ''}
          <div class="kt">${f.titel}</div>
        </div>`).join('') || '<div class="leer">Alles gerippt.</div>'}</div>`
    : `<div class="erklaerung">${
        jfSicht === 'platte'
          ? `Liegt in Jellyfin, aber keine Hülle in der Sammlung — verkauft, geliehen, digital gekauft. Bei ${d.ohne_tmdb_id} Einträgen kennt Jellyfin selbst keine TMDB-ID, die lassen sich nicht sicher zuordnen.`
          : ''}</div>
       <div style="margin-top:8px;font-size:12px;line-height:1.9;color:var(--dim)">${
         l.map(r => `<div>${r.titel} <span style="color:var(--faint)">· ${r.jahr || '?'}${r.tmdb_id ? '' : ' · ohne TMDB-ID'}</span></div>`).join('')
         || '<div class="leer">nichts</div>'}</div>`}`;
}

document.addEventListener('click', e => {
  const b = e.target.closest('[data-jf]');
  if (b) { jfSicht = b.dataset.jf; jfMalen(); }
});


/* Die eingestellte Sortierung auf die ganze Sammlung schreiben. Erst danach
   zeigen Standort, Nachbarn und Cover-Wand dieselbe Reihenfolge wie der
   Einraeumplan -- vorher sortierte die Web-Ansicht stur alphabetisch und
   stellte "Fast & Furious 10" vor die 9. */
document.addEventListener('click', async e => {
  if (!e.target.closest('#sUebernehmen')) return;
  const b = e.target.closest('#sUebernehmen');
  const alt = b.textContent;
  b.textContent = 'wird geschrieben …'; b.disabled = true;
  try {
    const p = new URLSearchParams(planParams());
    const r = await fetch('/api/sortierung_anwenden?' + new URLSearchParams({
      gruppierung: p.get('gruppierung'), luecken: p.get('luecken'),
      blockluft: p.get('blockluft'), frei: p.get('frei')}), {method: 'POST'});
    const j = await r.json();
    S('#sVorschau').innerHTML =
      `<b>Übernommen.</b> ${j.huellen} Hüllen in ${j.zonen} Zonen neu geordnet — `
      + 'Suche, Cover-Wand und die Ortsangaben folgen jetzt dieser Sortierung.';
    if (typeof zonenTabelle === 'function') zonenTabelle();
  } catch (err) {
    S('#sVorschau').textContent = 'Fehler: ' + err.message;
  }
  b.textContent = alt; b.disabled = false;
});


/* ---------------- Aktionen ----------------
   Der Markt fuer Scheiben laeuft ueber Buendel, nicht ueber einzelne
   Preisrutsche. "3 fuer 2" ist die Nachricht, "minus zwei Euro" nicht. */
async function aktionenLaden() {
  const ziel = S('#aktionen'); if (!ziel) return;
  ziel.innerHTML = '<div class="leer">Feeds werden gelesen …</div>';
  let d;
  try { d = await (await fetch('/api/aktionen')).json(); }
  catch { ziel.innerHTML = '<div class="leer">nicht erreichbar</div>'; return; }
  if (d.fehler) { ziel.innerHTML = `<div class="leer">${d.fehler}</div>`; return; }
  const z = S('#aktZahl');
  if (z) z.textContent = d.aktionen.length ? d.aktionen.length + ' gefunden' : 'nichts';
  if (!d.aktionen.length) {
    ziel.innerHTML = '<div class="leer">Gerade keine Bündel-Aktionen.</div>'; return;
  }
  // Was zur Wunschliste passt, steht oben.
  // Vor-Ort-Angebote stehen unten und bekommen keine Push -- nur in der
  // Nähe interessant, und wo das ist, weiß die App nicht.
  const online = d.aktionen.filter(a => !a.lokal);
  const lokal  = d.aktionen.filter(a => a.lokal);
  const passt  = online.filter(a => a.treffer.length || a.vorschlag);
  const rest   = online.filter(a => !(a.treffer.length || a.vorschlag));
  ziel.innerHTML =
    (passt.length ? `<div class="wgruppe">Passt zu deiner Liste · ${passt.length}</div>`
                    + passt.map(aktKarte).join('') : '')
    + (rest.length ? `<div class="wgruppe">Online · ${rest.length}</div>`
                    + rest.map(aktKarte).join('') : '')
    + (lokal.length ? `<div class="wgruppe">Vor Ort · ${lokal.length} — ohne Push</div>`
                    + lokal.map(aktKarte).join('') : '');
}

function aktKarte(a) {
  const v = a.vorschlag;
  return `
  <div class="akt">
    <span class="marke2">${a.aktion || 'Angebot'}${
      a.zeitraum ? `<br><span class="frist">${a.zeitraum}</span>` : ''}</span>
    <div class="txt2">
      <h5>${a.link ? `<a href="${a.link}" target="_blank" rel="noopener">${a.titel}</a>`
                   : a.titel}</h5>
      <div class="q">${[a.haendler !== 'unbekannt' ? a.haendler : null, a.quelle,
        a.lokal ? 'vor Ort' : null].filter(Boolean).join(' · ')}</div>
      ${a.treffer.length ? `<div class="q">Aus deiner Liste: <b>${a.treffer.join(', ')}</b></div>` : ''}
      ${v ? `<div class="vorschlag">Nimm <b>${v.titel.join('</b>, <b>')}</b> —
        zahlst <b>${euro(v.zahlst_cent)}</b> statt ${euro(v.voll_cent)},
        sparst ${euro(v.sparst_cent)}.</div>` : ''}
    </div>
  </div>`;
}

document.addEventListener('click', e => {
  if (e.target.closest('#aktLaden')) aktionenLaden();
});


/* Artikel schreiben lassen: Antworten sichern, Auftrag rausgeben, Stand zeigen.
   Geschrieben wird auf dem Mac mini, danach läuft die n8n-Pipeline für
   Beitragsbild, Podcast und Tags. Dauert zusammen ein paar Minuten. */
document.addEventListener('click', async e => {
  if (!e.target.closest('#bSchreiben')) return;
  const b = e.target.closest('#bSchreiben');
  b.disabled = true; b.textContent = 'wird beauftragt …';
  try {
    await blogSpeichern(false, true);
    await fetch(`/api/sammlung/${blogSid}/blog_start`, {method: 'POST'});
    S('#blogEntwurf').style.display = 'block';
    S('#blogText').value =
      'Auftrag läuft.\n\n'
      + 'Der Mac mini schreibt den Artikel aus deinen Angaben und den erfassten '
      + 'Daten, danach läuft er durch die n8n-Pipeline für Beitragsbild, Podcast '
      + 'und Tags. Am Ende liegt ein Entwurf in WordPress.\n\n'
      + 'Dauert ein paar Minuten. Den Stand siehst du im Regal-Tab unter '
      + '„Blog-Aufträge".';
  } catch (err) {
    S('#blogText').value = 'Fehler: ' + err.message;
    S('#blogEntwurf').style.display = 'block';
  }
  b.disabled = false; b.textContent = 'Artikel schreiben lassen';
});


/* Lücken auf die Wunschliste. Ohne Bremse kaeme die halbe Filmgeschichte
   drauf -- bei James Bond allein 21 Titel. Deshalb der Anteil-Filter. */
document.addEventListener('click', async e => {
  if (!e.target.closest('#lWunsch')) return;
  const b = e.target.closest('#lWunsch');
  const anteil = S('#lAnteil').value;
  b.disabled = true; b.textContent = 'wird übertragen …';
  try {
    const j = await (await fetch(
      `/api/luecken_zur_wunschliste?mindest_anteil=${anteil}`, {method: 'POST'})).json();
    const u = j.uebersprungen || {};
    S('#lHint').innerHTML =
      `<b>${j.angelegt} auf die Wunschliste gesetzt.</b>`
      + (u.anteil ? ` ${u.anteil} übersprungen, weil die Reihe zu unvollständig ist.` : '')
      + (u.unveroeffentlicht ? ` ${u.unveroeffentlicht} noch nicht erschienen.` : '')
      + (u.doppelt ? ` ${u.doppelt} standen schon drauf.` : '')
      + (j.angelegt ? ' Zu sehen im Wunsch-Tab.' : '');
    if (typeof wunschliste === 'function') wunschliste();
  } catch (err) {
    S('#lHint').textContent = 'Fehler: ' + err.message;
  }
  b.disabled = false; b.textContent = 'Auf die Wunschliste';
});


/* In Jellyfin öffnen: Film per TMDB-ID in Jellyfin finden und die Seite im
   Browser öffnen (dort Play). Neuer Tab sofort, damit iOS das Popup nicht
   blockt; die URL kommt gleich nach. */
document.addEventListener('click', async e => {
  const b = e.target.closest('[data-jellyfin]');
  if (!b) return;
  const tab = window.open('', '_blank');
  const alt = b.textContent; b.disabled = true; b.textContent = 'suche in Jellyfin …';
  try {
    const j = await (await fetch(`/api/film/${b.dataset.jellyfin}/jellyfin`)).json();
    if (j.url) { if (tab) tab.location = j.url; else window.open(j.url, '_blank'); }
    else { if (tab) tab.close(); toast('Film nicht in Jellyfin gefunden'); }
  } catch (err) { if (tab) tab.close(); toast('Jellyfin nicht erreichbar'); }
  b.disabled = false; b.textContent = alt;
});

/* Vom Rip lesen: echte Tonspuren + Auflösung/HDR aus dem gerippten File. */
document.addEventListener('click', async e => {
  const b = e.target.closest('[data-rip]');
  if (!b) return;
  const alt = b.textContent;
  b.disabled = true; b.textContent = 'liest Rip …';
  try {
    const j = await (await fetch(`/api/release/${b.dataset.rip}/rip`, {method: 'POST'})).json();
    if (j.gefunden) {
      b.textContent = 'Rip eingelesen';
      if (typeof filmBlatt === 'function' && _blattFid) { await filmBlatt(_blattFid); return; }
    } else {
      b.textContent = 'Kein Rip gefunden';
    }
  } catch (err) {
    b.textContent = 'Fehler';
  }
  setTimeout(() => { b.disabled = false; b.textContent = alt; }, 2500);
});


/* ---------------- Regal-Home (Startseite) ---------------- */
let _regal = null;
function _rgFarbe(t){let h=0;for(const c of (t||"x")) h=(h*31+c.charCodeAt(0))>>>0; return `hsl(${h%360} 42% 56%)`;}
const _rgFmt={uhd:"4K",bd:"BD",dvd:"DVD"};

function _rgFach(f, zaehl, ctx){
  ctx = ctx || {};
  const esc = s => (s||"").replace(/"/g,"&quot;");
  const pos = ` data-zone="${ctx.zone||""}" data-turm="${ctx.turm||""}"`
            + ` data-ebene="${ctx.ebene||""}" data-fach="${f.fach||""}"`;
  // art/rid/label/bild fuer den Verschiebe-Modus (Reorder-Payload)
  let art, dataAttr;
  if(f.reserve || !f.titel){
    art = f.block ? "reservierung" : "leer";
    dataAttr = ` data-art="${art}" data-label="${esc(f.block||"")}"`;
    zaehl.frei++;
    const lbl = f.block ? ("○ "+f.block.replace(/</g,"&lt;")) : "frei";
    return `<div class="rg-fach frei"${pos}${dataAttr}><span class="streifen"></span><span class="nr">${f.fach}</span><span class="tit">${lbl}</span></div>`;
  }
  zaehl.belegt++;
  const fmt=_rgFmt[f.format]||""; const uhd=f.format==="uhd"?"uhd":"";
  const tit=(f.titel||"").replace(/</g,"&lt;");
  const key=(f.titel||"").toLowerCase().replace(/"/g,"&quot;");
  const cov = f.bild
    ? `<img class="cov" src="${esc(f.bild)}" loading="lazy" alt=""`
      + ` onerror="this.replaceWith(Object.assign(document.createElement('span'),{className:'streifen',style:'background:${_rgFarbe(f.titel)}'}))">`
    : `<span class="streifen" style="background:${_rgFarbe(f.titel)}"></span>`;
  const bild=esc(f.bild||"");
  art = f.release_id ? "film" : "eintrag";   // ohne release_id: Cover-/Titel-Eintrag
  dataAttr = ` data-art="${art}" data-rid="${esc(f.release_id||"")}"`
           + ` data-label="${esc(f.titel||"")}"`;
  const boxAttr = (f.box && f.release_id) ? ` data-box="${esc(f.release_id)}"` : "";
  return `<div class="rg-fach${f.unsicher?" unsicher":""}" data-fid="${f.film_id||""}" data-tit="${key}"`
    + (bild?` data-bild="${bild}"`:"")+pos+dataAttr+boxAttr+`>`
    + cov
    + `<span class="nr">${f.fach}</span><span class="tit">${tit}</span>`
    + `<span class="fmt ${uhd}">${fmt}</span></div>`;
}

/* Hover: grosses Cover schwebt neben der Regalzeile ein (nur Desktop). */
(function(){
  let prev=null;
  const mk=()=>{ if(!prev){ prev=document.createElement("div"); prev.id="rgPreview";
    prev.innerHTML='<img alt="">'; document.body.appendChild(prev);} return prev; };
  const pos=(p,e)=>{ const w=190,h=285,pad=18;
    let x=e.clientX+pad, y=e.clientY-h/2;
    if(x+w>innerWidth-8) x=e.clientX-w-pad;
    if(y<8) y=8; if(y+h>innerHeight-8) y=innerHeight-h-8;
    p.style.left=x+"px"; p.style.top=y+"px"; };
  document.addEventListener("mouseover", e=>{
    if(document.body.classList.contains("rg-move")) return;   // kein Popup beim Ziehen
    const f=e.target.closest("#regalHome .rg-fach[data-bild]"); if(!f) return;
    const p=mk(); const img=p.querySelector("img");
    // Hover: groessere Variante als das w154-Thumbnail (nur TMDB-URLs)
    const gross=(f.dataset.bild||"").replace(/\/t\/p\/w\d+\//,"/t/p/w500/");
    if(img.getAttribute("src")!==gross) img.src=gross;
    p.classList.add("on"); pos(p,e);
  });
  document.addEventListener("mousemove", e=>{
    if(!prev||!prev.classList.contains("on")) return;
    if(!e.target.closest("#regalHome .rg-fach[data-bild]")){ prev.classList.remove("on"); return; }
    pos(prev,e);
  });
  document.addEventListener("mouseout", e=>{
    if(prev && e.target.closest("#regalHome .rg-fach[data-bild]")) prev.classList.remove("on");
  });
})();

async function regalHomeLaden(){
  const box = S("#regalHome"); if(!box) return;
  if(!_regal){
    box.innerHTML = '<div style="color:#6E7480;font-family:Instrument Sans,sans-serif;padding:20px">Regal wird geladen …</div>';
    try{ _regal = await (await fetch("/api/regal")).json(); }
    catch{ box.innerHTML = '<div style="color:#FF6B5A;padding:20px">Regal nicht erreichbar</div>'; return; }
  }
  const zaehl = {belegt:0, frei:0};
  const esc = s => (s||"").replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  const html = (_regal.zonen||[]).map(z=>{
    const tuermeHtml = (z.tuerme||[]).map(t=>{
      const ebenen = t.ebenen.map(eb=>{
        const faecher = eb.faecher.map(f=>_rgFach(f, zaehl, {zone:z.code, turm:t.turm, ebene:eb.ebene})).join("");
        return `<div class="rg-ebene"><div class="rg-ebene-h">Ebene ${eb.ebene}</div>${faecher}</div>`;
      }).join("");
      const titel = t.name ? esc(t.name) : ("Turm "+t.turm);
      return `<div class="rg-turm" data-turmzone="${z.code}" data-turmnr="${t.turm}">`
        + `<div class="rg-turm-h"><span class="rg-turm-name" data-turmname="${esc(t.name||'')}">${titel}</span>`
        + `<span class="rg-turm-tools">`
        + `<button class="rg-mini" data-modul="${z.code}:${t.turm}">+ Modul</button>`
        + `<button class="rg-mini" data-modulweg="${z.code}:${t.turm}">− Modul</button>`
        + `<button class="rg-mini rg-weg" data-turmweg="${z.code}:${t.turm}">✕ Turm</button>`
        + `</span></div>`
        + `${ebenen}</div>`;
    }).join("");
    return `<div class="rg-zone"><h2 class="rg-zone-h">${esc(z.name)} <span class="std">${esc(z.standort)} · ${z.code}</span>`
      + `<button class="rg-mini rg-plusturm" data-setup="${z.code}">Regal einrichten</button>`
      + `<button class="rg-mini rg-plusturm" data-turmadd="${z.code}">+ Turm</button></h2>`
      + `<div class="rg-tuerme">${tuermeHtml}</div></div>`;
  }).join("");
  box.innerHTML = html;
  const c=S("#rgCount"); if(c) c.textContent = `${zaehl.belegt} belegt · ${zaehl.frei} frei`;
}

document.addEventListener("input", e=>{
  if(e.target.id!=="rgSuche") return;
  const q=e.target.value.trim().toLowerCase();
  document.querySelectorAll("#regalHome .rg-fach").forEach(el=>{
    if(el.classList.contains("frei")){ el.classList.toggle("dim", q!==""); return; }
    const hit = q!=="" && (el.dataset.tit||"").includes(q);
    el.classList.toggle("treffer", hit);
    el.classList.toggle("dim", q!=="" && !hit);
  });
});

document.addEventListener("click", e=>{
  // Edit-Modus umschalten
  if(e.target.id==="rgEdit"){
    const an=document.body.classList.toggle("rg-edit");
    if(an){ document.body.classList.remove("rg-move"); rgMoveAus(); S("#rgMove").classList.remove("an"); S("#rgMove").textContent="Verschieben"; }
    e.target.classList.toggle("an", an);
    e.target.textContent = an ? "Fertig" : "Bearbeiten";
    return;
  }
  if(e.target.id==="rgMove"){
    const an=document.body.classList.toggle("rg-move");
    if(an){ document.body.classList.remove("rg-edit"); S("#rgEdit").classList.remove("an"); S("#rgEdit").textContent="Bearbeiten"; }
    else rgMoveAus();
    e.target.classList.toggle("an", an);
    e.target.textContent = an ? "Fertig" : "Verschieben";
    return;
  }
  if(e.target.id==="rgUndo"){
    const b=e.target; b.disabled=true;
    (async()=>{
      try{
        const j=await (await fetch("/api/regal_undo",{method:"POST"})).json();
        if(!j.ok){ toast(j.grund==="nichts rueckgaengig zu machen" ? "Nichts rückgängig zu machen" : "Rückgängig fehlgeschlagen"); }
        else { _regal=null; if(typeof regalHomeLaden==="function") await regalHomeLaden();
               toast(j.rest>0 ? `Rückgängig gemacht (${j.rest} weitere möglich)` : "Rückgängig gemacht"); }
      }catch(err){ toast("Rückgängig fehlgeschlagen: "+err.message); }
      finally{ b.disabled=false; }
    })();
    return;
  }
  // Struktur-Buttons (nur im Bearbeiten-Modus): Turm/Modul hinzufügen, umbenennen
  if(document.body.classList.contains("rg-edit")){
    const setup=e.target.closest("[data-setup]");
    if(setup){ regalEinrichten(setup.dataset.setup); return; }
    const addT=e.target.closest("[data-turmadd]");
    if(addT){ regalStruktur("turm", {zone:addT.dataset.turmadd}); return; }
    const addM=e.target.closest("[data-modul]");
    if(addM){ const [zone,turm]=addM.dataset.modul.split(":"); regalStruktur("modul", {zone, turm:+turm}); return; }
    const remM=e.target.closest("[data-modulweg]");
    if(remM){ const [zone,turm]=remM.dataset.modulweg.split(":");
      if(confirm(`Oberstes Modul von Turm ${turm} entfernen? Filme rücken nach (werden nicht gelöscht).`))
        regalStruktur("modulweg", {zone, turm:+turm}); return; }
    const remT=e.target.closest("[data-turmweg]");
    if(remT){ const [zone,turm]=remT.dataset.turmweg.split(":");
      if(confirm(`Turm ${turm} komplett entfernen? Filme rücken nach (werden nicht gelöscht).`))
        regalStruktur("turmweg", {zone, turm:+turm}); return; }
    const nm=e.target.closest(".rg-turm-name");
    if(nm){ const te=nm.closest(".rg-turm"); turmBenennen(te.dataset.turmzone, +te.dataset.turmnr, nm.dataset.turmname); return; }
  }
  if(document.body.classList.contains("rg-move")) return;   // Klicks steuert der DnD-Handler
  const f=e.target.closest("#regalHome .rg-fach"); if(!f) return;
  if(document.body.classList.contains("rg-edit")){ slotOeffnen(f); return; }
  if(f.dataset.box && typeof boxBlatt==="function"){ boxBlatt(f.dataset.box); return; }
  const fid=f.dataset.fid; if(fid && typeof filmBlatt==="function") filmBlatt(fid, f.dataset.rid||null);
});

async function regalStruktur(art, p){
  const z=encodeURIComponent(p.zone);
  const urls={
    turm:     "/api/turm_anlegen?zone="+z,
    modul:    "/api/modul_anlegen?zone="+z+"&turm="+p.turm,
    turmweg:  "/api/turm_entfernen?zone="+z+"&turm="+p.turm,
    modulweg: "/api/modul_entfernen?zone="+z+"&turm="+p.turm,
  };
  const msg={turm:"Turm hinzugefügt", modul:"Modul hinzugefügt",
             turmweg:"Turm entfernt", modulweg:"Modul entfernt"};
  try{
    const r=await fetch(urls[art],{method:"POST"});
    if(!r.ok) throw new Error("HTTP "+r.status);
    _regal=null; if(typeof regalHomeLaden==="function") await regalHomeLaden();
    toast(msg[art]);
  }catch(err){ toast("Fehlgeschlagen: "+err.message); }
}
let _setupZone=null;
async function regalEinrichten(zone){
  _setupZone=zone;
  const box=S('#turmModal'); if(!box) return;
  S('#turmEmpf').textContent='wird berechnet …';
  box.classList.add('on');
  let mjt=parseInt(S('#turmModule').value,10)||3;
  try{
    const d=await (await fetch('/api/regal_empfehlung?zone='+encodeURIComponent(zone)+'&module_je_turm='+mjt)).json();
    S('#turmZone').textContent=(d.zone_name||zone)+' · '+zone;
    S('#turmEmpf').innerHTML=`<b>${d.filme}</b> Filme · ${d.kapazitaet} Fächer je Modul<br>`
      + `Empfehlung: <b>${d.tuerme_empfohlen} Türme à ${d.module_je_turm} Module</b> `
      + `(${d.module_noetig} Module)<br>`
      + `<span class="klein">Vorhanden: ${d.tuerme_vorhanden} Türme / ${d.module_vorhanden} Module</span>`;
    if(!S('#turmAnzahl').value) S('#turmAnzahl').value=Math.max(1,d.tuerme_empfohlen||1);
  }catch{ S('#turmEmpf').textContent='Empfehlung nicht ladbar'; }
}
async function turmAnlegenBulk(){
  const anzahl=Math.max(1,parseInt(S('#turmAnzahl').value,10)||1);
  const module=Math.max(1,parseInt(S('#turmModule').value,10)||3);
  try{
    const r=await fetch(`/api/turm_anlegen?zone=${encodeURIComponent(_setupZone)}&module=${module}&anzahl=${anzahl}`,{method:'POST'});
    if(!r.ok) throw new Error('HTTP '+r.status);
    S('#turmModal').classList.remove('on');
    _regal=null; if(typeof regalHomeLaden==='function') await regalHomeLaden();
    toast(`${anzahl} Turm/Türme à ${module} Module angelegt`);
  }catch(err){ toast('Fehlgeschlagen: '+err.message); }
}
document.addEventListener('click', e=>{
  if(e.target.id==='turmAnlegenBtn'){ turmAnlegenBulk(); return; }
  if(e.target.id==='turmAbbr' || e.target===S('#turmModal')){ S('#turmModal')?.classList.remove('on'); return; }
});
document.addEventListener('input', e=>{
  if(e.target.id==='turmModule' && _setupZone) regalEinrichten(_setupZone);
});

async function turmBenennen(zone, turm, aktuell){
  const name = prompt("Name für Turm "+turm+" (leer = zurücksetzen):", aktuell||"");
  if(name===null) return;
  try{
    const r=await fetch("/api/turm_name",{method:"POST",
      headers:{"Content-Type":"application/json"}, body:JSON.stringify({zone,turm,name})});
    if(!r.ok) throw new Error("HTTP "+r.status);
    _regal=null; if(typeof regalHomeLaden==="function") await regalHomeLaden();
    toast(name.trim() ? "Turm benannt" : "Name zurückgesetzt");
  }catch(err){ toast("Fehlgeschlagen: "+err.message); }
}

/* ---------------- Bearbeitungsmodus: einen Platz von Hand setzen ---------- */
let _slot=null, _slotTimer=null;
function slotOeffnen(el){
  _slot={zone:el.dataset.zone, turm:el.dataset.turm||null, ebene:el.dataset.ebene||null,
         fach:parseInt(el.dataset.fach,10),
         titel:(el.querySelector(".tit")?.textContent||"").trim()};
  S("#slotPos").textContent =
    `${_slot.zone} · Turm ${_slot.turm} · Ebene ${_slot.ebene} · Platz ${_slot.fach}`
    + (_slot.titel && _slot.titel!=="frei" ? ` — jetzt: ${_slot.titel}` : " — frei");
  S("#slotQ").value=""; S("#slotLabel").value=""; S("#slotTreffer").innerHTML="";
  const tq=S("#slotTmdbQ"), tt=S("#slotTmdbTreffer");
  if(tq) tq.value=""; if(tt) tt.innerHTML="";
  S("#slotModal").classList.add("on");
}
async function slotSenden(body){
  const r=await fetch("/api/regal_slot",{method:"POST",
    headers:{"Content-Type":"application/json"},
    body:JSON.stringify({zone:_slot.zone,turm:_slot.turm,ebene:_slot.ebene,fach:_slot.fach,...body})});
  if(!r.ok){ toast("Fehlgeschlagen: HTTP "+r.status); return; }
  S("#slotModal").classList.remove("on");
  _regal=null; if(typeof regalHomeLaden==="function") await regalHomeLaden();
  toast("Platz aktualisiert");
}
document.addEventListener("input", e=>{
  if(e.target.id!=="slotQ") return;
  clearTimeout(_slotTimer);
  const q=e.target.value.trim();
  if(q.length<2){ S("#slotTreffer").innerHTML=""; return; }
  _slotTimer=setTimeout(async()=>{
    let d; try{ d=await (await fetch("/api/regal_suche?q="+encodeURIComponent(q))).json(); }catch{ return; }
    S("#slotTreffer").innerHTML=(d.treffer||[]).map(t=>
      `<button class="slot-treffer" data-rid="${t.release_id}">${(t.titel||"").replace(/</g,"&lt;")}`
      +`<span class="klein"> · ${t.zone||"—"}</span></button>`).join("")
      || '<div class="leer">nichts gefunden</div>';
  },250);
});
document.addEventListener("click", e=>{
  const t=e.target.closest("#slotTreffer .slot-treffer");
  if(t){ slotSenden({aktion:"film",release_id:t.dataset.rid}); return; }
  if(e.target.id==="slotReserv"){
    const label=S("#slotLabel").value.trim();
    if(!label){ toast("Bitte einen Namen für die Reservierung eingeben"); return; }
    slotSenden({aktion:"reservierung",label}); return;
  }
  if(e.target.id==="slotLeer"){ slotSenden({aktion:"leer"}); return; }
  if(e.target.id==="slotReset"){ slotSenden({aktion:"zuruecksetzen"}); return; }
  if(e.target.id==="slotAbbr" || e.target===S("#slotModal")){ S("#slotModal").classList.remove("on"); return; }
});

// --- Film aus TMDB nachtragen (neu in die Sammlung + an diesen Platz) ---
let _slotTmdbTimer;
document.addEventListener("input", e=>{
  if(e.target.id!=="slotTmdbQ") return;
  clearTimeout(_slotTmdbTimer);
  const q=e.target.value.trim();
  if(q.length<2){ S("#slotTmdbTreffer").innerHTML=""; return; }
  _slotTmdbTimer=setTimeout(async()=>{
    let d; try{ d=await (await fetch("/api/tmdb_suche?q="+encodeURIComponent(q))).json(); }catch{ return; }
    S("#slotTmdbTreffer").innerHTML=(d||[]).slice(0,8).map(t=>
      `<button class="slot-treffer" data-tmdb="${t.tmdb_id}" data-art="${t.art}">`
      +`${(t.titel||"").replace(/</g,"&lt;")}<span class="klein"> · ${t.jahr||"—"}`
      +`${t.art==="tv"?" · Serie":""}</span></button>`).join("")
      || '<div class="leer">nichts bei TMDB gefunden</div>';
  },300);
});
document.addEventListener("click", async e=>{
  const t=e.target.closest("#slotTmdbTreffer .slot-treffer");
  if(!t) return;
  const btns=S("#slotTmdbTreffer"); btns.style.opacity=".5";
  try{
    const r=await fetch("/api/fach_film",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({zone:_slot.zone,turm:_slot.turm,ebene:_slot.ebene,fach:_slot.fach,
                           tmdb_id:parseInt(t.dataset.tmdb,10),art:t.dataset.art,
                           medium:(S("#slotTmdbMedium")||{}).value||"bd"})});
    if(!r.ok) throw new Error("HTTP "+r.status);
    const j=await r.json();
    S("#slotModal").classList.remove("on");
    _regal=null; if(typeof regalHomeLaden==="function") await regalHomeLaden();
    toast((j.titel||"Film")+" hinzugefügt und eingesetzt");
  }catch(err){ toast("Fehlgeschlagen: "+err.message); btns.style.opacity="1"; }
});


/* ---------------- Regal scannen (Ist-Belegung aus Foto) ----------------
   Marco fotografiert ein Brett, der Mac mini liest die Ruecken, wir matchen
   gegen die Sammlung und zeigen Ist (Foto) neben Soll (Plan). */
let rsBereit = false, rsZonen = [];
const rsNorm = s => (s || '').toLowerCase().replace(/[^a-z0-9]/g, '');
const rsEsc = s => (s || '').replace(/[&<>"]/g,
  c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

async function regalScanInit() {
  const sel = S('#rsZone'); if (!sel) return;
  if (!rsZonen.length) {
    try {
      const d = await (await fetch('/api/regal')).json();
      rsZonen = (d.zonen || []).map(z => ({code: z.code, name: z.name}));
    } catch {}
    sel.innerHTML = rsZonen.map(z =>
      `<option value="${z.code}">${z.code} · ${rsEsc(z.name)}</option>`).join('');
  }
  if (rsBereit) return; rsBereit = true;
  const knopf = S('#rsKnopf'), foto = S('#rsFoto');
  knopf.addEventListener('click', () => foto.click());
  foto.addEventListener('change', async () => {
    const f = foto.files && foto.files[0]; if (!f) return;
    // Werte JETZT lesen, bevor sie fuer das naechste Brett geaendert werden.
    const zone = S('#rsZone').value;
    const turm = S('#rsTurm').value, ebene = S('#rsEbene').value;
    const label = zone + (turm ? ' · Turm ' + turm : '') + (ebene ? ' · Ebene ' + ebene : '');
    foto.value = '';                       // Input sofort frei fuer das naechste Foto
    const st = S('#rsStatus');
    st.textContent = 'Foto wird hochgeladen …';
    try {
      const fd = new FormData();
      fd.append('zone', zone);
      if (turm)  fd.append('turm',  turm);
      if (ebene) fd.append('ebene', ebene);
      fd.append('datei', f);
      const r = await fetch('/api/regalscan', {method: 'POST', body: fd});
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const j = await r.json();
      // Nicht blockieren: Ergebnis-Block anlegen, im Hintergrund pollen.
      // Marco kann sofort das naechste Brett fotografieren.
      st.textContent = 'Hochgeladen — du kannst gleich das nächste Brett fotografieren.';
      rsBlock(j.id, label);
    } catch (err) { st.textContent = 'Fehler: ' + err.message; }
  });
}

function rsBlock(id, label) {
  const wrap = S('#rsErgebnis'); if (!wrap) return;
  const box = document.createElement('div');
  box.className = 'rs-block';
  box.innerHTML = `<div class="rs-block-kopf">${rsEsc(label)}`
                + ` <span class="rs-lauf">wird gelesen …</span></div>`
                + `<div class="rs-body"></div>`;
  wrap.prepend(box);
  rsPollen(id, box);
}

async function rsPollen(id, box) {
  for (let i = 0; i < 60; i++) {
    await new Promise(r => setTimeout(r, 3000));
    let d; try { d = await (await fetch('/api/regalscan/' + id)).json(); } catch { continue; }
    if (d.status === 'erkannt') {
      const l = box.querySelector('.rs-lauf'); if (l) l.remove();
      rsRendern(d, box.querySelector('.rs-body'));
      return;
    }
  }
  const l = box.querySelector('.rs-lauf');
  if (l) l.textContent = 'noch keine Antwort — Mac mini beschäftigt, bleibt in der Warteschlange';
}

function rsRendern(d, ziel) {
  ziel = ziel || S('#rsErgebnis');
  const sollFach = {};
  (d.soll || []).forEach(s => { if (s.fach) sollFach[s.fach] = s; });
  const faecher = [...new Set([...(d.ist || []).map(x => x.fach),
    ...(d.soll || []).map(x => x.fach)].filter(Boolean))].sort((a, b) => a - b);
  const reihen = faecher.map(fach => {
    const ist = (d.ist || []).find(x => x.fach === fach) || {};
    const soll = sollFach[fach] || {};
    const istT = ist.match_titel || null, roh = ist.titel_erkannt || '';
    let stat = '', klass = '';
    if (istT) {
      if (soll.titel) {
        const gleich = rsNorm(soll.titel) === rsNorm(istT);
        klass = gleich ? 'rs-ok' : 'rs-warn';
        stat = gleich ? '✓ passt' : '≠ hier gehört: ' + rsEsc(soll.titel);
      } else { klass = 'rs-warn'; stat = 'nicht im Plan'; }
    } else if (roh) { klass = 'rs-bad'; stat = 'nicht zugeordnet'; }
    const istHtml = istT
      ? rsEsc(istT) + (roh && rsNorm(roh) !== rsNorm(istT)
          ? ` <span class="roh">(gelesen: ${rsEsc(roh)})</span>` : '')
      : (roh ? `<span class="roh">gelesen: ${rsEsc(roh)}</span>`
             : '<span class="roh">leer</span>');
    return `<div class="rs-zeile"><span class="rs-fach">${fach}</span>`
         + `<span class="rs-ist">${istHtml}`
         + (stat ? `<div class="${klass}">${stat}</div>` : '') + `</span>`
         + `<span class="rs-soll">${soll.titel ? rsEsc(soll.titel)
              : (soll.leer ? '—' : '')}</span></div>`;
  }).join('');
  const kopf = `<div class="rs-kopf"><span class="rs-fach">#</span>`
             + `<span class="rs-ist">Ist · Foto</span>`
             + `<span class="rs-soll">Soll · Plan</span></div>`;
  ziel.innerHTML = kopf + (reihen || '<div class="leer">Nichts erkannt.</div>');
}


/* ---------------- Verschiebe-Modus: Drag & Drop (Touch + Maus) ------------
   Slot(s) ziehen, beim Ablegen wird am Ziel eingeschoben, der Rest rückt nach.
   Antippen (ohne Ziehen) markiert für Mehrfach-Verschiebung. Nur innerhalb
   einer Ebene (eines Halters). Persistiert die neue Belegung als Overrides. */
let _rgSel = new Set();
let _rgDrag = null;

function rgMoveAus(){
  _rgSel.forEach(el=>el.classList && el.classList.remove("rg-picked"));
  _rgSel.clear();
  if(_rgDrag && _rgDrag.ghost) _rgDrag.ghost.remove();
  document.querySelectorAll("#regalHome .rg-drop,#regalHome .rg-source")
    .forEach(el=>el.classList.remove("rg-drop","rg-source"));
  _rgDrag=null;
}

function _slotDaten(el){
  return {art:el.dataset.art||"leer", release_id:el.dataset.rid||null,
          label:el.dataset.label||null, bild:el.dataset.bild||null};
}

function _rgGhost(els){
  const g=document.createElement("div"); g.className="rg-ghost";
  const first=els[0], img=first.querySelector(".cov");
  const esc=s=>(s||"").replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  g.innerHTML = (img ? `<img src="${esc(img.getAttribute("src"))}">`
    : `<span class="gcol" style="background:${first.querySelector('.streifen')?.style.background||'#333'}"></span>`)
    + `<span class="gt">${esc((first.querySelector('.tit')?.textContent||'').trim())}</span>`
    + (els.length>1 ? `<span class="gn">${els.length}</span>` : "");
  document.body.appendChild(g); return g;
}

async function _rgReorder(ebeneEl, movingEls, zielEl){
  const slots=[...ebeneEl.querySelectorAll(".rg-fach")];
  const movingSet=new Set(movingEls);
  const rest=slots.filter(el=>!movingSet.has(el));
  let idx=rest.indexOf(zielEl); if(idx<0) idx=rest.length;
  const neu=[...rest.slice(0,idx), ...movingEls, ...rest.slice(idx)];
  const z=movingEls[0];
  const faecher=neu.slice(0,slots.length).map((el,i)=>({fach:i+1, ..._slotDaten(el)}));
  const body={zone:z.dataset.zone, turm:parseInt(z.dataset.turm,10),
              ebene:parseInt(z.dataset.ebene,10), faecher};
  try{
    const r=await fetch("/api/regal_halter",{method:"POST",
      headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)});
    if(!r.ok) throw new Error("HTTP "+r.status);
  }catch(err){ toast("Verschieben fehlgeschlagen: "+err.message); return; }
  rgMoveAus(); _regal=null;
  if(typeof regalHomeLaden==="function") await regalHomeLaden();
  toast("Verschoben");
}

(function(){
  const TH=6;
  document.addEventListener("pointerdown", e=>{
    if(!document.body.classList.contains("rg-move")) return;
    const el=e.target.closest("#regalHome .rg-fach"); if(!el) return;
    _rgDrag={sx:e.clientX, sy:e.clientY, el, active:false, ghost:null, ziel:null,
             ebene:el.closest(".rg-ebene"), moving:null};
  });
  document.addEventListener("pointermove", e=>{
    if(!_rgDrag) return;
    if(!_rgDrag.active){
      if(Math.hypot(e.clientX-_rgDrag.sx, e.clientY-_rgDrag.sy)<TH) return;
      let moving = (_rgSel.has(_rgDrag.el) && _rgSel.size>0) ? [..._rgSel] : [_rgDrag.el];
      moving = moving.filter(m=>m.closest(".rg-ebene")===_rgDrag.ebene);
      const order=[...(_rgDrag.ebene.querySelectorAll(".rg-fach"))];
      moving.sort((a,b)=>order.indexOf(a)-order.indexOf(b));
      _rgDrag.moving=moving; _rgDrag.active=true;
      _rgDrag.ghost=_rgGhost(moving);
      moving.forEach(m=>m.classList.add("rg-source"));
    }
    e.preventDefault();
    const g=_rgDrag.ghost;
    g.style.left=(e.clientX+12)+"px"; g.style.top=(e.clientY-15)+"px";
    g.style.display="none";
    const under=document.elementFromPoint(e.clientX,e.clientY);
    g.style.display="";
    const ziel=(under && under.closest) ? under.closest("#regalHome .rg-fach") : null;
    document.querySelectorAll("#regalHome .rg-drop").forEach(x=>x.classList.remove("rg-drop"));
    if(ziel && ziel.closest(".rg-ebene")===_rgDrag.ebene && !_rgDrag.moving.includes(ziel))
      ziel.classList.add("rg-drop");
    _rgDrag.ziel = (ziel && ziel.closest(".rg-ebene")===_rgDrag.ebene && !_rgDrag.moving.includes(ziel)) ? ziel : null;
  }, {passive:false});
  document.addEventListener("pointerup", e=>{
    if(!_rgDrag) return;
    const d=_rgDrag;
    if(!d.active){
      d.el.classList.toggle("rg-picked");
      if(d.el.classList.contains("rg-picked")) _rgSel.add(d.el); else _rgSel.delete(d.el);
      _rgDrag=null; return;
    }
    if(d.ghost) d.ghost.remove();
    d.moving.forEach(m=>m.classList.remove("rg-source"));
    document.querySelectorAll("#regalHome .rg-drop").forEach(x=>x.classList.remove("rg-drop"));
    _rgDrag=null;
    if(d.ziel) _rgReorder(d.ebene, d.moving, d.ziel);
  });
  document.addEventListener("pointercancel", ()=>{
    if(!_rgDrag) return;
    if(_rgDrag.ghost) _rgDrag.ghost.remove();
    document.querySelectorAll("#regalHome .rg-source,#regalHome .rg-drop")
      .forEach(x=>x.classList.remove("rg-source","rg-drop"));
    _rgDrag=null;
  });
})();


/* ---------------- Einstellungen (Config-in-DB, Phase 1) ---------------- */
async function einstellungenLaden(){
  const ziel=S('#einstellungen'); if(!ziel) return;
  let d; try{ d=await (await fetch('/api/einstellungen')).json(); }
  catch{ ziel.innerHTML='<div class="leer">nicht ladbar</div>'; return; }
  const esc=s=>(s||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  const val=k=>(d[k] && typeof d[k]==='object')?'':(d[k]==null?'':d[k]);
  const gesetzt=k=>(d[k] && typeof d[k]==='object')?d[k].gesetzt:false;
  const sec=(k,label)=>`<label>${label}<input type="password" data-es="${k}" autocomplete="off" placeholder="${gesetzt(k)?'•••• gesetzt — leer = unverändert':'nicht gesetzt'}"></label>`;
  const txt=(k,label,ph)=>`<label>${label}<input type="text" data-es="${k}" value="${esc(''+val(k))}" placeholder="${esc(ph||'')}"></label>`;
  const area=(k,label,ph)=>`<label>${label}<textarea data-es="${k}" rows="3" placeholder="${esc(ph||'')}">${esc(''+val(k))}</textarea></label>`;
  const sel=(k,label,opts)=>`<label>${label}<select data-es="${k}">${opts.map(([v,t])=>`<option value="${v}"${val(k)===v?' selected':''}>${t}</option>`).join('')}</select></label>`;
  const anb=[['keine','Keine KI (nur OCR + Textabgleich)'],['mac-cli','Mac-CLI (Claude-Abo auf dem Mac)'],['mlx','MLX-Server auf einem Mac (lokal)'],['ollama','Ollama (lokal)'],['anthropic','Anthropic (Claude)'],['openai','OpenAI (GPT)'],['google','Google (Gemini)']];
  ziel.innerHTML=`
    <div class="es-gruppe"><h3>KI / Erkennung</h3>
      ${sel('ki_anbieter','Hülle erkennen – Anbieter',anb)}
      ${txt('ki_modell','Hülle erkennen – Modell','leer = Standard, z. B. qwen3-vl:8b, mlx-community/Qwen3-VL-8B-Instruct-4bit')}
      ${sel('ki_anbieter_regal','Regalbrett lesen – Anbieter',[['','wie „Hülle erkennen“'],...anb])}
      ${txt('ki_modell_regal','Regalbrett lesen – Modell','leer = Standard des Anbieters')}
      <div id="esUebersicht" class="klein" style="margin:6px 0 10px"></div>
      ${sec('ki_key_anthropic','API-Key Anthropic')}
      ${sec('ki_key_openai','API-Key OpenAI')}
      ${sec('ki_key_google','API-Key Google')}
      ${txt('ollama_url','Ollama-URL','http://127.0.0.1:11434')}
      ${txt('mlx_url','MLX-Server-URL (Mac)','http://<mac>:8765')}
      ${sec('ki_key_mlx','MLX-Server-Schlüssel (optional)')}
      <div class="klein" style="margin:2px 0 8px">Empfehlung lokal bei 16 GB RAM: Qwen3-VL 8B – als MLX auf einem Apple-Silicon-Mac oder als Ollama <code>qwen3-vl:8b</code>.</div>
      ${sel('ocr_weg','OCR-Weg',[['tesseract','Tesseract (lokal, im Container)'],['ki','KI-Vision (kostet pro Bild)']])}
      <button id="esTest" class="neben" style="margin-top:8px">KI-Verbindung testen</button>
      <div id="esTestErg" class="klein" style="margin-top:6px"></div>
    </div>
    <div class="es-gruppe"><h3>Prompts <span class="klein">(leer = Standard)</span></h3>
      ${area('prompt_cover','Cover erkennen')}
      ${area('prompt_regal','Regalbrett lesen')}
      ${area('prompt_box','Box-Filme auflösen')}
    </div>
    <div class="es-gruppe"><h3>Dienste</h3>
      ${sec('tmdb_token','TMDB-Token (Pflicht für Metadaten)')}
      ${txt('jellyfin_url','Jellyfin-URL','http://…:8096')}
      ${sec('jellyfin_key','Jellyfin-API-Key')}
      ${txt('bark_url','Bark-URL (Push, optional)')}
      ${sec('bark_key','Bark-Key')}
      <label class="es-check"><input type="checkbox" data-es="preis_aktiv" ${(''+val('preis_aktiv'))==='true'?'checked':''}> Preis-/Angebots-Scan aktiv</label>
    </div>
    <div class="es-gruppe"><h3>Über / Hardware</h3>
      ${txt('modul_link','Link zu den 3D-Regal-Modulen','https://…')}
      <a href="/doku.html" target="_blank" rel="noopener" style="display:inline-block;margin-top:6px;color:var(--amber);font-weight:600;font-size:13px">Anleitung &amp; Überblick öffnen →</a>
    </div>
    <button id="esSave" class="haupt" style="width:100%;margin-top:12px">Speichern</button>`;
  kiUebersicht();
}
async function kiUebersicht(){
  const ziel=S('#esUebersicht'); if(!ziel) return;
  try{
    const u=await (await fetch('/api/ki_uebersicht')).json();
    const esc=s=>(''+(s||'')).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
    ziel.innerHTML='<b>Welche KI macht was</b><br>'+u.map(z=>`${esc(z.aufgabe)}: <b>${esc(z.anbieter)}</b>`
      +(z.modell?` · ${esc(z.modell)}${z.standard?' <span style="opacity:.7">(Standard)</span>':''}`:'')).join('<br>');
  }catch{ ziel.textContent=''; }
}
document.addEventListener('click', async e=>{
  if(e.target.id==='esTest'){
    const erg=S('#esTestErg');
    e.target.disabled=true; const alt=e.target.textContent; e.target.textContent='testet …';
    if(erg) erg.textContent='Sende Testbild an das Modell …';
    try{
      const r=await (await fetch('/api/ki_test',{method:'POST'})).json();
      const esc=s=>(''+(s||'')).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
      const zeile=t=>t.ok
        ? `<span style="color:#7bd88f">✓ ${esc(t.zweck||'')} · ${esc(t.anbieter)} erreichbar (Modell ${esc(t.modell||'Standard')}) — Antwort: „${esc((t.antwort||'').slice(0,60))}"</span>`
        : `<span style="color:#e88">✕ ${esc(t.zweck||'')} · ${esc(t.anbieter||'')}: ${esc(t.fehler||'fehlgeschlagen')}</span>`;
      if(erg) erg.innerHTML = (r.tests&&r.tests.length) ? r.tests.map(zeile).join('<br>') : zeile(r);
    }catch(err){ if(erg) erg.innerHTML=`<span style="color:#e88">✕ ${err.message}</span>`; }
    finally{ e.target.disabled=false; e.target.textContent=alt; }
    return;
  }
  if(e.target.id!=='esSave') return;
  const body={};
  document.querySelectorAll('#einstellungen [data-es]').forEach(el=>{
    const k=el.dataset.es;
    if(el.type==='checkbox') body[k]=el.checked?'true':'false';
    else if(el.type==='password'){ if(el.value) body[k]=el.value; }   // nur bei Eingabe ändern
    else body[k]=el.value;
  });
  e.target.disabled=true; e.target.textContent='speichert …';
  try{
    const r=await fetch('/api/einstellungen',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    if(!r.ok) throw new Error('HTTP '+r.status);
    toast('Einstellungen gespeichert'); einstellungenLaden();
  }catch(err){ toast('Fehlgeschlagen: '+err.message); }
  finally{ e.target.disabled=false; e.target.textContent='Speichern'; }
});
