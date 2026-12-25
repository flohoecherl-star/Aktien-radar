// Klickt die ganze Seite mit den aktuellen Daten durch und meldet Fehler, bevor sie aktualisiert wird.
// Aufruf aus dem Repo-Ordner: node scripts/seite_pruefen.js [Ordner mit den Datendateien, sonst data/web]
// Mit „kurz“ als zweiter Angabe nur Stichproben statt jeder Aktie (rund 25 statt 45 Sekunden).
// Ergebnis: 0 = in Ordnung, 1 = Fehler gefunden (Seite nicht aktualisieren), 2 = Prüfung nicht möglich (kein Browser oder keine Daten).
// Alle privaten Angaben hier sind erfunden; der echte Speicher wird nie gelesen.
const http = require("http"), fs = require("fs"), path = require("path");
const REPO = path.resolve(__dirname, ".."), DATEN = path.resolve(process.argv[2] || path.join(REPO, "data/web"));
let chromium; try { ({chromium} = require("playwright")); } catch (e) { console.log("Nicht geprüft: Playwright fehlt."); process.exit(2); }
const lies = f => { const p = f==="/" ? path.join(REPO, "web/index.html") : path.join(DATEN, f);
  if (fs.existsSync(p)) return fs.readFileSync(p); if (/^\/rueckschau(_kurz)?\.json$/.test(f)) return fs.readFileSync(path.join(REPO, "src/aktien_radar"+f)); return null; };
let rows; try { rows = JSON.parse(lies("/ranking.json")).rows; } catch (e) { console.log("Nicht geprüft: ranking.json fehlt oder ist kaputt."); process.exit(2); }

const key = r => `${r.m}:${r.t}`, mitKurs = rows.filter(r => r.k>0 && r.lk==null), tag = n => new Date(Date.now()-n*864e5).toISOString().slice(0,10);
const zehn = (() => { try { return JSON.parse(lies("/tenbagger.json")).rows; } catch (e) { return []; } })();
// VERSATZ=5 wählt andere Testaktien: findet Fehler, die nur bei bestimmten Kursen oder Lücken auftreten
const V = +process.env.VERSATZ || 0, nimm = i => mitKurs[(i+V*37)%mitKurs.length], S = nimm(11);  // bekommt im Test einen erfundenen Aktiensplit 10 zu 1
const [A, B, C] = [nimm(3), nimm(Math.floor(mitKurs.length/2)), nimm(mitKurs.length-5)];
// Erfunden: Ein paar Aktien gelten als nicht mehr gehandelt. Sie dürfen nirgends als Treffer zählen
const WEG = new Set(mitKurs.filter((r, i) => i%12===5 && ![A, B, C, S].includes(r)).map(key)); rows.forEach(r => { if (WEG.has(key(r))) r.lk = tag(40); });
const QTEST = [[A, ["2026-09", 90, -10, 5, 9]], [B, ["2026-09", 110, 10, 5, 9]], [S, ["2026-09", 110, 10, 12, 9]]];  // schlechter, gemischt, besser
const fakt = t => [{t, q:"Beispielquelle", url:"https://example.com/", d:tag(30), ok:1}];
const SPEICHER = {  // erfunden
  _kriterien: {ug:4, ni3:1, mg:2, nd:4, kgv:45, mk:["DE","EU","NEB","US","INT"], hinweis:["tr"]}, _regeln: {verlust:33, sektor:4, ziel_von:7, max:15},
  _favoriten: {f:{[key(S)]:{n:S.n, d:tag(60), k:S.k*9, z:{u:S.k*8, o:S.k*9, d:tag(20)}}, [key(C)]:{n:C.n, d:tag(40), k:C.k*.95, z:{u:C.k*.5, o:C.k*1.2, d:tag(3)}}, ...(zehn[0] ? {[zehn[0].k]:{n:zehn[0].n, d:tag(5), k:10}} : {})}},
  _tag: {d:tag(0), k:{[key(A)]:{p:A.k*1.01, t:tag(0), v:A.k}}, ohne:[B.n], m:[{k:key(A), n:A.n, t:"Erfundene Meldung für den Test.", q:"Beispiel", url:"https://example.com/", d:tag(1)}]},
  "_verlauf-2026-01-05": {t:[A,B,C].map(r => ({k:key(r), p:r.k*.9})).concat([{k:"US:GIBTSNICHT", p:5}]), v:{}, h:{}},
  _plan: {summe:12345}, _notizen: {n:{[key(A)]:{t:"Erfundene Notiz.", d:tag(4)}}},
  k3: {k:key(C), name:C.n, stk:2, kurs:C.k*.8, datum:tag(300), rang:0, verlust:0, pruefen:"", these:"Dritter.", vk:[{d:tag(100), kurs:C.k*.7, stk:2}]}, _dossiers: {f:{[key(A)]:{k:key(A), stand:tag(10), wachstum:fakt("Erfundener Satz."), ausblick:[], abhaengigkeit:[], konkurrenz:[], risiken:fakt("Noch ein Satz.")}}},
  k1: {k:key(A), name:A.n, stk:7, kurs:A.k*.9, datum:tag(200), rang:50, verlust:25, pruefen:tag(-30), these:"Erfundener Grund.", vk:[{d:tag(20), kurs:A.k*1.1, stk:2, g:"Erfunden"}], dv:[{d:tag(60), b:4.2}]},
  k4: {k:key(S), name:S.n, stk:2, kurs:S.k*10, datum:tag(50), rang:0, verlust:25, pruefen:"", these:"Vor dem Split.", vk:[{d:tag(30), kurs:S.k*11, stk:0.5}]},
  k2: {k:key(B), name:B.n, stk:3, kurs:B.k*1.6, datum:tag(90), rang:20, verlust:15, pruefen:tag(3), these:"Zweiter Grund."}};

