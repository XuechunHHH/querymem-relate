// Browser view for QueryMem (LLD-07). Loads Relate WebAssembly, rebuilds the exported graph in an
// in-memory database, and answers every panel with Cypher run in the page.
import init, { RelateDb } from "https://cdn.jsdelivr.net/npm/@relate/relate-wasm@1.5.0/relate.js";

const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const chip = (text, cls = "") => `<span class="chip ${esc(cls)}">${esc(text)}</span>`;

const NOTES = {
  committed: "The graph as committed: seed knowledge verified on real engines, plus one conversion per Chinook report for both pairs.",
  after_audit: "A counterexample, SELECT 'É' LIKE 'é', was added to R-LIKE-ILIKE and audited. The rule is quarantined, and every report that used it was re-checked without it.",
  after_replacement: "R-LIKE-ASCII-FOLD, a SQL template, passed every test of the rule it replaces. R-LIKE-ILIKE is deprecated, and the affected reports were re-checked again.",
};

const Q = {
  knowledge: `MATCH (k) WHERE k:Rule OR k:Trap OR k:Gate
RETURN labels(k)[0] AS kind, k.id AS id, k.status AS status, k.source AS source, k.summary AS summary
ORDER BY source DESC, kind DESC, id`,
  item: `MATCH (k {id: $id}) WHERE k:Rule OR k:Trap OR k:Gate
OPTIONAL MATCH (k)-[:WARNS]->(w:Trap)
OPTIONAL MATCH (k)-[:DEPRECATED_BY]->(n:Rule)
OPTIONAL MATCH (o:Rule)-[:DEPRECATED_BY]->(k)
RETURN labels(k)[0] AS kind, k.id AS id, k.status AS status, k.summary AS summary, k.source AS source, k.target AS target,
       k.match_template AS match_template, k.rewrite_template AS rewrite_template, k.suggestion AS suggestion,
       collect(DISTINCT w.id) AS warns, collect(DISTINCT n.id) AS replaced_by, collect(DISTINCT o.id) AS replaces`,
  tests: `MATCH (t:Test)-[:CHECKS]->({id: $id})
OPTIONAL MATCH (r:Run)-[:OF]->(t)
RETURN t.id AS test, t.sql AS sql, t.origin AS origin, collect({kind: r.kind, verdict: r.verdict}) AS runs
ORDER BY test`,
  impact: `MATCH (:Rule {id: $rule})<-[:USED]-(u:Conversion)
MATCH (u)-[:REVISES*0..]->(c:Conversion) WHERE NOT (c)-[:REVISES]->()
WITH DISTINCT c
MATCH (c)-[:CONVERTS]->(q:Query)<-[:HAS]-(w:Workload)
OPTIONAL MATCH p = (latest:Conversion {status: 'current'})-[:REVISES*1..]->(c)
RETURN w.id AS workload, q.name AS query, q.pair AS pair,
       CASE WHEN p IS NULL THEN [c.verdict] ELSE reverse([n IN nodes(p) | n.verdict]) END AS history
ORDER BY workload, query`,
  hits: `MATCH (k {id: $id})<-[:HIT]-(c:Conversion {status: 'current'})-[:CONVERTS]->(q:Query)
RETURN q.name AS query, q.pair AS pair, c.verdict AS verdict ORDER BY query`,
};

let data, db, snap = "committed", selected = "R-LIKE-ILIKE";

function run(query, params = null) {
  const env = JSON.parse(db.execute(query, params ? JSON.stringify(params) : null));
  if (env.error) throw new Error(env.error);
  return env;
}

function load(name) {
  db = new RelateDb();
  const s = data.snapshots[name];
  for (const [label, rows] of Object.entries(s.nodes)) {
    run(`UNWIND $rows AS r CREATE (n:${label}) SET n += r`, { rows });
  }
  for (const [key, pairs] of Object.entries(s.rels)) {
    const [type, from, to] = key.split("|");
    run(`UNWIND $rows AS r MATCH (a:${from} {_k: r[0]}), (b:${to} {_k: r[1]}) CREATE (a)-[:${type}]->(b)`, { rows: pairs });
  }
  const n = run("MATCH (n) RETURN count(n) AS n").rows[0].n, r = run("MATCH ()-[r]->() RETURN count(r) AS n").rows[0].n;
  $("#loadinfo").textContent = `${n} nodes, ${r} relationships in the in-browser Relate graph`;
  $("#snapnote").textContent = NOTES[name];
}

