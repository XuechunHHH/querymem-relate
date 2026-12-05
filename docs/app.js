// The website (overview and playground) for QueryMem (LLD-07, LLD-11). Renders the precomputed results from graph.json first, then loads
// Relate WebAssembly (vendored under vendor/), rebuilds the exported graph in an in-memory database, and
// answers every panel with Cypher run in the page.
const ENGINE = "./vendor/relate-wasm-1.5.0/relate.js";
const ENGINE_TIMEOUT_MS = 8000;

const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const chip = (text, cls = "") => `<span class="chip ${esc(cls)}">${esc(text)}</span>`;
const VERDICTS = new Set(["PASS", "MISMATCH", "TARGET_ERROR", "SOURCE_ERROR"]);
const DIALECTS = { sqlite: "SQLite", postgres: "Postgres", duckdb: "DuckDB" };
const dialect = (d) => DIALECTS[d] ?? d;
const pairName = (p) => p.split("->").map(dialect).join(" → ");

const STATES = ["committed", "after_audit", "after_replacement"];
const NOTES = {
  committed: "The graph as committed: seed knowledge verified on real engines, plus one conversion per Chinook report for both pairs.",
  after_audit: "A counterexample, SELECT 'É' LIKE 'é', was added to R-LIKE-ILIKE and audited. The rule is quarantined, and every report that used it was re-checked without it.",
  after_replacement: "R-LIKE-ASCII-FOLD, a SQL template, passed every test of the rule it replaces. R-LIKE-ILIKE is deprecated, and the affected reports were re-checked again.",
};

