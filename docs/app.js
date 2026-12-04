// Browser view for QueryMem (LLD-07). Renders the precomputed results from graph.json first, then loads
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
const PRESETS = [["Blast radius", "impact"], ["Proof chain for $rule", "proof"], ["Every revised conversion", "revisions"]];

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
  $("#loadinfo").textContent = `${n} nodes and ${r} relationships in the in-browser Relate graph.`;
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
  $("#hero").innerHTML = `${b(a.reports)} Chinook report queries moved from ${esc(a.sources.join(" and "))} to DuckDB. ` +
    `Plain transpilation returns wrong rows on ${b(a.wrong)}${failed}. ` +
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

function select(id) {
  selected = id;
  $("#ruleparam").value = id;
  renderKnowledge();
  renderDetail();
  runConsole();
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
const STATUS_COLOR = { trusted: "#3fb950", confirmed: "#3fb950", quarantined: "#f85149", rejected: "#f85149", deprecated: "#d29922", redundant: "#d29922", unconfirmed: "#d29922" };
const NEUTRAL = "#6e7681", BAD = "#f85149", GOOD = "#3fb950", WARN = "#d29922";

function diagram(item, tests, right, relLabel) {
  // Columns: Run -[:OF]-> Test -[:CHECKS]-> item <-[:USED or :HIT]- Conversion -[:CONVERTS]-> Query.
  // The SVG is drawn at the width it is shown at, so 13 px text renders at 13 px.
  const W = Math.max(760, Math.floor(($("#detail").clientWidth || 800) - 34));
  const rowH = 32, top = 58, left = tests.slice(0, 10), rows = right.slice(0, 10);
  const related = item.replaced_by.length ? { id: item.replaced_by[0], dir: "out" } : item.replaces.length ? { id: item.replaces[0], dir: "in" } : null;
  const n = Math.max(left.length, rows.length, 1), cy = top + ((n - 1) * rowH) / 2;
  const H = Math.ceil(Math.max(top + n * rowH - 8, cy + (related ? 104 : 30)));
  const mono = `font-family="ui-monospace, SFMono-Regular, Menlo, monospace"`;
  const charW = 7.9, boxW = (label) => Math.ceil(label.length * charW + 18);
  const box = (x, y, w, label, stroke, fill = "#e6edf3", dash = "") =>
    `<rect x="${x}" y="${y - 11}" width="${w}" height="22" rx="5" fill="#161b22" stroke="${stroke}" stroke-width="1.5"${dash ? ` stroke-dasharray="${dash}"` : ""}/>` +
    `<text x="${x + 9}" y="${y + 4.5}" fill="${fill}" ${mono} font-size="13">${esc(label)}</text>`;
  const unit = W / 812;
  const col = { run: 8, test: 8 + 84 * unit, item: 300 * unit, conv: 490 * unit, query: 600 * unit };
  const itemW = boxW(item.id), testW = Math.min(150 * unit, col.item - col.test - 40);
  let s = `<svg class="diagram" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(`Graph around ${item.id}: ${left.length} tests with their engine runs, and ${rows.length} reports`)}">`;
  s += `<text x="8" y="18" fill="#8b949e" ${mono} font-size="12">(:Run)-[:OF]-&gt;(:Test)-[:CHECKS]-&gt;(:${esc(item.kind)})&lt;-[:${esc(relLabel)}]-(:Conversion)-[:CONVERTS]-&gt;(:Query)</text>`;
  const head = (x, t) => `<text x="${x}" y="42" fill="#8b949e" font-size="12" font-weight="600">${esc(t)}</text>`;
  s += head(col.run, "Runs") + head(col.test, "Tests") + head(col.item, item.kind) + (rows.length ? head(col.conv, "Conversions") + head(col.query, "Reports") : "");
  left.forEach((t, i) => {
    const y = top + i * rowH;
    const runs = t.runs.filter((r) => r.kind).sort((a, b) => RUN_ORDER.indexOf(a.kind) - RUN_ORDER.indexOf(b.kind)).slice(0, 4);
    const failed = t.runs.some((r) => (r.kind === "audit" || r.kind === "rewrite") && r.verdict !== "PASS");
    const counter = t.origin === "counterexample";
    const label = t.test.startsWith(item.id) ? t.test.slice(item.id.length) : t.test;
    runs.forEach((r, j) => {
      const x = col.run + j * 19, c = r.verdict === "PASS" ? GOOD : BAD;
      s += `<g><title>${esc(`${r.kind}: ${r.verdict}`)}</title><rect x="${x}" y="${y - 8}" width="16" height="16" rx="3" fill="#161b22" stroke="${c}" stroke-width="1.5"/><text x="${x + 8}" y="${y + 4}" text-anchor="middle" fill="${c}" ${mono} font-size="11">${esc(RUN_LETTER[r.kind] ?? "?")}</text></g>`;
    });
    s += `<line x1="${col.test - 6}" y1="${y}" x2="${col.run + runs.length * 19 - 2}" y2="${y}" stroke="${NEUTRAL}"/>`;
    s += `<line x1="${col.test + testW}" y1="${y}" x2="${col.item}" y2="${cy}" stroke="${failed ? BAD : NEUTRAL}"${failed ? "" : ' stroke-opacity=".8"'}/>`;
    s += box(col.test, y, testW, label, failed ? BAD : counter ? WARN : NEUTRAL, counter ? WARN : "#e6edf3");
  });
  rows.forEach((c, i) => {
    const y = top + i * rowH, v = last(c.history), color = v === "PASS" ? GOOD : BAD;
    const short = c.history.map((x) => (x === "PASS" ? "✓" : "✗")).join(" → ");
    s += `<line x1="${col.item + itemW}" y1="${cy}" x2="${col.conv}" y2="${y}" stroke="${color}" stroke-opacity=".7"/>` + box(col.conv, y, 90 * unit, short, color, color);
    s += `<line x1="${col.conv + 90 * unit}" y1="${y}" x2="${col.query}" y2="${y}" stroke="${NEUTRAL}"/>` + box(col.query, y, Math.min(boxW(c.query), W - col.query - 6), c.query, NEUTRAL);
  });
  if (related) {
    const ry = cy + 78, rx = col.item;
    const [y1, y2] = related.dir === "out" ? [cy + 12, ry - 13] : [ry - 13, cy + 12];
    s += `<line x1="${rx + 24}" y1="${y1}" x2="${rx + 24}" y2="${y2}" stroke="${WARN}" stroke-dasharray="5 4" marker-end="url(#arrow)"/>`;
    s += `<text x="${rx + 32}" y="${(cy + ry) / 2 + 4}" fill="${WARN}" ${mono} font-size="12">DEPRECATED_BY</text>`;
    s += box(rx, ry, boxW(related.id), related.id, NEUTRAL, "#e6edf3", "4 3");
  }
  s += `<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="${WARN}"/></marker></defs>`;
  s += box(col.item, cy, itemW, item.id, STATUS_COLOR[item.status] ?? "#58a6ff", STATUS_COLOR[item.status] ?? "#e6edf3") + "</svg>";
  const legend = `<p class="legend">Run letters: P plain sqlglot, W without the rule, C converted, R rewrite, A audit. Green means the engines agreed (PASS), red means they did not. A red test failed its rewrite or audit; amber text marks a counterexample.</p>`;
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

function runConsole() {
  const t0 = performance.now();
  try {
    const p = $("#ruleparam").value;
    const env = run($("#cypher").value, { rule: p, id: p });
    const cols = env.columns;
    $("#out").innerHTML = wrap(`<table><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr>${env.rows.map((r) => `<tr>${cols.map((c) => `<td class="mono">${cell(r[c])}</td>`).join("")}</tr>`).join("")}</table>`);
    $("#timing").textContent = `${env.rows.length} ${env.rows.length === 1 ? "row" : "rows"} in ${(performance.now() - t0).toFixed(1)} ms, in your browser`;
  } catch (e) {
    $("#out").innerHTML = `<p class="error">${esc(e.message)}</p>`;
    $("#timing").textContent = "";
  }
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
  $("#ruleparam").value = selected;
  const i = STATES.indexOf(name);
  $("#snaptext").textContent = NOTES[name];
  $("#next").textContent = i < STATES.length - 1 ? "Next step →" : "Back to step 1";
  renderKnowledge();
  renderDetail();
  runConsole();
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
  if (!playing) return;
  playing.stop = true;
  clearTimeout(playing.timer);
  playing.resolve?.();
  playing = null;
  $("#play").textContent = "▶ Play the story";
  $("#play").setAttribute("aria-pressed", "false");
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
  $("#detail").innerHTML = `<p class="muted">Loading the Relate WebAssembly engine…</p>`;
  try {
    RelateDb = await loadEngine();
  } catch (e) {
    $("#detail").innerHTML = `<p class="error">Could not load the Relate WebAssembly engine (${esc(e.message)}). The numbers above come from graph.json. The live Cypher views need the engine.</p><button id="retry">Retry</button>`;
    $("#retry").addEventListener("click", startEngine);
    return;
  }
  document.querySelectorAll(".stepper button, #play, #next, #run").forEach((b) => (b.disabled = false));
  const start = new URLSearchParams(location.search).get("state");
  setSnap(data.snapshots[start] ? start : "committed");
  import("./play.js").then((m) => m.setup({
    run,
    state: () => snap,
    select: (id) => { select(id); $("#detail").scrollIntoView({ behavior: "smooth", block: "start" }); },
  }));
}

async function main() {
  try {
    data = await (await fetch("graph.json")).json();
  } catch (e) {
    $("#detail").innerHTML = `<p class="error">Could not load graph.json: ${esc(e.message)}</p>`;
    return;
  }
  renderResults();
  $("#cypher").value = Q.impact;
  $("#presets").innerHTML = PRESETS.map(([label, key]) => `<button type="button" class="preset" data-q="${esc(key)}">${esc(label)}</button>`).join("");
  $("#presets").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => { $("#cypher").value = Q[b.dataset.q]; runConsole(); }));
  document.querySelectorAll(".stepper button").forEach((b) => b.addEventListener("click", () => { stopPlay(); setSnap(b.dataset.snap); }));
  $("#next").addEventListener("click", () => { stopPlay(); setSnap(STATES[(STATES.indexOf(snap) + 1) % STATES.length]); });
  $("#play").addEventListener("click", play);
  $("#run").addEventListener("click", runConsole);
  $("#cypher").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); runConsole(); } });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") stopPlay(); });
  let resizeTimer;
  window.addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(() => db && selected && renderDetail(), 150); });
  await startEngine();
}
main();