function renderResults() {
  $("#results").innerHTML = Object.entries(data.results).map(([pair, r]) => {
    const t = r.totals, sum = (p) => Object.entries(t).filter(([k]) => k.startsWith(p)).reduce((a, [, v]) => a + v, 0);
    const fixed = t.silent_drift_fixed_by_rule + t.silent_drift_fixed_by_types + t.loud_failure_fixed_by_rule + t.loud_failure_fixed_by_types;
    const explained = t.silent_drift_explained + t.loud_failure_explained;
    return `<div class="card"><div class="pair">${esc(pair)} · 30 Chinook reports</div><div class="nums">
      <span><span class="big" style="color:var(--bad)">${sum("silent_drift")}</span>wrong rows, plain transpile</span>
      <span><span class="big" style="color:var(--warn)">${sum("loud_failure")}</span>fail, plain transpile</span>
      <span><span class="big" style="color:var(--pass)">${fixed}</span>fixed by QueryMem</span>
      <span><span class="big">${explained}</span>explained</span>
      <span><span class="big">${t.broken_by_querymem}</span>broken</span></div></div>`;
  }).join("");
}

function renderKnowledge() {
  const rows = run(Q.knowledge).rows;
  let html = "", group = "";
  for (const r of rows) {
    const g = `${r.source} → duckdb · ${r.kind}s`;
    if (g !== group) { html += `<h4>${esc(g)}</h4>`; group = g; }
    html += `<button data-id="${esc(r.id)}" class="${r.id === selected ? "active" : ""}" title="${esc(r.summary)}">${esc(r.id)} ${chip(r.status, "s-" + r.status)}</button>`;
  }
  $("#knowledge").innerHTML = html;
  $("#knowledge").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => { selected = b.dataset.id; renderKnowledge(); renderDetail(); }));
}

const history = (h) => `<span class="history">${h.map((v) => chip(v, "v-" + v)).join('<span class="arrow">→</span>')}</span>`;

function diagram(tests, impact) {
  // Columns: tests → item ← conversions → queries. Nodes are colored by their last verdict.
  const W = 900, rowH = 26, left = tests.slice(0, 8), right = impact.slice(0, 8);
  const H = Math.max(left.length, right.length, 1) * rowH + 40, cy = H / 2;
  const box = (x, y, w, label, color) =>
    `<rect x="${x}" y="${y - 10}" width="${w}" height="20" rx="5" fill="#161b22" stroke="${color}"/><text x="${x + 7}" y="${y + 4}" fill="#e6edf3" font-family="ui-monospace, Menlo, monospace" font-size="11">${esc(label)}</text>`;
  const col = { test: 20, item: 320, conv: 530, query: 700 };
  let s = `<svg class="diagram" viewBox="0 0 ${W} ${H}" role="img" aria-label="tests, the selected item, and the conversions that used it">`;
  s += `<text x="${col.test}" y="16" fill="#8b949e" font-size="11">Test -[:CHECKS]-></text><text x="${col.conv}" y="16" fill="#8b949e" font-size="11">&lt;-[:USED]- Conversion -[:CONVERTS]-> Query</text>`;
  left.forEach((t, i) => {
    const y = 36 + i * rowH, last = t.runs.filter((r) => r.kind).map((r) => r.verdict);
    const ok = last.length && !t.runs.some((r) => (r.kind === "rewrite" || r.kind === "converted" || r.kind === "audit") && r.verdict !== "PASS" && r.verdict !== "MISMATCH" && r.verdict !== "TARGET_ERROR");
    s += `<line x1="${col.test + 250}" y1="${y}" x2="${col.item}" y2="${cy}" stroke="#30363d"/>` + box(col.test, y, 250, t.test, ok ? "#30363d" : "#f85149");
  });
  right.forEach((c, i) => {
    const y = 36 + i * rowH, v = c.history[c.history.length - 1], color = v === "PASS" ? "#3fb950" : "#f85149";
    s += `<line x1="${col.item + 170}" y1="${cy}" x2="${col.conv}" y2="${y}" stroke="${color}" stroke-opacity=".6"/>` + box(col.conv, y, 160, c.history.join("→"), color);
    s += `<line x1="${col.conv + 160}" y1="${y}" x2="${col.query}" y2="${y}" stroke="#30363d"/>` + box(col.query, y, 190, c.query, "#30363d");
  });
  s += box(col.item, cy, 170, selected, "#58a6ff") + "</svg>";
  return s;
}

