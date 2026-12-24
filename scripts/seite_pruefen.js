// Klickt die ganze Seite mit den aktuellen Daten durch und meldet Fehler, bevor sie aktualisiert wird.
// Aufruf aus dem Repo-Ordner: node scripts/seite_pruefen.js [Ordner mit den Datendateien, sonst data/web]
// Ergebnis: 0 = in Ordnung, 1 = Fehler gefunden (Seite nicht aktualisieren), 2 = Prüfung nicht möglich (kein Browser oder keine Daten).
// Alle privaten Angaben hier sind erfunden; der echte Speicher wird nie gelesen.
const http = require("http"), fs = require("fs"), path = require("path");
const REPO = path.resolve(__dirname, ".."), DATEN = path.resolve(process.argv[2] || path.join(REPO, "data/web"));
let chromium; try { ({chromium} = require("playwright")); } catch (e) { console.log("Nicht geprüft: Playwright fehlt."); process.exit(2); }
const lies = f => { const p = f==="/" ? path.join(REPO, "web/index.html") : path.join(DATEN, f);
  if (fs.existsSync(p)) return fs.readFileSync(p); if (f==="/rueckschau.json") return fs.readFileSync(path.join(REPO, "src/aktien_radar/rueckschau.json")); return null; };
let rows; try { rows = JSON.parse(lies("/ranking.json")).rows; } catch (e) { console.log("Nicht geprüft: ranking.json fehlt oder ist kaputt."); process.exit(2); }

const key = r => `${r.m}:${r.t}`, mitKurs = rows.filter(r => r.k>0 && r.lk==null), tag = n => new Date(Date.now()-n*864e5).toISOString().slice(0,10);
const zehn = (() => { try { return JSON.parse(lies("/tenbagger.json")).rows; } catch (e) { return []; } })();
const [A, B, C] = [mitKurs[3], mitKurs[Math.floor(mitKurs.length/2)], mitKurs[mitKurs.length-5]];
const fakt = t => [{t, q:"Beispielquelle", url:"https://example.com/", d:tag(30), ok:1}];
const SPEICHER = {  // erfunden
  _kriterien: {ug:4, ni3:1, mg:2, nd:4, kgv:45, mk:["DE","EU","NEB","US","INT"], hinweis:["tr"]}, _regeln: {verlust:33, sektor:4, ziel_von:7, max:15},
  _favoriten: {f:{[key(C)]:{n:C.n, d:tag(40), k:C.k*.95, z:{u:C.k*.5, o:C.k*1.2, d:tag(3)}}, ...(zehn[0] ? {[zehn[0].k]:{n:zehn[0].n, d:tag(5), k:10}} : {})}},
  _tag: {d:tag(0), k:{[key(A)]:{p:A.k*1.01, t:tag(0), v:A.k}}, ohne:[B.n], m:[{k:key(A), n:A.n, t:"Erfundene Meldung für den Test.", q:"Beispiel", url:"https://example.com/", d:tag(1)}]},
  _plan: {summe:12345}, _dossiers: {f:{[key(A)]:{k:key(A), stand:tag(10), wachstum:fakt("Erfundener Satz."), ausblick:[], abhaengigkeit:[], konkurrenz:[], risiken:fakt("Noch ein Satz.")}}},
  k1: {k:key(A), name:A.n, stk:7, kurs:A.k*.9, datum:tag(200), rang:50, verlust:25, pruefen:tag(-30), these:"Erfundener Grund."},
  k2: {k:key(B), name:B.n, stk:3, kurs:B.k*1.6, datum:tag(90), rang:20, verlust:15, pruefen:tag(3), these:"Zweiter Grund."}};

const fehler = new Set(), melde = t => fehler.add(t);
const server = http.createServer((q, r) => { const x = lies(decodeURIComponent(q.url.split("?")[0])); if (!x) { r.writeHead(404); return r.end(); }
  const html = q.url==="/"; r.writeHead(200, {"content-type": html ? "text/html; charset=utf-8" : "application/json"}); r.end(html ? "<!doctype html>"+x : x); });

