// Die Top 10 so, wie die Seite sie zeigt: öffnet web/index.html ohne Fenster und liest die Auswahl dort aus.
// Früher rechnete das Montagsbriefing mit einer eigenen, veralteten Formel und nannte deshalb andere Aktien als die Seite.
// Aufruf aus dem Repo-Ordner: node scripts/top10.js <regeln.json> [ranking.json, sonst data/web/ranking.json] [vorherige ranking.json]
//   regeln.json: {"_kriterien": {…}, "_regeln": {…}, "_dossiers": {…}} aus dem privaten Speicher der Seite („_dossiers“, die Fakten, darf fehlen). Privat halten: nie ins Repo, nie nach data/.
// Ausgabe nur auf der Konsole. Rückgabe: 0 = fertig, 1 = Fehler, 2 = kein Browser.
const http = require("http"), fs = require("fs"), path = require("path"), REPO = path.resolve(__dirname, "..");
const [regeln, jetzt = path.join(REPO, "data/web/ranking.json"), vorher] = process.argv.slice(2);
if (!regeln) { console.log("Aufruf: node scripts/top10.js <regeln.json> [ranking.json] [vorherige ranking.json]"); process.exit(1); }
let chromium; try { ({chromium} = require("playwright")); } catch (e) { console.log("Nicht berechnet: Playwright fehlt."); process.exit(2); }

async function lesen(browser, ranking, privat){
  const daten = path.join(REPO, "data/web"), server = http.createServer((q, r) => { const u = decodeURIComponent(q.url.split("?")[0]);
    const f = u==="/" ? path.join(REPO, "web/index.html") : u==="/ranking.json" ? ranking : [path.join(daten, u), path.join(REPO, "src/aktien_radar", u)].find(x => x.startsWith(REPO) && fs.existsSync(x));
    if (!f) { r.writeHead(404); return r.end(); } const b = fs.readFileSync(f); r.writeHead(200, {"content-type": u==="/" ? "text/html; charset=utf-8" : "application/json"}); r.end(u==="/" ? "<!doctype html>"+b : b); });
  await new Promise(s => server.listen(0, "127.0.0.1", s));
  const p = await browser.newPage(), fehler = []; p.on("pageerror", e => fehler.push(e.message));
  try {
    await p.route(u => u.hostname!=="127.0.0.1", r => r.fulfill({body:""}));
    await p.addInitScript(st => { window.__radar = {};
      const docs = () => Object.entries(st).map(([id, d]) => ({id, data:() => JSON.parse(JSON.stringify(d))})), col = {onSnapshot:f => { setTimeout(() => f({docs:docs()}), 10); return () => {}; }, doc:() => ({set:async () => {}, delete:async () => {}}), add:async () => {}};
      window.claude = {use:async n => n==="db" ? {collection:() => col} : n==="user" ? {id:async () => "briefing"} : null}; }, privat);
    await p.goto(`http://127.0.0.1:${server.address().port}/`);
    await p.waitForFunction(() => window.__radar?.privat?.() && window.__radar.rows().length && window.__radar.auswahl().an, null, {timeout:30000});
    const a = await p.evaluate(() => { const R = window.__radar, a = R.auswahl(), id = r => `${r.m}:${r.t}`;
      return {stand:R.stand(), n:R.rows().length, treffer:a.treffer.map(id), rein:a.rein.length, namen:Object.fromEntries(R.rows().map(r => [id(r), r.n])),
        grund:Object.fromEntries(R.rows().map(r => { const x = R.krit(r); return [id(r), !x ? "nicht prüfbar" : !x.alle ? `verfehlt ${[...x.fehlt, ...x.offen].map(y => y.n).join(", ")}` : x.hin.length ? `Hinweis: ${x.hin.map(y => `${y.n} ${y.t}`).join(", ")}` : "andere liegen jetzt davor"]; })),
        top:a.top.map(r => { const g = R.gruende(r), [s, z] = R.rangTeile(r); return {k:id(r), n:r.n, note:Math.round(R.note(r)), perlen:R.perle(r)?.n ?? null, q:Math.round(r.q), s:Math.round(s), z:Math.round(z), preis:r.b==null ? null : Math.round(r.b), kurs:r.k, dafuer:g.f.slice(0,3), dagegen:g.w.slice(0,3), ga:R.gegenArg(r), probe:(R.krit(r)?.zeilen||[]).map(y => [y.n, R.kProbe(y.k, r)]).filter(x => x[1]?.a==="warn").map(([n,x]) => `${n}: ${x.t}`), isin:r.isin}; })}; });
    if (fehler.length) throw new Error(`Skriptfehler auf der Seite: ${fehler[0]}`);
    return a;
  } finally { await p.close(); server.close(); }
}

(async () => {
  let privat; try { const x = JSON.parse(fs.readFileSync(regeln, "utf8")); privat = {_kriterien:x._kriterien, _regeln:x._regeln||{}, ...(x._dossiers ? {_dossiers:x._dossiers} : {})}; if (!privat._kriterien) throw new Error("_kriterien fehlt"); } catch (e) { console.log(`ABBRUCH: ${regeln}: ${e.message}`); process.exit(1); }
  let browser; try { browser = await chromium.launch(); } catch (e) { console.log("Nicht berechnet: kein Browser."); process.exit(2); }
  try {
    const a = await lesen(browser, path.resolve(jetzt), privat), alt = vorher ? await lesen(browser, path.resolve(vorher), privat) : null;
    console.log(`Stand ${a.stand}: ${a.n} geprüft, ${a.treffer.length} erfüllen die Pflicht, ${a.rein} ohne Hinweis`);
    a.top.forEach((r, i) => console.log(`${i+1}. ${r.n} (${r.k}): ${r.perlen ?? "–"} von 8 Perlen-Zeichen, Note ${r.note} (Qualität ${r.q}, Sicherheit ${r.s}, Aktienzahl ${r.z}), günstiger als ${r.preis ?? "–"} % der Branche\n   Dafür: ${r.dafuer.join("; ") || "nichts Besonderes"}\n   Dagegen: ${r.dagegen.join("; ") || "nichts Auffälliges in den Daten"}${r.ga ? `\n   Was die Zahlen nicht zeigen: ${r.ga.t} (${r.ga.q}, ${r.ga.d}, ${r.ga.url})` : ""}${r.probe.length ? `\n   Zweite Quelle weicht ab: ${r.probe.join("; ")}` : ""}`));
    console.log(`Kürzel für die Nachrichtensuche: ${a.top.map(r => r.k).join(" ")}`);
    if (alt) { const jetztK = a.top.map(r => r.k), altK = alt.top.map(r => r.k), neu = jetztK.filter(k => !altK.includes(k)), weg = altK.filter(k => !jetztK.includes(k));
      console.log(!alt.top.length ? `Vergleich mit ${alt.stand}: Der alte Stand hat keine Treffer, kein Vergleich möglich` : `Seit ${alt.stand} neu: ${neu.map(k => a.namen[k]).join(", ") || "keine"}\nSeit ${alt.stand} nicht mehr dabei: ${weg.map(k => `${a.namen[k] || alt.namen[k]} (${a.grund[k] || "nicht mehr im Radar"})`).join("; ") || "keine"}`); }
  } catch (e) { console.log(`ABBRUCH: ${e.message.split("\n")[0]}`); process.exitCode = 1; } finally { await browser.close(); }
})();