function renderDetail() {
  const item = run(Q.item, { id: selected }).rows[0];
  if (!item) { $("#detail").innerHTML = `<p class="muted">${esc(selected)} does not exist in this state.</p>`; return; }
  const tests = run(Q.tests, { id: selected }).rows;
  const impact = item.kind === "Rule" ? run(Q.impact, { rule: selected }).rows : [];
  const hits = item.kind !== "Rule" ? run(Q.hits, { id: selected }).rows : [];
  let h = `<h2>${esc(item.id)} ${chip(item.status, "s-" + item.status)} <span class="muted">${esc(item.kind)} · ${esc(item.source)} → ${esc(item.target)}</span></h2><p>${esc(item.summary)}</p>`;
  if (item.match_template) h += `<p class="mono">match: <code>${esc(item.match_template)}</code><br>rewrite: <code>${esc(item.rewrite_template)}</code></p>`;
  if (item.suggestion) h += `<p>Suggestion: ${esc(item.suggestion)}</p>`;
  const links = [["warns about", item.warns], ["replaced by", item.replaced_by], ["replaces", item.replaces]].filter(([, v]) => v.length);
  if (links.length) h += `<p>${links.map(([k, v]) => `${k} ${v.map((x) => `<a href="#" data-goto="${esc(x)}">${esc(x)}</a>`).join(", ")}`).join(" · ")}</p>`;
  if (item.kind === "Rule") {
    h += `<h3>Blast radius: reports whose conversion used this rule (${impact.length})</h3>`;
    h += impact.length ? `<table><tr><th>Query</th><th>Pair</th><th>Verdict history</th></tr>${impact.map((r) => `<tr><td class="mono">${esc(r.query)}</td><td>${esc(r.pair)}</td><td>${history(r.history)}</td></tr>`).join("")}</table>` : `<p class="muted">No workload conversion used it.</p>`;
  } else {
    h += `<h3>Fired on current conversions (${hits.length})</h3>`;
    h += hits.length ? `<table><tr><th>Query</th><th>Pair</th><th>Verdict</th></tr>${hits.map((r) => `<tr><td class="mono">${esc(r.query)}</td><td>${esc(r.pair)}</td><td>${chip(r.verdict, "v-" + r.verdict)}</td></tr>`).join("")}</table>` : `<p class="muted">Not on any current conversion.</p>`;
  }
  h += `<h3>Tests and engine runs (${tests.length})</h3><table><tr><th>Test</th><th>SQL</th><th>Runs</th></tr>${tests.map((t) => `<tr><td class="mono">${esc(t.test)}${t.origin && t.origin !== "seed" ? " " + chip(t.origin) : ""}</td><td><code>${esc(t.sql)}</code></td><td>${t.runs.filter((r) => r.kind).map((r) => chip(`${r.kind}: ${r.verdict}`, "v-" + r.verdict)).join(" ")}</td></tr>`).join("")}</table>`;
  h += diagram(tests, impact);
  $("#detail").innerHTML = h;
  $("#detail").querySelectorAll("[data-goto]").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); selected = a.dataset.goto; renderKnowledge(); renderDetail(); }));
}

function runConsole() {
  const t0 = performance.now();
  try {
    const env = run($("#cypher").value, { rule: $("#ruleparam").value, id: $("#ruleparam").value });
    const cols = env.columns;
    $("#out").innerHTML = `<table><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr>${env.rows.map((r) => `<tr>${cols.map((c) => `<td class="mono">${esc(typeof r[c] === "object" ? JSON.stringify(r[c]) : r[c])}</td>`).join("")}</tr>`).join("")}</table>`;
    $("#timing").textContent = `${env.rows.length} rows in ${(performance.now() - t0).toFixed(1)} ms, in your browser`;
  } catch (e) {
    $("#out").innerHTML = `<p class="error">${esc(e.message)}</p>`;
  }
}

function setSnap(name) {
  snap = name;
  document.querySelectorAll(".snapshots button").forEach((b) => b.classList.toggle("active", b.dataset.snap === name));
  load(name);
  renderKnowledge();
  renderDetail();
  runConsole();
}

async function main() {
  try {
    await init();
    data = await (await fetch("graph.json")).json();
    renderResults();
    $("#cypher").value = Q.impact;
    document.querySelectorAll(".snapshots button").forEach((b) => b.addEventListener("click", () => setSnap(b.dataset.snap)));
    $("#run").addEventListener("click", runConsole);
    const start = new URLSearchParams(location.search).get("state");
    setSnap(data.snapshots[start] ? start : "committed");
  } catch (e) {
    $("#detail").innerHTML = `<p class="error">Could not start: ${esc(e.message)}</p>`;
  }
}
main();