const Q = {
  knowledge: `MATCH (k) WHERE k:Rule OR k:Trap OR k:Gate
RETURN labels(k)[0] AS kind, k.id AS id, k.status AS status, k.source AS source, k.target AS target, k.summary AS summary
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
  proof: `MATCH (r:Run)-[:OF]->(t:Test)-[:CHECKS]->(k {id: $rule})
RETURN t.id AS test, t.origin AS origin, r.kind AS run, r.verdict AS verdict, r.engines AS engines
ORDER BY test, run`,
  revisions: `MATCH (new:Conversion)-[:REVISES]->(old:Conversion)-[:CONVERTS]->(q:Query)
OPTIONAL MATCH (new)-[:USED]->(r:Rule)
RETURN q.name AS query, old.verdict AS before, new.verdict AS after, collect(r.id) AS rules_used
ORDER BY query, after`,
};
// "Ask the graph": plain questions, each one Cypher query, answered in a sentence.
Q.proofs = `MATCH (t:Test)-[:CHECKS]->(k {id: $id})
OPTIONAL MATCH (r:Run)-[:OF]->(t)
WITH t, k, collect(r.kind + ': ' + r.verdict) AS rs
RETURN t.sql AS test, t.origin AS origin,
       reduce(s = '', x IN rs | s + CASE WHEN s = '' THEN '' ELSE ', ' END + x) AS runs, k.status AS status
ORDER BY test`;
Q.inuse = `MATCH (c:Conversion {status: 'current'})-[:USED]->(r:Rule)
MATCH (c)-[:CONVERTS]->(q:Query)
RETURN r.id AS rule, r.status AS status, count(q) AS reports, collect(q.name) AS which
ORDER BY reports DESC, rule`;
Q.contents = `MATCH (n)
RETURN labels(n)[0] AS label, count(*) AS nodes
ORDER BY nodes DESC`;
const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;
const ASK = [
  { id: "blast", label: "Which reports break if this rule is wrong?", kinds: ["Rule"], q: "impact",
    say: (rows, id) => {
      if (!rows.length) return `No report was converted with ${id}.`;
      const changed = rows.filter((r) => new Set(r.history).size > 1).length;
      const wrong = rows.filter((r) => last(r.history) !== "PASS").length;
      return `${plural(rows.length, "report")} ${rows.length === 1 ? "was" : "were"} converted with ${id}. ` +
        (wrong ? `${wrong} of them return wrong rows now.` : changed ? `${changed} broke when it was quarantined and match again now.` : "All of them still return the same rows as SQLite.");
    } },
  { id: "proof", label: "What proves this rule or trap?", kinds: ["Rule", "Trap", "Gate"], q: "proofs",
    say: (rows, id) => {
      if (!rows.length) return `${id} has no tests in this state.`;
      const failing = rows.filter((r) => r.runs.includes("MISMATCH") && r.origin === "counterexample").length;
      return `${id} is ${rows[0].status}. ${plural(rows.length, "test")} back it, each run on both engines.` + (failing ? ` ${failing} of them is a counterexample it fails.` : "");
    } },
  { id: "fired", label: "Where did this trap fire?", kinds: ["Trap", "Gate"], q: "hits",
    say: (rows, id) => rows.length
      ? `${id} fired on ${plural(rows.length, "report")}. ` + ((n) => n
          ? `${n} of them return different rows.`
          : "All of them match on this data; the trap warns that other data could differ.")(rows.filter((r) => r.verdict !== "PASS").length)
      : `${id} did not fire on any report.` },
  { id: "inuse", label: "Which rules are the reports using?", kinds: null, q: "inuse",
    say: (rows) => `${plural(rows.length, "rule")} ${rows.length === 1 ? "is" : "are"} in use, across ${rows.reduce((a, r) => a + r.reports, 0)} report conversions.` },
  { id: "contents", label: "What is in the graph?", kinds: null, q: "contents",
    say: (rows) => `${rows.reduce((a, r) => a + r.nodes, 0)} nodes: ${rows.slice(0, 4).map((r) => `${r.nodes} ${r.label}`).join(", ")}, and more. Every test, run, and conversion is a node you can query.` },
];
let ask = ASK[0];

let data, RelateDb, db, snap = "committed", selected = null, playing = null;
const openGroups = new Set();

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
  if ($("#loadinfo")) $("#loadinfo").textContent = `${n} nodes · ${r} relationships`;
}

// ---- Results from graph.json (no engine needed) ----

function totals() {
  const all = { reports: 0, wrong: 0, failed: 0, fixed: 0, explained: 0, unexplained: 0, broken: 0, sources: [] };
  for (const [pair, r] of Object.entries(data.results)) {
    const t = r.totals, sum = (p) => Object.entries(t).filter(([k]) => k.startsWith(p)).reduce((a, [, v]) => a + v, 0);
    all.reports += Object.values(t).reduce((a, v) => a + v, 0) - (t.invalid_query ?? 0);
    all.wrong += sum("silent_drift");
    all.failed += sum("loud_failure");
    all.fixed += t.silent_drift_fixed_by_rule + t.silent_drift_fixed_by_types + t.loud_failure_fixed_by_rule + t.loud_failure_fixed_by_types;
    all.explained += t.silent_drift_explained + t.loud_failure_explained;
    all.unexplained += t.silent_drift_unexplained + t.loud_failure_unexplained;
    all.broken += t.broken_by_querymem;
    all.sources.push(dialect(pair.split("->")[0]));
  }
  return all;
}

function renderResults() {
  const a = totals(), b = (n) => `<strong>${esc(n)}</strong>`;
  const failed = a.failed ? ` and fails on ${b(a.failed)}` : "";
  const unexplained = a.unexplained ? `, leaves ${b(a.unexplained)} unexplained` : "";
  $("#hero").innerHTML = `Across ${b(a.reports)} Chinook reports moved from ${esc(a.sources.join(" and "))} to DuckDB, plain transpilation returns wrong rows on ${b(a.wrong)}${failed}. ` +
    `QueryMem fixes ${b(a.fixed)}, explains ${b(a.explained)}${unexplained}, and breaks ${b(a.broken)}.`;
  $("#results").innerHTML = `<span class="label">Committed run, by pair</span>` + Object.entries(data.results).map(([pair, r]) => {
    const t = r.totals, sum = (p) => Object.entries(t).filter(([k]) => k.startsWith(p)).reduce((acc, [, v]) => acc + v, 0);
    const fixed = t.silent_drift_fixed_by_rule + t.silent_drift_fixed_by_types + t.loud_failure_fixed_by_rule + t.loud_failure_fixed_by_types;
    const explained = t.silent_drift_explained + t.loud_failure_explained;
    return `<span class="card"><span class="pair">${esc(pairName(pair))}</span>
      <span class="bad">${esc(sum("silent_drift"))} wrong rows</span> · <span class="warn">${esc(sum("loud_failure"))} fail</span> ·
      <span class="good">${esc(fixed)} fixed</span> · ${esc(explained)} explained · ${esc(t.broken_by_querymem)} broken</span>`;
  }).join("");
}

function renderWorkloads() {
  const rows = data.workloads ?? [], n = (v) => esc(v.toLocaleString("en-US"));
  const repo = "https://github.com/XuechunHHH/querymem-relate/blob/main/";
  $("#workloads").innerHTML = `<thead><tr><th scope="col">Workload</th><th scope="col">Queries</th>
    <th scope="col">Plain transpile: wrong rows</th><th scope="col">Plain transpile: fails</th>
    <th scope="col">QueryMem fixes</th><th scope="col">Explains</th><th scope="col">Unexplained</th><th scope="col">Breaks</th></tr></thead><tbody>` +
    rows.map((w) => `<tr><th scope="row"><a href="${repo}${esc(w.reports[0])}">${esc(w.label)}</a>${w.held_out ? " <span class=\"muted\">held out</span>" : ""}</th>
      <td>${n(w.queries)}</td><td class="bad">${n(w.wrong)}</td><td class="bad">${n(w.failed)}</td>
      <td class="good">${n(w.fixed)}</td><td>${n(w.explained)}</td><td>${n(w.unexplained)}</td><td>${n(w.broken)}</td></tr>`).join("") + "</tbody>";
}

// ---- Knowledge list ----

function renderKnowledge() {
  const rows = run(Q.knowledge).rows;
  const story = [data.demo.rule, data.demo.replacement].map((id) => rows.find((r) => r.id === id)).filter(Boolean);
  const item = (r) => `<button data-id="${esc(r.id)}" class="${r.id === selected ? "active" : ""}"${r.id === selected ? ' aria-current="true"' : ""} title="${esc(r.summary)}"><span class="id">${esc(r.id)}</span> ${chip(r.status, "s-" + r.status)}</button>`;
  let html = `<h2 class="navhead">Knowledge in this state</h2><h3>Story</h3>${story.map(item).join("")}`;
  const groups = new Map();
  for (const r of rows) {
    if (story.includes(r)) continue;
    const g = `${dialect(r.source)} → ${dialect(r.target)} · ${r.kind.toLowerCase()}s`;
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(r);
  }
  for (const [g, items] of groups) {
    const open = openGroups.has(g) || items.some((r) => r.id === selected);
    html += `<details data-group="${esc(g)}"${open ? " open" : ""}><summary>${esc(g)} <span class="count">${esc(items.length)}</span></summary>${items.map(item).join("")}</details>`;
  }
  $("#knowledge").innerHTML = html;
  $("#knowledge").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => select(b.dataset.id)));
  $("#knowledge").querySelectorAll("details").forEach((d) => d.addEventListener("toggle", () => {
    if (d.open) openGroups.add(d.dataset.group); else openGroups.delete(d.dataset.group);
  }));
}

const STORY = () => !!$("#knowledge");  // the landing page's graph story
const ASKS = () => !!$("#questions");   // the playground's "Ask the graph"

function select(id) {
  selected = id;
  if (ASKS() && ask.kinds && [...$("#askid").options].some((o) => o.value === id)) $("#askid").value = id;
  if (STORY()) { renderKnowledge(); renderDetail(); }
  if (ASKS()) runConsole();
}

// ---- Detail panel ----

const last = (h) => h[h.length - 1];
function blastFacts(impact) {
  const wrongNow = impact.filter((r) => last(r.history) !== "PASS").length;
  const everWrong = impact.filter((r) => r.history.some((v) => v !== "PASS")).length;
  return { used: impact.length, wrongNow, everWrong, restored: everWrong - wrongNow };
}

const historyChips = (h) => `<span class="history">${h.map((v) => chip(v, "v-" + v)).join('<span class="arrow">→</span>')}</span>`;
const wrap = (html) => `<div class="scroll">${html}</div>`;

const RUN_ORDER = ["plain_sqlglot", "without_rule", "converted", "ignore", "rewrite", "audit"];
const RUN_LETTER = { plain_sqlglot: "P", without_rule: "W", converted: "C", ignore: "I", rewrite: "R", audit: "A", conversion: "V" };
// Node fills carry the kind (test, rule, report); strokes carry the verdict. Colours live in style.css.
const STATUS_TONE = { trusted: "good", confirmed: "good", quarantined: "bad", rejected: "bad" };

function diagram(item, tests, right, relLabel) {
  // Columns: Run -[:OF]-> Test -[:CHECKS]-> item <-[:USED or :HIT]- Conversion -[:CONVERTS]-> Query.
  // The SVG is drawn at the width it is shown at, so 13 px text renders at 13 px.
  const W = Math.max(760, Math.floor(($("#detail").clientWidth || 800) - 50));
  const rowH = 32, top = 58, left = tests.slice(0, 10), rows = right.slice(0, 10);
  const related = item.replaced_by.length ? { id: item.replaced_by[0], dir: "out" } : item.replaces.length ? { id: item.replaces[0], dir: "in" } : null;
  const n = Math.max(left.length, rows.length, 1), cy = top + ((n - 1) * rowH) / 2;
  const H = Math.ceil(Math.max(top + n * rowH - 8, cy + (related ? 104 : 30)));
  const charW = 7.9, boxW = (label) => Math.ceil(label.length * charW + 18);
  const box = (x, y, w, label, cls) =>
    `<g class="node ${cls}"><rect x="${x}" y="${y - 11}" width="${w}" height="22" rx="4"/><text x="${x + 9}" y="${y + 4.5}">${esc(label)}</text></g>`;
  const line = (x1, y1, x2, y2, cls = "") => `<line class="edge ${cls}" x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}"/>`;
  const unit = W / 812;
  const col = { run: 8, test: 8 + 84 * unit, item: 300 * unit, conv: 490 * unit, query: 600 * unit };
  const itemW = boxW(item.id), testW = Math.min(150 * unit, col.item - col.test - 40);
  let s = `<svg class="diagram" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(`Graph around ${item.id}: ${left.length} tests with their engine runs, and ${rows.length} reports`)}">`;
  s += `<text class="hd" x="8" y="18">(:Run)-[:OF]-&gt;(:Test)-[:CHECKS]-&gt;(:${esc(item.kind)})&lt;-[:${esc(relLabel)}]-(:Conversion)-[:CONVERTS]-&gt;(:Query)</text>`;
  const head = (x, t) => `<text class="hd" x="${x}" y="42">${esc(t)}</text>`;
  s += head(col.run, "Runs") + head(col.test, "Tests") + head(col.item, item.kind) + (rows.length ? head(col.conv, "Conversions") + head(col.query, "Reports") : "");
  left.forEach((t, i) => {
    const y = top + i * rowH;
    const runs = t.runs.filter((r) => r.kind).sort((a, b) => RUN_ORDER.indexOf(a.kind) - RUN_ORDER.indexOf(b.kind)).slice(0, 4);
    const failed = t.runs.some((r) => (r.kind === "audit" || r.kind === "rewrite") && r.verdict !== "PASS");
    const counter = t.origin === "counterexample";
    const label = t.test.startsWith(item.id) ? t.test.slice(item.id.length) : t.test;
    runs.forEach((r, j) => {
      const x = col.run + j * 19, tone = r.verdict === "PASS" ? "good" : "bad";
      s += `<g class="verd ${tone}"><title>${esc(`${r.kind}: ${r.verdict}`)}</title><rect x="${x}" y="${y - 8}" width="16" height="16" rx="3"/><text x="${x + 8}" y="${y + 4}" text-anchor="middle" font-size="11">${esc(RUN_LETTER[r.kind] ?? "?")}</text></g>`;
    });
    s += line(col.test - 6, y, col.run + runs.length * 19 - 2, y);
    s += line(col.test + testW, y, col.item, cy, failed ? "bad" : "");
    s += box(col.test, y, testW, label, `test${failed ? " bad" : counter ? " counter" : ""}`);
  });
  rows.forEach((c, i) => {
    const y = top + i * rowH, tone = last(c.history) === "PASS" ? "good" : "bad";
    const short = c.history.map((x) => (x === "PASS" ? "✓" : "✗")).join(" → ");
    s += line(col.item + itemW, cy, col.conv, y, tone);
    s += `<g class="verd ${tone}"><rect x="${col.conv}" y="${y - 11}" width="${90 * unit}" height="22" rx="4"/><text x="${col.conv + 9}" y="${y + 4.5}">${esc(short)}</text></g>`;
    s += line(col.conv + 90 * unit, y, col.query, y) + box(col.query, y, Math.min(boxW(c.query), W - col.query - 6), c.query, "report");
  });
  if (related) {
    const ry = cy + 78, rx = col.item;
    const [y1, y2] = related.dir === "out" ? [cy + 12, ry - 13] : [ry - 13, cy + 12];
    s += `<line class="edge dep" x1="${rx + 24}" y1="${y1}" x2="${rx + 24}" y2="${y2}" marker-end="url(#arrow)"/>`;
    s += `<text class="deplabel" x="${rx + 32}" y="${(cy + ry) / 2 + 4}">DEPRECATED_BY</text>`;
    s += box(rx, ry, boxW(related.id), related.id, "related");
  }
  s += `<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path class="arrowhead" d="M0,0 L10,5 L0,10 z"/></marker></defs>`;
  s += box(col.item, cy, itemW, item.id, `item ${STATUS_TONE[item.status] ?? ""}`) + "</svg>";
  const sw = (v) => `<span class="sw" style="background: var(--node-${v})"></span>`;
  const legend = `<p class="legend">${sw("test")}tests ${sw("rule")}${esc(item.kind.toLowerCase())} ${sw("report")}reports. ` +
    `Run letters: P plain sqlglot, W without the rule, C converted, R rewrite, A audit. A green outline means the engines agreed (PASS), red means they did not. A dashed outline marks a counterexample.</p>`;
  return wrap(s) + legend;
}