const fehler = new Set(), hinweise = new Set(), melde = t => fehler.add(t);
{ const n = {}; for (const [, f] of String(lies("/")).matchAll(/^  (?:async )?function (\w+)\(/gm)) n[f] = (n[f]||0)+1; Object.entries(n).filter(([,z]) => z>1).forEach(([f]) => melde(`Funktion ${f} gibt es doppelt, die zweite überschreibt die erste`)); }
const kurz = process.argv[3]==="kurz", ZU_BREIT = 60;  // Pixel: darunter ein Schönheitsfehler (Hinweis), darüber ist die Ansicht kaputt
const server = http.createServer((q, r) => { let x = lies(decodeURIComponent(q.url.split("?")[0]));
  if (x && q.url.startsWith("/ranking.json")) x = JSON.stringify({...JSON.parse(x), rows});
  if (x && q.url.startsWith("/zahlen/")) { const d = JSON.parse(x); for (const [r, l] of QTEST) if (d[key(r)]) d[key(r)].qu = [["2025-09", 100, 1], l]; x = JSON.stringify(d); }
  if (x && q.url.startsWith("/dividenden.json")) { const d = JSON.parse(x); d.sp = {...d.sp, [key(S)]:[[tag(10), 10]]}; x = JSON.stringify(d); } if (!x) { r.writeHead(404); return r.end(); }
  const html = q.url==="/"; r.writeHead(200, {"content-type": html ? "text/html; charset=utf-8" : "application/json"}); r.end(html ? "<!doctype html>"+x : x); });

async function fenster(browser, breite, farbe, speicher, tageVor=0){
  const c = await browser.newContext({viewport:{width:breite, height:844}, colorScheme:farbe}), p = await c.newPage(), name = `${breite} ${farbe}`;
  p.setDefaultTimeout(9000);
  if (tageVor) await p.clock.install({time:new Date(Date.now()+tageVor*864e5)});
  p.on("pageerror", e => melde(`${name}: Skriptfehler: ${e.message}`));
  p.on("console", m => { if (m.type()==="error" && !/Failed to load resource/.test(m.text())) melde(`${name}: Konsole: ${m.text().slice(0,160)}`); });
  await p.route(u => !u.href.startsWith(`http://localhost:${server.address().port}/`), r => r.fulfill({body:""}));
  await p.addInitScript(st => { const cbs = []; window.__schreibt = []; window.__st = st; const snap = window.__neu = () => cbs.forEach(cb => cb({docs:Object.entries(st).map(([id,d]) => ({id, data:() => JSON.parse(JSON.stringify(d))}))}));
    const col = {onSnapshot:f => { cbs.push(f); setTimeout(snap, 40); return () => {}; }, doc:id => ({set:async v => { if (window.__kaputt) throw new Error("kein Netz"); window.__schreibt.push(id); st[id] = v; setTimeout(snap, 20); }, delete:async () => { window.__schreibt.push("-"+id); delete st[id]; setTimeout(snap, 20); }}), add:async v => { if (window.__kaputt) throw new Error("kein Netz"); window.__schreibt.push("+"); st["n"+Date.now()] = v; setTimeout(snap, 20); }};
    // nachgestelltes Claude: ein guter Satz, einer ohne Quelle, einer mit gefährlicher Adresse, einer mit Code im Text
    const frag = (x, o) => { (window.__ki ??= []).push({x, netz:!!o?.webSearch}); }, ki = async (x, o) => { frag(x, o); o.onText?.({text:"Teil", delta:"Teil"}); return {text:"Erfundene Antwort <b>x</b>", sources:[{url:"https://example.com/q", title:"Beispielquelle"}, {url:"javascript:alert(1)", title:"böse"}]}; };
    ki.limits = async () => ({webSearch:true}); ki.json = async (x, o) => { frag(x, o); return {wachstum:[{t:"Erfundener Satz mit Quelle.", q:"Quelle A", url:"https://example.com/a", d:"2026-01-02"}, {t:"Erfundener Satz ohne Quelle."}], risiken:[{t:"Gefährliche Adresse im Satz.", url:"javascript:alert(1)"}, {t:"Code <img src=x onerror=window.__boese=1> im Text", url:"https://example.com/b", q:"Quelle B", d:"heute"}], ausblick:"kein Feld"}; };
    window.claude = {use:async n => n==="db" ? {collection:() => col} : n==="user" ? {id:async () => "test"} : n==="downloads" ? {save:async x => { window.__datei = x; }} : n==="sample" ? ki : null}; }, speicher);
  await p.goto(`http://localhost:${server.address().port}/`);
  await p.waitForFunction(() => document.getElementById("v-heute")?.innerText.length > 120, null, {timeout:20000}).catch(() => melde(`${name}: Startseite bleibt leer`));
  await p.waitForTimeout(400);
  const pruefe = async wo => { const [quer, wort] = await p.evaluate(() => [document.documentElement.scrollWidth-innerWidth,
    (document.querySelector("main,body").innerText.match(/.{0,40}(\bundefined\b|\bNaN\b|\[object |\bInfinity\b|∞|(^|[^a-zäöü] ?)\bnull\b(?! ))[^\n]{0,30}/) || [])[0]]);
    // Zweispaltenraster: Ein drittes Element rutscht in die falsche Spalte und lässt sie leer
    const raster = await p.evaluate(() => [...document.querySelectorAll(".det,.hgrid")].filter(e => e.offsetParent && e.children.length!==2).length); if (raster) melde(`${name}, ${wo}: Spalten falsch belegt`);
    if (quer>0) (quer>ZU_BREIT ? fehler : hinweise).add(`${name}, ${wo}: Seite ist ${quer} Pixel zu breit`); if (wort) melde(`${name}, ${wo}: Text „${wort.trim()}“`); };
  { const roh = p.innerText.bind(p); p.innerText = async (...a) => (await roh(...a)).replace(/\u00a0/g, " "); }  // geschützte Leerzeichen zählen wie normale
  const klick = async (n, v) => p.evaluate(([n,v]) => { const b = document.createElement("button"); b.dataset[n] = v; document.body.appendChild(b); b.click(); b.remove(); }, [n,v]);
  const reiter = async t => { await p.click(`#dtabs [data-dtab="${t}"]`); await p.waitForTimeout(120); };  // k Käufe, p Planung, e Eintragen
  return {p, c, name, pruefe, klick, reiter};
}

// Ungewöhnliche Depots: Kaufkurs 0, unbekannte Aktie, dieselbe dreimal, winzige Stücke, viele Aktien, halb leere Einträge
async function seltsameDepots(browser){
  const kauf = (r, o={}) => ({k:key(r), name:r.n, stk:2, kurs:r.k*.9, datum:tag(80), ...o}), viele = mitKurs.filter((_, i) => i%Math.ceil(mitKurs.length/14)===0), basis = {_regeln:SPEICHER._regeln, _kriterien:SPEICHER._kriterien}, namen = {}; rows.forEach(r => namen[r.n] = (namen[r.n]||0)+1); const [einmal, einmal2] = mitKurs.filter(r => namen[r.n]===1).slice(20, 22);
  const faelle = {"nur Kaufkurs 0":{...basis, a:kauf(A, {kurs:0})}, "auch Kaufkurs 0":{...basis, a:kauf(A, {kurs:0}), b:kauf(B)}, "unbekannte Aktie":{...basis, a:{k:"US:GIBTSNICHT", name:"Unbekannt", stk:3, kurs:10, datum:tag(80)}}, "dreimal dieselbe":{...basis, a:kauf(A), b:kauf(A, {stk:.0001}), c:kauf(A, {datum:tag(900)})},
    "viele Aktien":{...basis, ...Object.fromEntries(viele.map((r, i) => ["v"+i, kauf(r, {stk:i+1})]))}, "neues Kürzel":{...basis, a:{...kauf(einmal), k:"NEB:ALTESKUERZEL.XX"}, _favoriten:{f:{"US:ALT2":{n:einmal2.n, d:tag(9), k:1}}}}, "halb leere Einträge":{...basis, a:{k:key(A), name:null, stk:"zwei", kurs:null}, b:{}, c:kauf(B)}};
  for (const [titel, sp] of Object.entries(faelle)) {
    const {p, c, pruefe, klick, reiter} = await fenster(browser, 390, "light", sp);
    try {
      await pruefe(`Depot „${titel}“ Heute`); await p.click('#views [data-v="mein"]');
      for (const t of ["k","p","e"]) { await reiter(t); await p.waitForTimeout(t==="p" ? 700 : 150); await pruefe(`Depot „${titel}“ ${t}`); }
      if (titel==="neues Kürzel") { await reiter("k"); if (/[Nn]icht mehr im Radar/.test(await p.innerText("#v-mein"))) melde("Umbenannte Aktie im Depot nicht wiedergefunden"); await p.click('#views [data-v="fav"]'); await p.waitForTimeout(200); if (!(await p.innerText("#v-fav")).includes(einmal2.n)) melde("Umbenannter Favorit nicht wiedergefunden"); }
      for (const v of ["ergaenzen","buch","termine"]) { await klick("gehe", v); await p.waitForTimeout(200); await pruefe(`Depot „${titel}“ ${v}`); }
    } catch (e) { melde(`Depot „${titel}“: Abbruch: ${e.message.split("\n")[0]}`); }
    await c.close();
  }
}
// Speichern scheitert (kein Netz): Jede Stelle muss es sagen, und Getipptes darf nicht verloren gehen
async function ohneNetz(browser){
  const {p, c, klick, reiter} = await fenster(browser, 390, "light", JSON.parse(JSON.stringify(SPEICHER))), soll = (ok, t) => { if (!ok) melde("Ohne Netz: "+t); };
  try {
    await p.evaluate(() => { window.__kaputt = true; }); await klick("aktie", key(A)); await p.waitForTimeout(300);
    await p.fill('form.notiz textarea', "Erfundener Entwurf"); await p.click('form.notiz [type="submit"]'); await p.waitForTimeout(150); soll(/Nicht gespeichert/.test(await p.innerText("form.notiz")), "Notiz meldet den Fehler nicht");
    await klick("fav", key(A)); await p.waitForTimeout(250); soll(await p.isVisible("#ngs"), "Merken meldet den Fehler nicht"); soll(await p.inputValue('form.notiz textarea')==="Erfundener Entwurf", "Notiz-Entwurf ist nach „Merken“ weg");
    await p.click('#views [data-v="mein"]'); await reiter("p"); const f = p.locator('.kern input[name="etf"]'); await p.evaluate(() => document.querySelectorAll(".kern details").forEach(d => d.open = true)); await f.fill("4321"); await p.click('.kern [type="submit"]'); await p.waitForTimeout(250); soll(await f.inputValue()==="4321", "ETF-Betrag ist nach dem Fehler weg");
  } catch (e) { melde(`Ohne Netz: Abbruch: ${e.message.split("\n")[0]}`); }
  await c.close();
}
// Neue Daten treffen ein, während getippt wird: Eingabe und Cursor bleiben
async function mittenImTippen(browser){
  const {p, c, klick, reiter} = await fenster(browser, 390, "light", JSON.parse(JSON.stringify(SPEICHER)));
  const tippe = async (sel, text, was) => { await p.evaluate(() => document.querySelectorAll("details").forEach(d => { if (d.offsetParent) d.open = true; })); const f = p.locator(sel).first(); await f.click(); await f.fill(text); await p.evaluate(() => window.__neu()); await p.waitForTimeout(200);
    if (await f.inputValue()!==text) melde(`Beim Tippen verloren: ${was}`); else if (!await f.evaluate(e => e===document.activeElement)) melde(`Beim Tippen springt der Cursor weg: ${was}`); };
  try {
    await klick("gehe", "mein"); await p.waitForTimeout(300); await p.click('#holds [data-hakt="vk"][data-hid="k2"]'); await p.waitForTimeout(100); await tippe('form.buch [name="kurs"]', "99", "Verkaufskurs");
    await reiter("p"); await tippe('.kern input[name="etf"]', "4321", "ETF-Betrag"); await klick("gehe", "ergaenzen"); await p.waitForTimeout(200); if (await p.locator('form.plan input[name="kbetrag"]').count()) await tippe('form.plan input[name="kbetrag"]', "777", "Kaufplan");
    await klick("aktie", key(A)); await p.waitForTimeout(200); await tippe("form.notiz textarea", "Halbfertig", "Notiz");
  } catch (e) { melde(`Mitten im Tippen: Abbruch: ${e.message.split("\n")[0]}`); }
  await c.close();
}
// Uhr vorgestellt: Mit alten Daten darf nicht grün „Nichts zu tun“ stehen
async function alteDaten(browser){
  const {p, c, pruefe} = await fenster(browser, 390, "light", {_kriterien:SPEICHER._kriterien}, 40);
  try { await pruefe("Heute mit alten Daten"); if (!/Die Daten sind alt/.test(await p.innerText("#v-heute"))) melde("Kurse sind 40 Tage alt, aber „Heute“ warnt nicht"); }
  catch (e) { melde(`Alte Daten: Abbruch: ${e.message.split("\n")[0]}`); }
  await c.close();
}
async function rundgang(browser, breite, farbe, speicher, aktien, firmen){
  const {p, c, pruefe, klick, reiter, name} = await fenster(browser, breite, farbe, speicher);
  try {
    await pruefe("Heute");
    if (speicher._kriterien) { await p.click('#views [data-v="top"]'); await p.waitForTimeout(300); if (!/nicht mehr im Radar/.test(await p.innerText("#v-top"))) melde(`${name}: „Was sich geändert hat“ fehlt in den Top 10`); }
    for (const v of await p.$$eval("#views [data-v]", l => l.map(b => b.dataset.v))) { await p.click(`#views [data-v="${v}"]`); await p.waitForTimeout(250); await pruefe(v); }
    await p.click('#views [data-v="mehr"]'); const mehr = await p.$$eval("#v-mehr [data-gehe]", l => l.map(b => b.dataset.gehe)); if (mehr.length<10) melde(`${name}: „Mehr“ zeigt nur ${mehr.length} Bereiche`);
    for (const v of mehr) { await p.click('#views [data-v="mehr"]'); await p.click(`#v-mehr [data-gehe="${v}"]`); await p.waitForTimeout(v==="check" ? 1300 : 250); await p.evaluate(() => document.querySelectorAll("details").forEach(d => { if (d.offsetParent) d.open = true; })); await pruefe(v); }
    for (const t of ["top","sek"]) { await klick("tm", t); await p.waitForTimeout(200); await pruefe("Top "+t); }
    await klick("zehn", ""); await p.waitForTimeout(250); await p.evaluate(() => document.querySelectorAll("#v-zehn details").forEach(d => d.open = true)); await pruefe("Tenbagger");
    for (const k of firmen) { await klick("zehn", k); await p.waitForTimeout(40); await pruefe("Tenbagger "+k); }
    const tabs = await (async () => { await klick("aktie", aktien[0]); await p.waitForTimeout(300); return p.$$eval("#v-aktie [data-at]", l => [...new Set(l.map(b => b.dataset.at))]); })();
    for (const k of aktien) { await klick("aktie", k); await p.waitForTimeout(110); await pruefe(k); for (const t of tabs.slice(1)) { await klick("at", t); await p.waitForTimeout(t==="zahlen" ? 90 : 25); await pruefe(`${k} ${t}`); } }
    const schreibt = (await p.evaluate(() => window.__schreibt)).filter(x => !x.startsWith("_verlauf-")); if (schreibt.length) melde(`${name}: Die Seite hat beim Ansehen gespeichert: ${schreibt.join(", ")}`);
  } catch (e) { melde(`${name}: Abbruch: ${e.message.split("\n")[0]}`); }
  await c.close();
}

// Eintragen, ändern, sichern: prüft, was wirklich in den (erfundenen) Speicher geschrieben wird
async function bedienung(browser){
  const {p, c, pruefe, klick, reiter, name} = await fenster(browser, 390, "light", JSON.parse(JSON.stringify(SPEICHER)));
  const soll = (ok, t) => { if (!ok) melde("Bedienung: "+t); }, doc = id => p.evaluate(id => window.__st[id] ?? null, id);
  try {
    await klick("gehe", "mein"); await p.waitForTimeout(500);
    if (lies("/dividenden.json")) { const t = (await p.$$eval("#holds article", l => l.map(x => x.textContent.replace(/\u00a0/g, " ")))).find(t => t.includes("Vor dem Split.")) || ""; soll(/Aktiensplit am .*wurden 10/.test(t) && /Noch 15 von 20 Stück/.test(t) && /Seit Kauf[+-]?0,0 %/.test(t), "Aktiensplit falsch umgerechnet: "+t.slice(0,300)); }
    if (lies("/dividenden.json")) { await p.click('#views [data-v="fav"]'); await p.waitForTimeout(200); const z = v => v.toLocaleString("de-DE", {minimumFractionDigits:2, maximumFractionDigits:2}), t = await p.innerText("#v-fav"); soll(t.includes(`${z(Math.round(S.k*80)/100)} bis ${z(Math.round(S.k*90)/100)} €`), `Kaufzone nach Split falsch (${S.n}, Kurs ${S.k}): ${(t.match(/Kaufzone[^\n]*/g)||[]).join(" | ")}`); await klick("gehe", "mein"); await p.waitForTimeout(400); }
    soll(/Verkauft und eingenommen/.test(await p.innerText("#v-mein")), "Abschnitt „Verkauft“ fehlt");
    soll(!(await p.innerText("#holds")).includes(C.n+"\n"), "ganz verkaufte Aktie steht noch im Bestand");
    await p.waitForTimeout(500); if (lies("/fx.json")) soll(await p.locator("#dverlauf svg path, #dverlauf svg polyline").count()>0, "Wertverlauf fehlt");
    await p.click('#holds [data-hakt="vk"][data-hid="k2"]'); await p.waitForTimeout(100); await p.fill('form.buch [name="stk"]', "99"); await p.click('form.buch [type="submit"]'); await p.waitForTimeout(80);
    soll(/bis 3/.test(await p.innerText("form.buch")), "zu viele Stücke werden nicht abgelehnt");
    await p.fill('form.buch [name="stk"]', "1,5"); await p.fill('form.buch [name="kurs"]', "1.234,50"); await p.click('form.buch [type="submit"]'); await p.waitForTimeout(250);
    const h = await doc("k2"); soll(h?.vk?.length===1 && h.vk[0].stk===1.5 && h.vk[0].kurs===1234.5 && h.stk===3 && !("stk0" in h) && h.these==="Zweiter Grund.", "Verkauf falsch gespeichert: "+JSON.stringify(h)); await pruefe("nach Verkauf");
    await reiter("p"); soll(/Steuerfrei in/.test(await p.innerText("#aufteilung")) && !(await p.isVisible("#holds")), "Freibetrag fehlt oder Reiter trennt nicht"); await reiter("k");
    await klick("gehe", "mein"); await p.waitForTimeout(150); await p.click('#holds [data-hakt="dv"][data-hid="k2"]'); await p.fill('form.buch [name="b"]', "7,35"); await p.click('form.buch [type="submit"]'); await p.waitForTimeout(250); soll((await doc("k2"))?.dv?.[0]?.b===7.35, "Dividende falsch gespeichert");
    await p.click('#holds [data-edit="k2"]'); await p.fill("#hstk", "1"); await p.click("#hsave"); await p.waitForTimeout(150); soll((await doc("k2"))?.stk===3, "Stückzahl unter die schon verkauften gesenkt"); await p.fill("#hstk", "4"); if (await p.isVisible("#htrotz")) await p.check("#htrotz"); await p.click("#hsave"); await p.waitForTimeout(250);
    const g = await doc("k2"); soll(g?.stk===4 && g.vk?.length===1 && g.dv?.length===1, "beim Ändern gehen Verkäufe oder Dividenden verloren: "+JSON.stringify(g));
    for (let i = 0; i<2; i++) { await p.click('#verkauft [data-vkweg^="k2|vk"]'); await p.waitForTimeout(200); } soll(!(await doc("k2"))?.vk, "Verkauf lässt sich nicht entfernen");
    await reiter("e"); await p.evaluate(() => document.getElementById("sicherbox").open = true); await p.waitForTimeout(150); const text = await p.inputValue("#stext"), alles = JSON.parse(text);
    soll(alles.daten.k1 && alles.daten._regeln && alles.daten._notizen && !alles.daten._dossiers, "Sicherung unvollständig");
    await p.click("#sdatei"); await p.waitForTimeout(80); const datei = await p.evaluate(() => window.__datei); soll(/\.json$/.test(datei?.filename) && datei.data===await p.inputValue("#stext"), "Datei speichern geht nicht");
    delete alles.daten.k1.these; alles.daten.k1.stk = 999; alles.daten.neu1 = {k:key(B), name:"Zurückgeholt", stk:1, kurs:5, datum:tag(9)};
    await p.fill("#szurueck", JSON.stringify(alles)); await p.click("#spruef"); await p.click("#sholen"); await p.waitForTimeout(300);
    soll((await doc("neu1"))?.name==="Zurückgeholt", "Zurückholen ergänzt nichts"); soll((await doc("k1"))?.stk===7, "Zurückholen hat Vorhandenes überschrieben");
    await klick("aktie", key(B)); await p.waitForTimeout(250); await p.fill('form.notiz textarea', "Neue Notiz"); await p.click('form.notiz [type="submit"]'); await p.waitForTimeout(200);
    const n = (await doc("_notizen"))?.n; soll(n?.[key(B)]?.t==="Neue Notiz" && n?.[key(A)]?.t==="Erfundene Notiz.", "Notiz falsch gespeichert"); await pruefe("nach Notiz");
    await klick("at", "fakten"); await p.waitForTimeout(250); await p.click("[data-kisuche]"); await p.waitForTimeout(350); const f1 = (await doc("_ki"))?.f?.[key(B)], kt = await p.innerText("#v-aktie");
    soll(f1?.wachstum?.length===1 && f1.risiken?.length===1 && !f1.ausblick?.length, "Claude-Fakten ohne gültige Quelle werden nicht verworfen: "+JSON.stringify(f1)); soll(/Nicht nachgeprüft/.test(kt) && /Erfundener Satz mit Quelle/.test(kt) && !/ohne Quelle\./.test(kt), "Claude-Fakten falsch angezeigt"); await pruefe("Claude-Fakten");
    const div = lies("/dividenden.json") && JSON.parse(lies("/dividenden.json")), zahler = div && rows.find(r => div.w[key(r)]?.y>0 && r.kz?.kl>0 && r.lk==null);
    if (zahler) { await klick("aktie", key(zahler)); await klick("at", "zahlen"); await p.waitForTimeout(400); soll(/Dividende/.test(await p.innerText("#akzahlen")), "Dividende fehlt bei "+zahler.n); const soll100 = {US:74.45, NO:48.625, CH:54.45, FR:62.129, GB:73.625}, land = {US:"US", "OL":"NO", SW:"CH", PA:"FR", L:"GB"};  // von Hand gerechnet: 100 − Abzug − (25 − angerechnet) × 1,055
      for (const [l, w] of Object.entries(soll100)) { const r = rows.find(r => div.w[key(r)]?.y>0 && r.k!=null && r.lk==null && (r.isin ? r.isin.startsWith(l) : land[r.m==="US" ? "US" : r.t.split(".").pop()]===l)); if (!r) continue; await klick("aktie", key(r)); await klick("at", "zahlen"); await p.waitForTimeout(350); const q = await p.innerText("#qst").catch(() => ""); soll(q.includes(`rund ${Math.round(w)} €`), `Quellensteuer ${l} falsch bei ${r.n}: ${q.slice(0,120)}`); } await klick("aktie", key(B)); await klick("at", "fakten"); await p.waitForTimeout(200); }
    await p.fill("#kiq", "Warum steigt der Umsatz?"); await p.click("form.kif [type=submit]"); await p.waitForTimeout(350); soll(/Erfundene Antwort <b>x<\/b>/.test(await p.innerText("#kibox")) && await p.locator('#kibox a[href^="javascript"]').count()===0 && !(await p.evaluate(() => window.__boese)), "Antwort von Claude falsch oder unsicher angezeigt");
    const hin = await p.evaluate(() => window.__ki.map(k => k.x).join("\n")); soll(hin.includes(B.n) && !/Neue Notiz|Erfundene Notiz|Zweiter Grund|Zurückgeholt|\bDepot\b|Kaufkurs|Stückzahl/.test(hin), "private Daten in der Frage an Claude");
    await p.click('#views [data-v="treffer"]'); await p.waitForTimeout(150); await p.evaluate(() => document.querySelector(".sfd").open = true); await p.click("[data-sfneu]"); await p.selectOption('[data-sf="k"]', "mg"); await p.fill('[data-sf="v"]', "30"); await p.waitForTimeout(150);
    const erwartet = rows.filter(r => r.lk==null && r.kz?.mg>=30).length; soll((await p.innerText("#anz")).startsWith(erwartet.toLocaleString("de-DE")+" von"), `Filter Marge ab 30: ${await p.innerText("#anz")}, erwartet ${erwartet}`);
    await p.click("[data-sfspeichern]"); await p.waitForTimeout(200); const fl = (await doc("_filter"))?.l; soll(fl?.length===1 && fl[0].f[0].k==="mg" && fl[0].f[0].v===30, "Suche nicht gemerkt"); await p.click("[data-sfleer]"); await p.click("[data-sfla]"); await p.waitForTimeout(120); soll((await p.innerText("#anz")).startsWith(erwartet.toLocaleString("de-DE")+" von"), "gemerkte Suche liefert etwas anderes"); await pruefe("Suche mit Filter");
    await p.click("[data-sfdel]"); await p.waitForTimeout(150); soll(!(await doc("_filter"))?.l?.length, "gemerkte Suche lässt sich nicht löschen");
    await klick("gehe", "ergaenzen"); await p.waitForFunction(() => !/wird gerechnet/.test(document.getElementById("v-ergaenzen").innerText), null, {timeout:9000}).catch(() => melde("Bedienung: „Was ergänzt dein Depot?“ rechnet nicht zu Ende"));
    { const t = await p.innerText("#v-ergaenzen"); soll(!lies("/kurse/00.json") || /Schwankung \d+ % → \d+ %/.test(t), "„Was ergänzt dein Depot?“ zeigt keine Schwankung"); soll(!lies("/rueckschau.json") || await p.locator("#erganz .vkl li").count()>=5, "„Was ergänzt dein Depot?“: Zahl der Aktien fehlt"); soll(/Sektor|Du hast schon/.test(t), "„Was ergänzt dein Depot?“ zeigt keine Sektoren"); await pruefe("Ergänzen"); }
    if (JSON.parse(lies("/rueckschau.json")||"{}").verkauf) { await klick("gehe", "verkauf"); await p.waitForTimeout(400); soll(await p.locator("#v-verkauf .vkl li").count()===14, "„Wann verkaufen?“ zeigt nicht zweimal sieben Zeichen"); soll(await p.locator("#stutzen tbody tr").count()===5, "Vergleich Stutzen fehlt"); }
    // „Was ist neu?“: jeder Punkt öffnet seine Ansicht, der Hinweis auf „Heute“ verschwindet danach
    { await klick("gehe", "heute"); await p.waitForTimeout(250); soll(await p.locator("#neuhin").count()===1, "Hinweis auf Neues fehlt"); await p.click("#neuhin"); await p.waitForTimeout(200); const n = await p.locator("#v-neu .mk").count(); soll(n>5, "„Was ist neu?“ ist leer"); await pruefe("Was ist neu");
      for (let i = 0; i<n; i++) { await klick("gehe", "neu"); await p.waitForTimeout(60); const b = p.locator("#v-neu .mk").nth(i), z = await b.getAttribute("data-gehe"), tab = await b.getAttribute("data-dtab"), an = await b.getAttribute("data-anker"), name = await b.locator("b").innerText(); await b.click(); await p.waitForTimeout(120); soll(await p.isVisible("#v-"+z) && (!tab || await p.getAttribute(`#dtabs [data-dtab="${tab}"]`, "aria-pressed")==="true"), `„Was ist neu?“: ${name} öffnet nicht`); if (an && await p.locator("#"+an+":visible").count()) { await p.waitForTimeout(900); const o = await p.evaluate(an => { const k = document.getElementById(an).getBoundingClientRect(); return [k.top, innerHeight, document.documentElement.scrollHeight-innerHeight-scrollY]; }, an); soll(o[0]>-60 && (o[0]<120 || o[2]<4), `„Was ist neu?“: ${name} rollt nicht zur Karte (${Math.round(o[0])} px)`); } }
      await klick("gehe", "heute"); await p.waitForTimeout(250); soll(await p.locator("#neuhin").count()===0, "Hinweis auf Neues bleibt stehen"); }
    // Suche unter „Mehr“: Alltagswort, Aktie, Begriff, Sprung in den richtigen Reiter
    { await klick("gehe", "mehr"); await p.waitForTimeout(150); const such = async q => { await p.fill("#mq", q); await p.waitForTimeout(80); return p.innerText("#mfund"); };
      soll(/Härtetest/.test(await such("crash")) && !(await p.isVisible("#mliste")), "Mehr-Suche findet „crash“ nicht"); soll(/Vorabpauschale/.test(await such("Steuer")) && /Steuerfreibetrag/.test(await p.innerText("#mfund")), "Mehr-Suche findet „Steuer“ nicht"); soll((await such(B.n)).includes(B.n), "Mehr-Suche findet keine Aktie"); soll(/Nichts gefunden/.test(await such("xqzxqz")), "Mehr-Suche ohne Treffer schweigt");
      await such("trump"); await p.click("#mfund .mk"); await p.waitForTimeout(500); soll(await p.isVisible("#v-sonder #trump") || !lies("/sonder.json"), "Mehr-Suche springt nicht zu „Politik“"); await klick("gehe", "mehr"); await p.waitForTimeout(150); await such("backup"); await p.click("#mfund .mk"); await p.waitForTimeout(300); soll(await p.isVisible("#sicherbox"), "Mehr-Suche springt nicht zu „Eintragen“");
      await klick("gehe", "mehr"); await p.waitForTimeout(150); await such("ebitda"); await p.click("#mfund [data-lexw]"); await p.waitForTimeout(250); soll(/EBITDA/.test(await p.innerText("#lexl")) && !/Dividende/.test(await p.innerText("#lexl")), "Mehr-Suche öffnet den Begriff nicht"); await klick("gehe", "mehr"); await p.waitForTimeout(100); await p.fill("#mq", ""); soll(await p.isVisible("#mliste"), "Liste kommt nach dem Suchen nicht zurück"); }
    if (JSON.parse(lies("/rueckschau.json")||"{}").warten) { await klick("gehe", "kaufen"); await p.waitForTimeout(300); soll(await p.locator("#v-kaufen .r-card:not(#kgvstudie) tbody tr").count()===12 && await p.locator("#kgvstudie tbody tr").count()===6, "„Wann kaufen?“ unvollständig"); await pruefe("Wann kaufen"); }
    // Tagebuch, Kaufplan, Zielanteil, Umsatzregel, gelesene Quartale: speichern genau das Eingetragene und lassen den Rest stehen
    { const frei = mitKurs.find(r => ![A,B,C,S].includes(r)), k = key(frei); await klick("aktie", k); await p.waitForTimeout(250); await p.click("#kcheck details.plain summary"); await p.fill('.buch2 [name="g"]', "Erfunden <b>zu teuer</b>"); await p.click('.buch2 [type="submit"]'); await p.waitForTimeout(250);
      const b = await doc("_buch"); soll(b?.e?.length===1 && b.e[0].k===k && b.e[0].p===frei.k && b.e[0].g==="Erfunden <b>zu teuer</b>", "Tagebuch falsch gespeichert: "+JSON.stringify(b)); await klick("gehe", "buch"); await p.waitForTimeout(250); const t = await p.innerText("#v-buch"); soll(t.includes("Erfunden <b>zu teuer</b>") && t.includes(frei.n) && /Noch kein Ergebnis/.test(t), "Tagebuch zeigt den Eintrag nicht"); await pruefe("Tagebuch");
      await p.click("[data-buchweg]"); await p.waitForTimeout(80); soll((await doc("_buch")).e.length===1, "Tagebuch löscht ohne Nachfrage"); await p.click("[data-buchweg]"); await p.waitForTimeout(200); soll((await doc("_buch")).e.length===0, "Tagebuch löscht nicht"); }
    { await klick("gehe", "ergaenzen"); await p.waitForTimeout(300); await p.fill('#kplan [name="kbetrag"]', "500"); await p.fill('#kplan [name="kmonate"]', "1,5"); await p.click('#kplan [type="submit"]'); await p.waitForTimeout(100); soll(/ganze Zahl/.test(await p.innerText("#kplan")) && !(await doc("_plan")).kbetrag, "Kaufplan nimmt halbe Monate an");
      await p.fill('#kplan [name="kmonate"]', "2"); await p.fill('#kplan [name="kgebuehr"]', "10"); await p.click('#kplan [type="submit"]'); await p.waitForTimeout(300); const d = await doc("_plan"), t = await p.innerText("#kplan"); soll(d.kbetrag===500 && d.kmonate===2 && d.kgebuehr===10 && d.summe===12345, "Kaufplan falsch gespeichert: "+JSON.stringify(d)); soll(/Gebühren: 2,0 %/.test(t) && /Ab 1\.000 €/.test(t) && /Noch \d+ K/.test(t), "Kaufplan rechnet falsch: "+t.slice(0,300)); await pruefe("Kaufplan"); }
    { const vorher = await doc("_regeln"); await klick("umregel", ""); await p.waitForTimeout(250); const d = await doc("_regeln"); soll(d?.umsatzjahr===0 && Object.entries(vorher).every(([k,v]) => k==="stand" || JSON.stringify(d[k])===JSON.stringify(v)) && !("id" in d), "Umsatzregel verändert andere Regeln: "+JSON.stringify(d)); }
    { await klick("gehe", "heute"); await p.waitForFunction(() => document.querySelector("#ampel .amp"), null, {timeout:6000}).catch(() => melde("Bedienung: Quartals-Ampel fehlt")); { const t = (await p.innerText("#ampel")).replace(/\s+/g, " "); for (const [r, w] of [[A, "Umsatz -10 %, Gewinn -44 %, Marge 6 statt 9 % Quartal bis 09/2026, gegen Vorjahr · beides schlechter"], [B, "Marge 5 statt 9 % Quartal bis 09/2026, gegen Vorjahr · gemischt"], [S, "Gewinn +33 %, Marge 11 statt 9 % Quartal bis 09/2026, gegen Vorjahr · beides besser"]]) if (rows.find(x => key(x)===key(r)).kf!=null) soll(t.replace(/([-+]\d+),0 %/g,"$1 %").includes(w), `Ampel falsch bei ${key(r)}: ${t.slice(0,500)}`); soll(await p.locator("#v-heute .ruhe").count()===0, "Nichts zu tun, obwohl eine Ampel rot ist"); } await pruefe("Ampel"); if (await p.locator("[data-gelesen]").count()) { await p.click("[data-gelesen]"); await p.waitForTimeout(300); soll(Object.keys((await doc("_gesehen"))?.q||{}).length>0 && await p.locator("[data-gelesen]").count()===0, "Quartale lassen sich nicht als gelesen markieren"); } }
    // Steuerplan: älteste Stücke zuerst, nie mehr Gewinn als frei ist, nie mehr Stücke als da sind
    { const x = await p.evaluate(() => null); void x; await klick("gehe", "mein"); await p.waitForTimeout(300); await reiter("p"); const t = await p.innerText("#steuer"); soll(/Freibetrag genutzt/.test(t) && /Keine Steuerberatung/.test(t), "Steuerplan fehlt"); for (const m of t.matchAll(/bringt ([\d.]+) € Gewinn/g)) soll(+m[1].replace(/\./g,"")<=1000+1, "Steuerplan nimmt zu viel Gewinn mit: "+m[0]); await pruefe("Steuerplan"); if (new Date().getMonth()===11) { await klick("gehe", "heute"); await p.waitForTimeout(300); const da = await p.locator("#steuerheute").count(), soll1 = /spart später rund/.test(t); soll((da===1)===soll1, "Steuerhinweis im Dezember passt nicht zum Steuerplan"); if (da) { await p.click("#steuerheute button"); await p.waitForTimeout(300); soll(await p.isVisible("#steuer"), "Steuerhinweis öffnet nicht die Planung"); } else { await klick("gehe", "mein"); await p.waitForTimeout(250); } }
      { await p.waitForFunction(() => document.querySelectorAll("#v-mein .sprung button").length>=3, null, {timeout:6000}).catch(() => melde("Bedienung: Sprungleiste im Depot fehlt")); const z = await p.locator("#v-mein .sprung button").last(), an = await z.getAttribute("data-anker"); await z.click(); await p.waitForTimeout(1200); const oben = await p.evaluate(a => { const r = document.getElementById(a).getBoundingClientRect(); return r.top>=-5 && r.top<innerHeight*.8; }, an); soll(oben, `Sprungleiste springt nicht zu ${an}`); await p.evaluate(() => scrollTo(0,0)); }
      if (JSON.parse(lies("/rueckschau.json")||"{}").sturz) { await p.waitForFunction(() => document.querySelector("#wagnis .r-card"), null, {timeout:6000}).catch(() => melde("Bedienung: Wagnis im Depot fehlt")); const w = await p.evaluate(() => document.querySelector("#wagnis")?.textContent || ""); soll(/von 6/.test(w) && !/NaN|undefined/.test(w), `Wagnis im Depot: ${w.slice(0,120)}`); }
      if (JSON.parse(lies("/rueckschau.json")||"{}").waehrung) { await p.waitForFunction(() => document.querySelector("#waehrung .r-card"), null, {timeout:6000}).catch(() => melde("Bedienung: Währungen fehlen")); const w = await p.evaluate(() => document.querySelector("#waehrung")?.textContent || ""); soll(/Aktiengelds notieren|notieren in Euro/.test(w) && !/NaN|undefined/.test(w), `Währungen: ${w.slice(0,120)}`); }
      if (lies("/kurse/00.json")) { await p.waitForFunction(() => document.querySelector("#haertetest .vkz"), null, {timeout:6000}).catch(() => melde("Bedienung: Härtetest fehlt")); const h = await p.innerText("#haertetest").catch(() => ""); soll(/Corona 2020/.test(h) && !/NaN|undefined|[+-]\d{4,} %/.test(h), "Härtetest falsch: "+h.slice(0,200)); } }
    if (lies("/megatrends.json")) { const M = JSON.parse(lies("/megatrends.json")).trends; await klick("gehe", "trends"); await p.waitForFunction(() => document.querySelector("#v-trends .mk"), null, {timeout:6000}).catch(() => melde("Bedienung: Megatrends bleiben leer")); soll(await p.locator("#v-trends .mk").count()===M.length && await p.locator("#trendverg tbody tr").count()===M.length+1 && await p.isVisible("#themenst"), "Megatrends unvollständig"); await pruefe("Megatrends");
      for (const t of M) { await klick("trend", t.id); const x = await p.innerText("#v-trends"); soll(x.includes(t.n) && t.fakten.concat(t.gegen).every(f => x.includes(f.t)) && await p.locator("#trendfirmen .vkz").count()>0 && !/NaN|undefined|null/.test(x), `Megatrend ${t.id} unvollständig`); await pruefe(`Megatrend ${t.id}`); } await p.click('#v-trends [data-trend=""]'); await p.waitForTimeout(80); soll(await p.locator("#v-trends .mk").count()===M.length, "Megatrends: Zurück geht nicht");
      const B = JSON.parse(lies("/megatrends.json")).branchen; if (B) { const RK = new Set(JSON.parse(lies("/ranking.json")).rows.map(r => r.m+":"+r.t)), auf = id => p.evaluate(id => { const b = document.createElement("button"); b.dataset.trend = id; b.dataset.art = "b"; document.body.appendChild(b); b.click(); b.remove(); }, id); await klick("gehe", "branchen"); await p.waitForTimeout(150); soll(await p.locator("#v-branchen .mk").count()===B.liste.length && await p.locator("#branchverg tbody tr").count()===B.liste.length+1 && !/NaN|undefined|null/.test(await p.innerText("#v-branchen")), "Branchen unvollständig"); await pruefe("Branchen");
        for (const t of B.liste) { await auf(t.id); await p.waitForTimeout(80); const x = await p.innerText("#v-branchen"), k = t.firmen.filter(f => f[1]==="fokus" && RK.has(f[0])), da = await p.locator("#fokus .bfo").count(); soll(x.includes(t.n) && t.fakten.concat(t.gegen).every(f => x.includes(f.t)) && da===k.length && !/NaN|undefined|null/.test(x), `Branche ${t.id} unvollständig`); await pruefe(`Branche ${t.id}`); } await p.click('#v-branchen [data-trend=""]'); await p.waitForTimeout(80); soll(await p.locator("#v-branchen .mk").count()===B.liste.length, "Branchen: Zurück geht nicht"); } }
    if (lies("/sonder.json")) { await klick("gehe", "sonder"); await p.waitForFunction(() => document.querySelector("#v-sonder #politik"), null, {timeout:6000}).catch(() => melde("Bedienung: Besondere Lagen bleiben leer")); await p.click('#v-sonder [data-so="f"]'); await p.waitForTimeout(120); const t = await p.innerText("#v-sonder"); await p.click('#v-sonder [data-so="p"]'); await p.waitForTimeout(120); const t2 = await p.innerText("#v-sonder"); await pruefe("Besondere Lagen, Politik"); if (JSON.parse(lies("/rueckschau.json")).rueckkauf?.depot) soll(await p.locator("#rkdepot tbody tr").count()===3, "Rückkauf-Depots fehlen"); soll(/Aus dem S&P 500 geflogen/.test(t) && /Abspaltungen/.test(t) && /Was US-Abgeordnete melden/.test(t2) && !/Abspaltungen/.test(t2), "Besondere Lagen unvollständig"); if (JSON.parse(lies("/sonder.json")).pr) soll(/Was Präsident Trump meldet/.test(t2) && await p.locator("#trump .heu li").count()>5, "Meldungen des Präsidenten fehlen"); await p.click('#v-sonder [data-so="f"]'); await p.waitForTimeout(120); await pruefe("Besondere Lagen"); await p.click("[data-fsuche]"); await p.waitForTimeout(250); soll(await p.getAttribute('.fertig [aria-pressed="true"]', "data-fertig")!=null && parseInt(await p.innerText("#anz"))>0, "Knopf zu den Rückkäufen öffnet die Suche nicht"); await klick("sfleer", ""); }
    // ETF-Kern: speichern, Prozent rechnen, die andere gespeicherte Summe behalten
    { await klick("gehe", "mein"); await p.waitForTimeout(400); await reiter("p"); await p.fill('.kern [name="etf"]', "abc"); await p.click('.kern [type="submit"]'); await p.waitForTimeout(80); soll(/Bitte eine Zahl/.test(await p.innerText(".kern")), "ETF-Kern nimmt Buchstaben an");
      await p.fill('.kern [name="etf"]', "1.234.567,50"); await p.click('.kern [type="submit"]'); await p.waitForTimeout(250); const d = await doc("_plan"); soll(d?.etf===1234567.5 && d?.summe===12345 && !("id" in d), "ETF-Kern falsch gespeichert: "+JSON.stringify(d)); await p.fill('.kern [name="etf"]', "1000"); await p.fill('.kern [name="etfziel"]', "50"); await p.click('.kern [type="submit"]'); await p.waitForTimeout(250); soll((await doc("_plan")).etfziel===50 && (await doc("_plan")).kbetrag===500, "Zielanteil falsch gespeichert"); if (new Date().getFullYear()===2026) soll(/höchstens rund 4 €/.test(await p.innerText("#vorab").catch(() => "")), "Vorabpauschale falsch: 1.000 € × 3,2 % × 0,7 × 0,7 × 26,375 % sind 4 €"); await p.fill("[data-neug]", "100"); soll(/100 € in ETFs|100 € in Einzelaktien|\d+ € in ETFs, \d+ € in Einzelaktien/.test(await p.innerText("#neugt")), "Neues Geld wird nicht verteilt"); await p.fill('.kern [name="etf"]', "1.234.567,50"); await p.fill('.kern [name="etfziel"]', ""); await p.click('.kern [type="submit"]'); await p.waitForTimeout(250); soll(!("etfziel" in await doc("_plan")), "leerer Zielanteil bleibt stehen"); soll(/ETFs\s*1\.234\.568 € · \d+ %/.test(await p.innerText(".kern")), "ETF-Kern zeigt keine Anteile: "+(await p.innerText(".kern")).slice(0,120)); await pruefe("ETF-Kern"); }
    if ((JSON.parse(lies("/rueckschau.json")||"{}").spalten||[]).includes("u1")) { await klick("gehe", "check"); await p.waitForFunction(() => document.querySelectorAll("#rkdep tbody tr").length===4, null, {timeout:8000}).catch(() => melde("Regel-Check: „Und wenn du laufen lässt?“ fehlt")); }
    if (JSON.parse(lies("/rueckschau.json")||"{}").warnung) { await klick("gehe", "lehren"); await p.waitForTimeout(400); soll(await p.locator("#v-lehren .lehr li").count()===(zehn.length?17:16), "„Was die Daten sagen“ zeigt nicht alle Sätze"); }
    if (JSON.parse(lies("/rueckschau.json")||"{}").note) { await klick("gehe", "note"); await p.waitForTimeout(400); soll(await p.locator("#v-note .r-card:not(#einmalst):not(#sturzst) tbody tr").count()===10 && await p.locator("#einmalst tbody tr").count()===4, "„Taugt die Note?“ zeigt nicht sechs Zeilen zur Note, vier zu Warnungen und vier zu Einmalgewinnen"); }
    { await klick("gehe", "top"); await p.waitForTimeout(250); const t = ((await p.innerText("#v-top")).match(/([\d.]+) von [\d.]+ erfüllen deine Pflicht/)||[])[1]; await klick("gehe", "start"); await p.waitForTimeout(500); const u = ((await p.innerText("#kritcard")).match(/([\d.]+) von [\d.]+ Aktien erfüllen alle/)||[])[1]; soll(t && t===u, `Trefferzahl widerspricht sich: Top 10 ${t}, Marktüberblick ${u}`); }
    // Fertige Suchen: jede liefert etwas, zweimal antippen nimmt sie zurück, eigene Änderung hebt sie auf
    if (JSON.parse(lies("/rueckschau.json")||"{}").sturz) { const e = rows.find(r => r.kz && !r.kz.fin && !r.kz.am && !r.lk && r.kz.ev && r.kz.mg<0 && r.kz.ccs===0 && r.ak!=null && r.kz.mc!=null && r.l1!=null); if (e) { await klick("aktie", `${e.m}:${e.t}`); await p.waitForFunction(() => /von 6 Risikomerkmalen/.test(document.querySelector("#aksturz")?.innerText||""), null, {timeout:4000}).catch(() => melde("Bedienung: Absturz-Check fehlt")); const x = await p.innerText("#aksturz").catch(() => ""); soll(+x.match(/(\d) von 6/)?.[1]>=3 && !/NaN|undefined/.test(x), `Absturz-Check zählt falsch: ${x.slice(0,120)}`); } }
    { const e = rows.find(r => r.kz?.eg && r.b>=70); if (e) { await klick("aktie", `${e.m}:${e.t}`); await p.waitForTimeout(250); const x = await p.evaluate(() => [...document.querySelectorAll("#v-aktie .r-card")].map(c => c.innerText).filter(c => /^Spricht/.test(c)).join(" ")); soll(/Wirkt nur günstig/.test(x) && !/Günstiger als/.test(x), "Einmalgewinn gilt als günstig"); } }
    { await klick("gehe", "treffer"); await p.waitForTimeout(250); soll(!(await p.isVisible("#fm")), "Filter der Suche sind am Handy nicht zugeklappt"); await p.click(".fauf summary"); const mk = await p.evaluate(() => document.querySelector("#liste [data-aktie]")?.dataset.aktie.split(":")[0]);
      if (mk) { const vor = await p.innerText("#anz"); await p.selectOption("#fm", mk); await p.waitForTimeout(150); const nach = await p.innerText("#anz"), nur = await p.evaluate(m => [...document.querySelectorAll("#liste [data-aktie]")].every(b => b.dataset.aktie.startsWith(m+":")), mk); soll(nur && parseInt(nach)>0 && !/Alle Märkte/.test(await p.innerText(".fauf summary")), `Marktfilter der Suche wirkt nicht (${vor} → ${nach})`); await p.selectOption("#fm", ""); } await p.click(".fauf summary"); await p.waitForTimeout(100); }
    { await klick("gehe", "treffer"); await p.waitForTimeout(250); const zahl = async () => parseInt((await p.innerText("#anz")).replace(/\./g, "")), n = await p.locator("[data-fertig]").count(); soll(n>=5, `nur ${n} fertige Suchen`);
      for (let i = 0; i<n; i++) { await p.click(`[data-fertig="${i}"]`); await p.waitForTimeout(150); const z = await zahl(); soll(z>0 && z<rows.length/2, `Fertige Suche ${i+1}: ${z} Aktien`); soll(await p.getAttribute(`[data-fertig="${i}"]`, "aria-pressed")==="true", `Fertige Suche ${i+1} ist nicht markiert`); }
      await p.click(".sfd summary"); await p.fill('.sfd [data-sf="v"]', "1"); soll(await p.locator('[data-fertig][aria-pressed="true"]').count()===0, "Fertige Suche bleibt nach eigener Änderung markiert"); await klick("sfleer", ""); await p.click('[data-fertig="0"]'); await p.waitForTimeout(100); await p.click('[data-fertig="0"]'); await p.waitForTimeout(150); soll(await p.locator('.sfd [data-sf="v"]').count()===0, "Fertige Suche lässt Filter zurück"); }
    // Kauf-Check: Jeder verfehlte Punkt zählt einzeln, und die Überschrift passt zur Liste
    for (const r of [A, B, S, ...mitKurs.filter((_, i) => i%200===7)]) { await klick("aktie", key(r)); await p.waitForTimeout(120); const e = await p.$("#kcheck"); if (!e) { melde(`Kauf-Check fehlt bei ${key(r)}`); continue; }
      const t = await e.innerText(), kopf = +(t.match(/(\d+) (?:Einwand|Einwände) nach/)||[0,0])[1], k = t.match(/Erfüllt (\d+) von (\d+)/), h = +(t.match(/(\d+) Hinweise?:/)||[0,0])[1], sonst = (await e.$$('[aria-label="Achtung"]')).length-(k?1:0)-(h?1:0);
      soll(kopf===(k ? k[2]-k[1] : 0)+h+sonst, `Kauf-Check zählt falsch bei ${key(r)}: ${kopf}`); soll(!k || k[1]!==k[2], `Kauf-Check: ${key(r)} widerspricht sich`); }
    await klick("gehe", "rechner"); await p.waitForTimeout(150); if (JSON.parse(lies("/rueckschau.json")||"{}").zeit) { await p.waitForFunction(() => document.querySelectorAll("#rkzeit tbody tr").length===6, null, {timeout:4000}).catch(() => melde("Bedienung: Karte zur Anlagedauer fehlt")); soll(!/NaN|undefined/.test(await p.innerText("#rkzeit")), "Karte zur Anlagedauer unvollständig"); } for (const [k,v] of [["s",1000],["m",100],["j",10],["r",0],["i",0]]) await p.fill("#rk"+k, String(v)); soll(/13\.000 €/.test(await p.innerText("#rkerg")), "Rechner: 1.000 € und 100 € im Monat ergeben ohne Rendite nach 10 Jahren nicht 13.000 €"); await p.fill("#rkm", "0"); await p.fill("#rkr", "10"); soll(/2\.594 €/.test(await p.innerText("#rkerg")), "Rechner: Zinseszins falsch"); for (const [k,v] of [["g",50],["r",7],["j",5],["k",0.5]]) await p.fill("#we"+k, String(v)); soll(/7,7 %/.test(await p.innerText("#weerg")) && /908 €/.test(await p.innerText("#weerg")), "Rechner: Wechsel nach Steuer falsch: "+(await p.innerText("#weerg")).slice(0,120)); await p.fill("#weg", "-30"); await pruefe("Rechner Wechsel mit Verlust"); await p.fill("#rks", "10000000"); await p.fill("#rkj", "60"); await pruefe("Rechner mit großen Zahlen"); await p.fill("#rkj", ""); await pruefe("Rechner");
    await klick("fav", key(B)); await p.waitForTimeout(200);  soll((await doc("_favoriten"))?.f?.[key(B)], "Favorit nicht gespeichert"); soll((await doc("_favoriten"))?.f?.[key(C)]?.z, "Kaufzone beim Merken verloren");
  } catch (e) { melde(`${name}, Bedienung: Abbruch: ${e.message.split("\n")[0]}`); }
  await c.close();
}

// Jede Aktie in jedem Bereich auf dem schmalsten Handy, ohne Pausen: findet, was Stichproben übersehen
async function jedeAktie(browser, nr, teile, schluessel){
  const {p, c, name} = await fenster(browser, 320, "light", SPEICHER); let n = 0;
  try {
    const meine = schluessel.filter((_, i) => i%teile===nr);
    for (let i = 0; i<meine.length; i += 25) {
      const [gesehen, funde] = await p.evaluate(async liste => {
        const klick = (n, v) => { const b = document.createElement("button"); b.dataset[n] = v; document.body.appendChild(b); b.click(); b.remove(); }, out = []; let n = 0;
        for (const k of liste) { klick("aktie", k); for (const t of [...document.querySelectorAll("#v-aktie [data-at]")].map(b => b.dataset.at)) { klick("at", t); await new Promise(r => setTimeout(r, 8)); n++;
          const v = document.getElementById("v-aktie"), quer = document.documentElement.scrollWidth-innerWidth, w = v.innerText.match(/.{0,30}(\bundefined\b|\bNaN\b|\bInfinity\b|∞|\[object |(^|[^a-zäöü] ?)\bnull\b(?! ))[^\n]{0,20}/);
          if (quer>0) out.push([quer, `${k} ${t}: Seite ist ${quer} Pixel zu breit`]); if (w) out.push([1e4, `${k} ${t}: Text „${w[0].trim()}“`]); if (v.innerText.trim().length<40) out.push([1e4, `${k} ${t}: fast leer`]); } }
        return [n, out]; }, meine.slice(i, i+25));
      n += gesehen; funde.forEach(([q, t]) => (q>ZU_BREIT ? fehler : hinweise).add(t));
    }
    if (n<meine.length*3) melde(`${name}: nur ${n} Ansichten für ${meine.length} Aktien`);
  } catch (e) { melde(`Jede Aktie: Abbruch: ${e.message.split("\n")[0]}`); }
  await c.close(); return n;
}

server.listen(0, async () => {
  let browser; try { browser = await chromium.launch(); } catch (e) { try { browser = await chromium.launch({executablePath:"/opt/pw-browsers/chromium"}); } catch (e2) { console.log("Nicht geprüft: Browser startet nicht."); process.exit(2); } }
  const start = Date.now(), jede = (l, n, ab=0) => l.filter((_, i) => i%Math.max(1, Math.floor(l.length/n))===ab);
  const luecke = rows.filter(r => r.lk!=null || r.k==null || r.kzv).slice(0, 4).map(key), alle = rows.map(key), firmen = zehn.map(z => z.k);
  const [n1, n2] = await Promise.all([kurz ? 0 : jedeAktie(browser, 0, 2, alle), kurz ? 0 : jedeAktie(browser, 1, 2, alle), bedienung(browser), seltsameDepots(browser), alteDaten(browser), ohneNetz(browser), mittenImTippen(browser), rundgang(browser, 390, "light", SPEICHER, [key(A), key(B), key(C), ...luecke, ...jede(alle, 6)], jede(firmen, 30)),
    rundgang(browser, 320, "dark", SPEICHER, [key(A), ...jede(alle, 12, 5)], jede(firmen, 10)),
    rundgang(browser, 1280, "light", SPEICHER, [key(B), ...jede(alle, 8, 9)], jede(firmen, 6)),
    rundgang(browser, 390, "dark", {}, jede(alle, 5, 3), jede(firmen, 3))]);  // ganz ohne private Daten
  await browser.close();
  if (hinweise.size) { console.log(`${hinweise.size} Hinweise (nur Aussehen):`); [...hinweise].slice(0, 12).forEach(h => console.log("- "+h)); }
  if (fehler.size) { console.log(`${fehler.size} Fehler:`); [...fehler].slice(0, 40).forEach(f => console.log("- "+f)); process.exit(1); }
  console.log(`In Ordnung: ${rows.length} Aktien, ${firmen.length} Tenbagger-Firmen, vier Fenstergrößen, ${n1+n2} Aktienansichten, ${Math.round((Date.now()-start)/1000)} s.`); process.exit(0);
});