async function fenster(browser, breite, farbe, speicher){
  const c = await browser.newContext({viewport:{width:breite, height:844}, colorScheme:farbe}), p = await c.newPage(), name = `${breite} ${farbe}`;
  p.setDefaultTimeout(9000);
  p.on("pageerror", e => melde(`${name}: Skriptfehler: ${e.message}`));
  p.on("console", m => { if (m.type()==="error" && !/Failed to load resource/.test(m.text())) melde(`${name}: Konsole: ${m.text().slice(0,160)}`); });
  await p.route(u => !u.href.startsWith(`http://localhost:${server.address().port}/`), r => r.fulfill({body:""}));
  await p.addInitScript(st => { let cb; window.__schreibt = []; const snap = () => cb && cb({docs:Object.entries(st).map(([id,d]) => ({id, data:() => JSON.parse(JSON.stringify(d))}))});
    const col = {onSnapshot:f => { cb = f; setTimeout(snap, 40); return () => {}; }, doc:id => ({set:async v => { window.__schreibt.push(id); st[id] = v; setTimeout(snap, 20); }, delete:async () => { window.__schreibt.push("-"+id); delete st[id]; setTimeout(snap, 20); }}), add:async v => { window.__schreibt.push("+"); st["n"+Date.now()] = v; setTimeout(snap, 20); }};
    window.claude = {use:async n => n==="db" ? {collection:() => col} : {id:async () => "test"}}; }, speicher);
  await p.goto(`http://localhost:${server.address().port}/`);
  await p.waitForFunction(() => document.getElementById("v-heute")?.innerText.length > 120, null, {timeout:20000}).catch(() => melde(`${name}: Startseite bleibt leer`));
  await p.waitForTimeout(400);
  const pruefe = async wo => { const [quer, wort] = await p.evaluate(() => [document.documentElement.scrollWidth-innerWidth,
    (document.querySelector("main,body").innerText.match(/.{0,40}(\bundefined\b|\bNaN\b|\[object |\bInfinity\b|(^|[^a-zäöü] ?)\bnull\b(?! ))[^\n]{0,30}/) || [])[0]]);
    if (quer>0) melde(`${name}, ${wo}: Seite ist ${quer} Pixel zu breit`); if (wort) melde(`${name}, ${wo}: Text „${wort.trim()}“`); };
  const klick = async (n, v) => p.evaluate(([n,v]) => { const b = document.createElement("button"); b.dataset[n] = v; document.body.appendChild(b); b.click(); b.remove(); }, [n,v]);
  return {p, c, name, pruefe, klick};
}

async function rundgang(browser, breite, farbe, speicher, aktien, firmen){
  const {p, c, pruefe, klick, name} = await fenster(browser, breite, farbe, speicher);
  try {
    await pruefe("Heute");
    for (const v of await p.$$eval("#views [data-v]", l => l.map(b => b.dataset.v))) { await p.click(`#views [data-v="${v}"]`); await p.waitForTimeout(250); await pruefe(v); }
    const mehr = await p.$$eval("#mehrnav [data-v]", l => l.map(b => b.dataset.v));
    for (const v of mehr) { await p.click('#views [data-v="mehr"]'); await klick("gehe", v); await p.waitForTimeout(v==="check" ? 1300 : 250); await p.evaluate(() => document.querySelectorAll("details").forEach(d => { if (d.offsetParent) d.open = true; })); await pruefe(v); }
    for (const t of ["top","sek"]) { await klick("tm", t); await p.waitForTimeout(200); await pruefe("Top "+t); }
    await klick("zehn", ""); await p.waitForTimeout(250); await p.evaluate(() => document.querySelectorAll("#v-zehn details").forEach(d => d.open = true)); await pruefe("Tenbagger");
    for (const k of firmen) { await klick("zehn", k); await p.waitForTimeout(40); await pruefe("Tenbagger "+k); }
    const tabs = await (async () => { await klick("aktie", aktien[0]); await p.waitForTimeout(300); return p.$$eval("#v-aktie [data-at]", l => [...new Set(l.map(b => b.dataset.at))]); })();
    for (const k of aktien) { await klick("aktie", k); await p.waitForTimeout(110); await pruefe(k); for (const t of tabs.slice(1)) { await klick("at", t); await p.waitForTimeout(t==="zahlen" ? 90 : 25); await pruefe(`${k} ${t}`); } }
    const schreibt = (await p.evaluate(() => window.__schreibt)).filter(x => !x.startsWith("_verlauf-")); if (schreibt.length) melde(`${name}: Die Seite hat beim Ansehen gespeichert: ${schreibt.join(", ")}`);
  } catch (e) { melde(`${name}: Abbruch: ${e.message.split("\n")[0]}`); }
  await c.close();
}

server.listen(0, async () => {
  let browser; try { browser = await chromium.launch(); } catch (e) { try { browser = await chromium.launch({executablePath:"/opt/pw-browsers/chromium"}); } catch (e2) { console.log("Nicht geprüft: Browser startet nicht."); process.exit(2); } }
  const start = Date.now(), jede = (l, n, ab=0) => l.filter((_, i) => i%Math.max(1, Math.floor(l.length/n))===ab);
  const luecke = rows.filter(r => r.lk!=null || r.k==null || r.kzv).slice(0, 4).map(key), alle = rows.map(key), firmen = zehn.map(z => z.k);
  await Promise.all([rundgang(browser, 390, "light", SPEICHER, [key(A), key(B), key(C), ...luecke, ...jede(alle, 30)], jede(firmen, 30)),
    rundgang(browser, 320, "dark", SPEICHER, [key(A), ...jede(alle, 12, 5)], jede(firmen, 10)),
    rundgang(browser, 1280, "light", SPEICHER, [key(B), ...jede(alle, 8, 9)], jede(firmen, 6)),
    rundgang(browser, 390, "dark", {}, jede(alle, 5, 3), jede(firmen, 3))]);  // ganz ohne private Daten
  await browser.close();
  if (fehler.size) { console.log(`${fehler.size} Fehler:`); [...fehler].slice(0, 40).forEach(f => console.log("- "+f)); process.exit(1); }
  console.log(`In Ordnung: ${rows.length} Aktien, ${firmen.length} Tenbagger-Firmen, vier Fenstergrößen, ${Math.round((Date.now()-start)/1000)} s.`); process.exit(0);
});