function blastHeading(item, impact) {
  const f = blastFacts(impact), id = esc(item.id);
  if (!f.used) return `Blast radius: no workload conversion used ${id}`;
  let tail;
  if (f.wrongNow) tail = `<span class="bad">${f.wrongNow} now return wrong rows</span>`;
  else if (f.restored && !item.replaced_by.length) return `Blast radius: <span class="good">${f.restored} of ${f.everWrong} restored by ${id}</span> · ${f.used} reports use it`;
  else if (f.restored) tail = `<span class="good">${f.restored} of ${f.everWrong} restored by ${esc(item.replaced_by[0])}</span>`;
  else tail = `<span class="good">all ${f.used} return correct rows</span>`;
  return `Blast radius: ${f.used} reports used ${id} · ${tail}`;
}

function renderDetail() {
  const item = run(Q.item, { id: selected }).rows[0];
  if (!item) { $("#detail").innerHTML = `<p class="muted">${esc(selected)} does not exist in this state.</p>`; return; }
  const tests = run(Q.tests, { id: selected }).rows;
  const isRule = item.kind === "Rule";
  const impact = isRule ? run(Q.impact, { rule: selected }).rows : [];
  const hits = isRule ? [] : run(Q.hits, { id: selected }).rows;
  let h = `<h2>${esc(item.id)} ${chip(item.status, "s-" + item.status)} <span class="muted kind">${esc(item.kind)} · ${esc(dialect(item.source))} → ${esc(dialect(item.target))}</span></h2><p>${esc(item.summary)}</p>`;
  if (item.match_template) h += `<p class="mono templ">match: <code>${esc(item.match_template)}</code><br>rewrite: <code>${esc(item.rewrite_template)}</code></p>`;
  if (item.suggestion) h += `<p>Suggestion: ${esc(item.suggestion)}</p>`;
  const links = [["warns about", item.warns], ["replaced by", item.replaced_by], ["replaces", item.replaces]].filter(([, v]) => v.length);
  if (links.length) h += `<p>${links.map(([k, v]) => `${esc(k)} ${v.map((x) => `<a href="#" data-goto="${esc(x)}">${esc(x)}</a>`).join(", ")}`).join(" · ")}</p>`;
  if (isRule) {
    h += `<h3 id="blast">${blastHeading(item, impact)}</h3>`;
    h += diagram(item, tests, impact, "USED");
    h += impact.length ? wrap(`<table><tr><th>Report</th><th>Pair</th><th>Verdict history</th></tr>${impact.map((r) => {
      const wrong = last(r.history) !== "PASS", restored = !wrong && r.history.some((v) => v !== "PASS");
      return `<tr class="${wrong ? "row-bad" : restored ? "row-good" : ""}"><td class="mono">${esc(r.query)}</td><td>${esc(pairName(r.pair))}</td><td>${historyChips(r.history)}</td></tr>`;
    }).join("")}</table>`) : "";
  } else {
    h += `<h3 id="blast">Fired on current conversions (${esc(hits.length)})</h3>`;
    h += diagram(item, tests, hits.map((r) => ({ query: r.query, history: [r.verdict] })), "HIT");
    h += hits.length ? wrap(`<table><tr><th>Report</th><th>Pair</th><th>Verdict</th></tr>${hits.map((r) => `<tr><td class="mono">${esc(r.query)}</td><td>${esc(pairName(r.pair))}</td><td>${chip(r.verdict, "v-" + r.verdict)}</td></tr>`).join("")}</table>`) : `<p class="muted">Not on any current conversion.</p>`;
  }
  const origin = (o) => (o && o !== "seed" ? " " + chip(`origin: ${o === "proposed" ? "proposal" : o}`, o === "counterexample" ? "o-counter" : "") : "");
  h += `<h3>Tests and engine runs (${esc(tests.length)})</h3>` + wrap(`<table><tr><th>Test</th><th>SQL</th><th>Runs</th></tr>${tests.map((t) => `<tr><td class="mono">${esc(t.test)}${origin(t.origin)}</td><td><code>${esc(t.sql)}</code></td><td>${t.runs.filter((r) => r.kind).map((r) => chip(`${r.kind}: ${r.verdict}`, "v-" + r.verdict)).join(" ")}</td></tr>`).join("")}</table>`);
  $("#detail").innerHTML = h;
  $("#detail").querySelectorAll("[data-goto]").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); select(a.dataset.goto); }));
}

// ---- Console ----

function cell(v) {
  if (Array.isArray(v) && v.every((x) => x === null || typeof x !== "object")) {
    return v.length && v.every((x) => VERDICTS.has(x)) ? historyChips(v) : v.map((x) => chip(x)).join(" ");
  }
  if (v !== null && typeof v === "object") return `<code>${esc(JSON.stringify(v))}</code>`;
  return VERDICTS.has(v) ? chip(v, "v-" + v) : esc(v);
}

function runConsole(custom = false) {
  const t0 = performance.now();
  try {
    const p = $("#askid").value;
    const env = run($("#cypher").value, { rule: p, id: p });
    $("#answer").textContent = custom ? `Your query returned ${plural(env.rows.length, "row")}.` : ask.say(env.rows, p);
    const cols = env.columns;
    $("#out").innerHTML = wrap(`<table><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr>${env.rows.map((r) => `<tr>${cols.map((c) => `<td class="mono">${cell(r[c])}</td>`).join("")}</tr>`).join("")}</table>`);
    $("#timing").textContent = `${env.rows.length} ${env.rows.length === 1 ? "row" : "rows"} · ${(performance.now() - t0).toFixed(1)} ms`;
  } catch (e) {
    $("#out").innerHTML = `<p class="error">${esc(e.message)}</p>`;
    $("#answer").textContent = "The query did not run. The error is below.";
    $("#timing").textContent = "";
  }
}

function setAsk(qid, keep = true) {
  ask = ASK.find((a) => a.id === qid) || ask;
  document.querySelectorAll("#questions button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.q === ask.id)));
  $("#aboutrow").hidden = !ask.kinds;
  if (ask.kinds) {
    const items = run(Q.knowledge).rows.filter((r) => ask.kinds.includes(r.kind));
    const prev = keep ? $("#askid").value : "";
    const want = [prev, selected].find((v) => items.some((r) => r.id === v)) || items[0]?.id;
    $("#askid").innerHTML = items.map((r) => `<option value="${esc(r.id)}"${r.id === want ? " selected" : ""}>${esc(r.id)} (${esc(r.kind.toLowerCase())}, ${esc(r.status)})</option>`).join("");
  }
  $("#cypher").value = Q[ask.q];
  runConsole();
}

// ---- States ----

function setSnap(name) {
  snap = name;
  window.dispatchEvent(new CustomEvent("qm:state", { detail: name }));
  document.querySelectorAll(".stepper button").forEach((b) => {
    const on = b.dataset.snap === name;
    b.classList.toggle("active", on);
    b.setAttribute("aria-pressed", String(on));
  });
  const url = new URL(location.href);
  url.searchParams.set("state", name);
  history.replaceState(null, "", url);
  load(name);
  if (name === "after_replacement") selected = data.demo.replacement;
  else if (!selected || !run(Q.item, { id: selected }).rows.length) selected = data.demo.rule;
  const i = STATES.indexOf(name);
  if ($("#snaptext")) $("#snaptext").textContent = NOTES[name];
  if ($("#next")) $("#next").textContent = i < STATES.length - 1 ? "Next step →" : "Back to step 1";
  if (STORY()) { renderKnowledge(); renderDetail(); }
  if (ASKS()) setAsk(ask.id);
}

function storyCaption(name) {
  const { rule, replacement, counterexample } = data.demo;
  const f = blastFacts(run(Q.impact, { rule }).rows);
  if (name === "committed") {
    const n = run(Q.tests, { id: rule }).rows.length;
    return `Step 1. ${rule} is trusted. ${n} engine-checked tests back it, and ${f.used} reports use it with correct rows.`;
  }
  if (name === "after_audit") return `Step 2. The counterexample ${counterexample} fails the audit, so ${rule} is quarantined. ${f.wrongNow} of ${f.used} reports now return wrong rows.`;
  return `Step 3. ${replacement} passes every test of the rule it replaces. ${f.restored} of ${f.everWrong} reports return correct rows again.`;
}

function stopPlay() {
  if ($("#caption")) $("#caption").hidden = true;  // Esc, a manual step change, or the end of the story clears it
  if (!playing) return;
  playing.stop = true;
  clearTimeout(playing.timer);
  playing.resolve?.();
  playing = null;
  $("#play")?.setAttribute("aria-pressed", "false");
  if ($("#play")) $("#play").textContent = "▶ Play the story";
}

async function play() {
  if (playing) { stopPlay(); return; }
  const token = (playing = { stop: false });
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  $("#play").textContent = "■ Stop (Esc)";
  $("#play").setAttribute("aria-pressed", "true");
  for (const name of STATES) {
    if (token.stop) return;
    if (name !== "after_replacement") selected = data.demo.rule;
    setSnap(name);
    $("#caption").hidden = false;
    $("#caption").textContent = storyCaption(name);
    $("#steps").scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
    await new Promise((resolve) => { token.resolve = resolve; token.timer = setTimeout(resolve, 4500); });
  }
  if (!token.stop) stopPlay();
}

// ---- Engine ----

let attempt = 0;
async function loadEngine() {
  let timer;
  const timeout = new Promise((_, reject) => { timer = setTimeout(() => reject(new Error(`timed out after ${ENGINE_TIMEOUT_MS / 1000} s`)), ENGINE_TIMEOUT_MS); });
  try {
    const url = new URL(ENGINE, import.meta.url);
    if (attempt++) url.searchParams.set("retry", String(attempt));
    const mod = await Promise.race([import(url.href), timeout]);
    await Promise.race([mod.default(), timeout]);
    return mod.RelateDb;
  } finally {
    clearTimeout(timer);
  }
}

async function startEngine() {
  const status = $("#detail") || $("#answer");
  status.innerHTML = `<p class="muted">Loading the Relate WebAssembly engine…</p>`;
  try {
    RelateDb = await loadEngine();
  } catch (e) {
    status.innerHTML = `<p class="error">Could not load the Relate WebAssembly engine (${esc(e.message)}). The live views need it.</p><button id="retry">Retry</button>`;
    if ($("#hero-badge")) {
      $("#hero-badge").dataset.state = "error";
      $("#hero-badge").textContent = "not loaded";
      $("#hero-sql").closest(".win-line").hidden = true;
      $("#hero-cols").innerHTML = `<p class="col placeholder">The live comparison needs the Relate engine. The numbers above come from graph.json.</p>`;
    }
    $("#retry").addEventListener("click", startEngine);
    return;
  }
  document.querySelectorAll(".stepper button, #play, #next, #run").forEach((b) => (b.disabled = false));
  const start = new URLSearchParams(location.search).get("state");
  setSnap(data.snapshots[start] ? start : "committed");
  const item = new URLSearchParams(location.search).get("item");
  if (item && STORY()) { select(item); $("#story").scrollIntoView(); }
  import("./play.js").then((m) => m.setup({
    run,
    state: () => snap,
    refresh: () => { if (ASKS()) setAsk(ask.id); },
    reset: () => setSnap(snap),
    // "See its proof": the proof lives in the story on the landing page.
    select: (id) => STORY()
      ? (select(id), $("#detail").scrollIntoView({ behavior: "smooth", block: "start" }))
      : location.assign(`index.html?state=${snap}&item=${encodeURIComponent(id)}#story`),
  }));
}

async function main() {
  try {
    data = await (await fetch("graph.json")).json();
  } catch (e) {
    ($("#detail") || $("#answer")).innerHTML = `<p class="error">Could not load graph.json: ${esc(e.message)}</p>`;
    return;
  }
  if ($("#hero")) renderResults();
  if ($("#workloads")) renderWorkloads();
  if (ASKS()) {
    $("#questions").innerHTML = ASK.map((a) => `<button type="button" class="preset" data-q="${esc(a.id)}" aria-pressed="false">${esc(a.label)}</button>`).join("");
    $("#questions").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => setAsk(b.dataset.q)));
    $("#askid").addEventListener("change", () => runConsole());
    $("#run").addEventListener("click", () => runConsole(true));
    $("#cypher").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); runConsole(true); } });
  }
  document.querySelectorAll(".stepper button").forEach((b) => b.addEventListener("click", () => { stopPlay(); setSnap(b.dataset.snap); }));
  $("#next")?.addEventListener("click", () => { stopPlay(); setSnap(STATES[(STATES.indexOf(snap) + 1) % STATES.length]); });
  $("#play")?.addEventListener("click", play);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") stopPlay(); });
  let resizeTimer;
  window.addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(() => db && selected && STORY() && renderDetail(), 150); });
  await startEngine();
}
main();
