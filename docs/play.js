// Try your own query (LLD-11). Pyodide runs sqlglot, the QueryMem converter, and SQLite; duckdb-wasm runs
// DuckDB; the rules that apply come from the graph state selected on the page (Relate WASM).
const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.27.7/full/";
const DUCKDB = "https://cdn.jsdelivr.net/npm/@duckdb/duckdb-wasm@1.33.1-dev57.0/+esm";

const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const STATE_NAMES = { committed: "1. Trusted rule", after_audit: "2. Counterexample quarantines it", after_replacement: "3. Verified replacement restores it" };

const HERO_EXAMPLE = "like-search";

let host, examples = [], current = null, py = null, duck = null, duckVersion = "";
// One check at a time: the hero and the Run button share one Python and one DuckDB connection.
let queue = Promise.resolve();
const serial = (fn) => { const p = queue.then(fn, fn); queue = p.catch(() => {}); return p; };
const check = (sql) => serial(async () => JSON.parse(await py.globals.get("check_json")(sql)));
const audit = (rule, sql) => serial(async () => JSON.parse(await py.globals.get("break_json")(rule, sql, `sqlite in pyodide / duckdb ${duckVersion} wasm`, new Date().toISOString())));

const VERDICT = {
  rewrite: ["good", "QueryMem rewrote the query with a verified rule, and DuckDB now returns the same rows as SQLite."],
  safe: ["good", "Same rows on both engines. This query needed no rule."],
  warn: ["warn", "Same rows here, but a confirmed trap fired: other data could still differ. Read it below."],
  mismatch: ["bad", "DuckDB returns different rows than SQLite, even after QueryMem's conversion."],
  block: ["bad", "Blocked: a confirmed gate says this has no safe DuckDB equivalent."],
  unverified: ["warn", "Not verified: the query failed on SQLite, so there was nothing to compare against."],
  error: ["bad", ""],
};

const TRY = () => !!$("#ex-list");   // the playground page
const HERO = () => !!$("#hero-cols"); // the landing page

function setStatus(text, ready = false, state = ready ? "ready" : "busy") {
  if ($("#break-badge")) {
    $("#break-badge").dataset.state = state;
    $("#break-badge").textContent = { ready: "ready", busy: "loading", error: "not loaded" }[state];
    $("#break-run").disabled = $("#break-reset").disabled = !ready;
  }
  if (!TRY()) return;
  $("#engine-status").textContent = text;
  $("#run-check").disabled = !ready;
  $("#engine-badge").dataset.state = state;
  $("#engine-badge").textContent = { ready: "ready", busy: "loading", error: "not loaded" }[state];
}

// ---- Engines ----------------------------------------------------------------------------------

async function startDuckDB() {
  const duckdb = await import(DUCKDB);
  const bundle = await duckdb.selectBundle(duckdb.getJsDelivrBundles());
  const workerUrl = URL.createObjectURL(new Blob([`importScripts("${bundle.mainWorker}");`], { type: "text/javascript" }));
  const db = new duckdb.AsyncDuckDB(new duckdb.VoidLogger(), new Worker(workerUrl));
  await db.instantiate(bundle.mainModule, bundle.pthreadWorker);
  URL.revokeObjectURL(workerUrl);
  const conn = await db.connect();
  for (const stmt of await (await fetch("play/chinook.duckdb.json")).json()) await conn.query(stmt);
  duckVersion = String((await conn.query("SELECT version() AS v")).toArray()[0].v);
  return conn;
}

// Arrow values to JSON that keeps their type, read by playground.from_js on the Python side.
function cellFromArrow(v, type) {
  if (v === null || v === undefined) return null;
  const id = type.typeId;
  if (typeof v === "bigint") return { t: "int", v: v.toString() };
  if (id === 7) {  // Decimal: a 128-bit two's complement integer in four 32-bit words
    let n = 0n;
    for (let i = 3; i >= 0; i--) n = (n << 32n) | BigInt(v[i] >>> 0);
    if (v[3] & 0x80000000) n -= 1n << 128n;
    const neg = n < 0n, digits = (neg ? -n : n).toString().padStart(type.scale + 1, "0");
    const s = type.scale ? `${digits.slice(0, -type.scale)}.${digits.slice(-type.scale)}` : digits;
    return { t: "decimal", v: (neg ? "-" : "") + s };
  }
  if (id === 10) return { t: "timestamp", v: new Date(Number(v)).toISOString().replace("Z", "") };
  if (id === 8) return { t: "date", v: new Date(Number(v)).toISOString().slice(0, 10) };
  if (typeof v === "number" || typeof v === "boolean" || typeof v === "string") return v;
  return String(v);
}

async function runDuck(sql) {
  const table = await duck.query(sql);
  const fields = table.schema.fields;
  const out = [];
  for (let r = 0; r < table.numRows; r++) out.push(fields.map((f, i) => cellFromArrow(table.getChildAt(i).get(r), f.type)));
  return JSON.stringify(out);
}

async function startPython() {
  const { loadPyodide } = await import(PYODIDE + "pyodide.mjs");
  const p = await loadPyodide({ indexURL: PYODIDE });
  await p.loadPackage(["micropip", "sqlite3"]);
  const micropip = p.pyimport("micropip");
  for (const w of await (await fetch("play/wheels.json")).json()) await micropip.install.callKwargs(new URL(`py/${w}`, location.href).href, { deps: false });
  p.globals.set("FIXTURE", await (await fetch("play/chinook.sqlite.sql")).text());
  p.globals.set("DDL", await (await fetch("play/chinook.ddl.sql")).text());
  p.globals.set("js_graph", (q, params) => JSON.stringify(host.run(q, JSON.parse(params)).rows));
  p.globals.set("js_duck", runDuck);
  await p.runPythonAsync(`
import json, sqlite3
from querymem_relate import playground
_src = sqlite3.connect(":memory:")
_src.executescript(FIXTURE)
_conn = playground.GraphConn(lambda q, p: json.loads(js_graph(q, json.dumps(p))))
async def _target(q):
    return json.loads(await js_duck(q))
async def check_json(sql):
    return json.dumps(await playground.check(sql, DDL, _conn, lambda q: _src.execute(q).fetchall(), _target))
async def break_json(rule, sql, engines, at):
    return json.dumps(await playground.break_rule(rule, sql, DDL, _conn, lambda q: _src.execute(q).fetchall(), _target, engines, at), default=str)
`);
  return p;
}

// ---- Examples and the query ---------------------------------------------------------------------

function sqlFor(ex, value) { return ex.sql.replace("{value}", value); }

function pickExample(id) {
  current = examples.find((e) => e.id === id) || examples[0];
  id = current.id;
  document.querySelectorAll("#ex-list button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.id === id)));
  const [before, after] = current.sql.split("{value}");
  $("#ex-sql").innerHTML = `<code>${esc(before)}</code><input id="ex-value" aria-label="The value to change" spellcheck="false" value="${esc(current.value)}" size="${Math.max(current.value.length + 1, 4)}"><code>${esc(after)}</code>`;
  $("#ex-value").addEventListener("input", (e) => { e.target.size = Math.max(e.target.value.length + 1, 4); syncFree(); });
  $("#ex-value").addEventListener("keydown", (e) => { if (e.key === "Enter") runCheck(); });
  $("#ex-shows").textContent = current.shows;
  $("#ex-try").textContent = current.try;
  syncFree();
  $("#check-out").innerHTML = `<p class="muted">Press "Run on both engines" to see the three results.</p>`;
}

function syncFree() { if (!$("#free").open) $("#free-sql").value = sqlFor(current, $("#ex-value").value); }

function querySql() { return $("#free").open ? $("#free-sql").value : sqlFor(current, $("#ex-value").value); }

// ---- Results ----------------------------------------------------------------------------------

function rowsTable(side) {
  if (side.error) return `<p class="error">${esc(side.error)}</p>`;
  if (!side.count) return `<p class="muted">No rows.</p>`;
  const rows = side.rows.map((r, i) => `<tr style="--i: ${i}">${r.map((c) => `<td class="mono">${esc(typeof c === "object" && c !== null ? JSON.stringify(c) : c)}</td>`).join("")}</tr>`).join("");
  const more = side.count > side.rows.length ? `<p class="muted small">First ${side.rows.length} of ${side.count} rows.</p>` : "";
  return `<div class="scroll"><table>${rows}</table></div>${more}`;
}

function column(title, how, side, same, extra = "", rows = true) {
  const head = `<div class="engine">${esc(title)}</div><div class="how">${esc(how)}</div>`;
  if (!side) return `<div class="col">${head}<div class="pcount placeholder">…</div></div>`;
  const mark = same === true ? `<span class="same">same rows as SQLite</span>` : same === false ? `<span class="diff">different from SQLite</span>` : "";
  const count = side.error ? "error" : `${esc(side.count)}<small>${side.count === 1 ? "row" : "rows"}</small>`;
  const tone = same === false ? " differs" : same === true ? " matches" : "";
  return `<div class="col${tone}">${head}<div class="pcount">${count}</div>${mark}${rows ? rowsTable(side) : ""}${extra}</div>`;
}

function columns(r, notes = {}) {
  return `<div class="cols3">
      ${column("SQLite", "the source", r && r.source, null)}
      ${column("DuckDB", "after plain transpile", r && r.plain, r && r.plain.same, notes.plain)}
      ${column("DuckDB", "after QueryMem", r && r.querymem, r && r.querymem.same, notes.querymem, !(notes.compact && r.querymem.same))}
    </div>`;
}

function knowledgeLine(id, kind) {
  const env = host.run("MATCH (k {id: $id}) RETURN k.summary AS summary, k.status AS status", { id });
  const k = env.rows[0] || {};
  return `<li><span class="kind">${esc(kind)}</span> <code>${esc(id)}</code> <span class="chip s-${esc(k.status)}">${esc(k.status)}</span> ${esc(k.summary)} <button type="button" class="link" data-proof="${esc(id)}">See its proof</button></li>`;
}

function renderResult(r) {
  let [tone, text] = VERDICT[r.verdict] || ["warn", r.verdict];
  if (r.verdict === "mismatch" && r.traps.length) text = "DuckDB returns different rows, and a confirmed trap explains why. No rewrite is safe here, so QueryMem flags it for a person.";
  if (r.verdict === "error") { $("#check-out").innerHTML = `<p class="verdict bad">${esc(r.error)}</p>`; return; }
  const plainNote = r.plain.same === false ? " Plain transpile alone gets it wrong." : r.plain.error ? " Plain transpile alone fails on DuckDB." : "";
  const items = [...r.rules.map((id) => knowledgeLine(id, "Rule")), ...r.traps.map((id) => knowledgeLine(id, "Trap")), ...r.gates.map((id) => knowledgeLine(id, "Gate"))];
  $("#check-out").innerHTML = `
    <p class="verdict ${tone}"><strong>${esc(r.verdict)}</strong> ${esc(text + plainNote)}</p>
    ${columns(r)}
    ${items.length ? `<h4>What QueryMem used</h4><ul class="used">${items.join("")}</ul>` : `<p class="muted">No rule, trap, or gate applied.</p>`}
    <details class="sqls"><summary>Show the DuckDB SQL</summary>
      <p class="muted small">Plain transpile</p><pre><code>${esc(r.plain_sql)}</code></pre>
      <p class="muted small">QueryMem</p><pre><code>${esc(r.target_sql)}</code></pre></details>
    <p class="muted small">Rules from graph state ${esc(STATE_NAMES[host.state()])}. DuckDB ${esc(duckVersion)} in your browser; the published numbers were measured on DuckDB 2.0.1.</p>`;
  $("#check-out").querySelectorAll("[data-proof]").forEach((b) => b.addEventListener("click", () => host.select(b.dataset.proof)));
}

async function runCheck() {
  if (!py || !duck) return;
  $("#run-check").disabled = true;
  $("#check-out").innerHTML = `<p class="muted">Running on SQLite and DuckDB…</p>`;
  try {
    const t0 = performance.now();
    renderResult(await check(querySql()));
    $("#check-out").insertAdjacentHTML("beforeend", `<p class="muted small">Checked in ${((performance.now() - t0) / 1000).toFixed(2)} s.</p>`);
  } catch (e) {
    $("#check-out").innerHTML = `<p class="verdict bad">${esc(String(e.message || e).split("\n").slice(-2).join(" "))}</p>`;
  } finally {
    $("#run-check").disabled = false;
  }
}

// ---- Hero: one real report, run three ways ------------------------------------------------------

function heroShell(ex) {
  const [before, after] = ex.sql.split("{value}");
  $("#hero-sql").innerHTML = `${esc(before)}<span class="hl">${esc(ex.value)}</span>${esc(after)}`;
  $("#hero-sql").closest(".win-line").hidden = false;
  $("#hero-cols").innerHTML = columns(null);
  $("#hero-badge").dataset.state = "busy";
  $("#hero-badge").textContent = "loading";
}

function firstSentences(text, n) {
  const parts = String(text ?? "").split(". ");
  return parts.slice(0, n).join(". ").replace(/\.?$/, ".");
}

async function renderHero(ex) {
  const badge = $("#hero-badge");
  try {
    const t0 = performance.now();
    const r = await check(sqlFor(ex, ex.value));
    if (r.verdict === "error") throw new Error(r.error);
    const rule = r.rules[0] && host.run("MATCH (k:Rule {id: $id}) RETURN k.summary AS summary", { id: r.rules[0] }).rows[0];
    const notes = {
      compact: true,
      plain: r.plain.same === false && rule ? `<p class="why">${esc(firstSentences(rule.summary, 2))}</p>` : "",
      querymem: r.rules.length ? `<span class="by">Fixed by <code>${esc(r.rules.join(", "))}</code></span>` : "",
    };
    $("#hero-cols").innerHTML = columns(r, notes);
    $("#hero-note").textContent = `Ran in this page in ${Math.max(1, Math.round(performance.now() - t0))} ms: SQLite in Pyodide, DuckDB ${duckVersion} in WebAssembly. Rules from graph state ${STATE_NAMES[host.state()]}.`;
    badge.dataset.state = "ready";
    badge.textContent = "ran in your browser";
  } catch (e) {
    console.error(e);
    badge.dataset.state = "error";
    badge.textContent = "not run";
    $("#hero-cols").innerHTML = `<p class="col placeholder">${esc(String(e.message || e).split("\n").slice(-1)[0])}</p>`;
  }
}

function heroFailed(message) {
  $("#hero-badge").dataset.state = "error";
  $("#hero-badge").textContent = "not run";
  $("#hero-note").textContent = `The engines did not start (${message}). The numbers above come from graph.json.`;
}

// ---- Setup ----------------------------------------------------------------------------------

export async function setup(api) {
  host = api;
  examples = await (await fetch("play/examples.json")).json();
  const heroEx = examples.find((e) => e.id === HERO_EXAMPLE) ?? examples[0];
  if (HERO()) heroShell(heroEx);
  if (TRY()) setupTry();
  if ($("#break-rule")) setupBreak();
  setStatus("Loading SQLite, DuckDB, and the QueryMem converter in your browser. The first time takes about 10 seconds.");
  try {
    const t0 = performance.now();
    [py, duck] = await Promise.all([startPython(), startDuckDB()]);
    setStatus(`Ready in ${((performance.now() - t0) / 1000).toFixed(1)} s. Both engines hold the Chinook database.`, true);
  } catch (e) {
    const lines = String(e.message || e).trim().split("\n");
    console.error(e);
    setStatus(`Could not start the engines (${lines[lines.length - 1]}). The rest of the page still works; or run it locally: querymem try.`, false, "error");
    if (HERO()) heroFailed(lines[lines.length - 1]);
    return;
  }
  if (HERO()) renderHero(heroEx);
}

function setupTry() {
  $("#ex-list").innerHTML = examples.map((e) => `<button type="button" data-id="${esc(e.id)}" aria-pressed="false">${esc(e.title)}</button>`).join("");
  $("#ex-list").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => pickExample(b.dataset.id)));
  $("#free").addEventListener("toggle", () => { if ($("#free").open) $("#free-sql").value = sqlFor(current, $("#ex-value").value); });
  $("#free-sql").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); runCheck(); } });
  $("#run-check").addEventListener("click", runCheck);
  const showState = () => { $("#play-state").textContent = STATE_NAMES[host.state()]; };
  window.addEventListener("qm:state", showState);
  showState();
  pickExample(new URLSearchParams(location.search).get("example") || examples[0].id);
}


// ---- Break a rule yourself ----------------------------------------------------------------------

// A starting test per rule: the first one breaks it, the others show a rule that holds.
const BREAK_HINTS = {
  "R-LIKE-ILIKE": ["SELECT 'É' LIKE 'é'", "Try 'É' LIKE 'é' (breaks it), then 'A' LIKE 'a' (holds)."],
  "R-LIKE-ASCII-FOLD": ["SELECT 'É' LIKE 'é'", "The replacement folds only A to Z, like SQLite, so the accented case holds now."],
  "R-CAST-TRUNC": ["SELECT CAST(-2.7 AS INTEGER), CAST(Total AS INTEGER) FROM Invoice LIMIT 3", "Negative numbers and real prices."],
  "R-JULIANDAY": ["SELECT julianday('2024-02-29 23:59:59') - julianday('2024-02-28')", "Leap days and times of day."],
  "R-TOTAL": ["SELECT total(Total) FROM Invoice WHERE BillingCountry = 'Atlantis'", "No rows at all."],
  "R-GROUP-BY-PK": ["SELECT c.CustomerId, c.Email, COUNT(*) FROM Customer c JOIN Invoice i ON i.CustomerId = c.CustomerId GROUP BY c.CustomerId ORDER BY 1 LIMIT 3", "Columns of a table grouped by its key."],
};

function fillBreakRules() {
  const rows = host.run(`MATCH (r:Rule)-[:FROM]->(:Dialect {id: 'sqlite'}) RETURN r.id AS id, r.status AS status, r.summary AS summary ORDER BY id`).rows;
  const prev = $("#break-rule").value || "R-LIKE-ILIKE";
  $("#break-rule").innerHTML = rows.map((r) => `<option value="${esc(r.id)}" data-summary="${esc(r.summary)}"${r.id === prev ? " selected" : ""}>${esc(r.id)} (${esc(r.status)})</option>`).join("");
  if (!rows.some((r) => r.id === prev) && rows.length) $("#break-rule").value = rows.find((r) => r.status === "trusted")?.id ?? rows[0].id;
  showBreakRule(false);
}

function showBreakRule(setSql = true) {
  const opt = $("#break-rule").selectedOptions[0];
  $("#break-summary").textContent = opt ? opt.dataset.summary : "";
  const [sql, hint] = BREAK_HINTS[$("#break-rule").value] ?? ["", ""];
  if (setSql && sql) $("#break-sql").value = sql;
  $("#break-hint").textContent = hint;
}

function cypherWithParams(w) {
  return esc(w.cypher).replace(/\$(\w+)/g, (m, k) => (k in w.params ? `<span class="pv">${esc(JSON.stringify(w.params[k]))}</span>` : m));
}

function renderBreak(r) {
  if (r.error) { $("#break-out").innerHTML = `<p class="verdict bad">${esc(r.error)}</p>`; return; }
  const rows = (x) => Array.isArray(x) ? (x.length ? x.map((row) => row.join(", ")).join(" · ") : "no rows") : `error: ${x}`;
  const held = r.verdict === "PASS";
  let h = `<p class="verdict ${held ? "good" : "bad"}"><strong>${held ? "held" : "broken"}</strong> ` +
    (held ? `SQLite and DuckDB agree on your test with ${esc(r.rule)} applied, so it stays trusted. Your test is now part of its proof.`
          : `SQLite and DuckDB disagree on your test with ${esc(r.rule)} applied, so QueryMem quarantined it and checked every report that used it again.`) +
    (r.fired ? "" : ` (The rule did not fire on this SQL, so this tests plain transpile.)`) + `</p>`;
  h += `<div class="cols2"><div class="col"><div class="engine">SQLite</div><div class="how">your test</div><p class="mono">${esc(rows(r.source))}</p></div>` +
       `<div class="col${held ? " good" : " bad"}"><div class="engine">DuckDB</div><div class="how">with ${esc(r.rule)}</div><p class="mono">${esc(rows(r.target))}</p></div></div>`;
  if (r.traversal) h += `<h4>Who used it: one traversal in Relate</h4><pre class="trav"><code>${esc(r.traversal.cypher.replace("$id", `'${r.rule}'`))}</code></pre>` +
    `<p class="muted small">${r.traversal.rows} conversions in ${r.traversal.ms} ms, read from the Relate graph in this page.</p>`;
  if (r.rechecked.length) {
    const bad = r.rechecked.filter((x) => x.after !== "PASS").length;
    h += `<h4>Blast radius: ${r.rechecked.length} reports used ${esc(r.rule)}; ${bad} now return wrong rows</h4><div class="scroll"><table><tr><th>Report</th><th>Before</th><th>After the re-check</th></tr>` +
      r.rechecked.map((x) => `<tr class="${x.after !== "PASS" ? "row-bad" : ""}"><td class="mono">${esc(x.query)}</td><td>${esc(x.before)}</td><td>${esc(x.after)}</td></tr>`).join("") + `</table></div>`;
  }
  h += `<details class="writes"><summary>Relate stored ${r.writes.length} changes in the graph in this page: show the Cypher</summary><ol>${r.writes.map((w) => `<li><code>${cypherWithParams(w)}</code></li>`).join("")}</ol></details>`;
  h += `<p class="muted small">Ask the graph below now sees your test. "Reset the graph" puts the published graph back.</p>`;
  $("#break-out").innerHTML = h;
}

async function runBreak() {
  if (!py || !duck) return;
  $("#break-run").disabled = true;
  $("#break-out").innerHTML = `<p class="muted">Running your test on SQLite and DuckDB…</p>`;
  try {
    const r = await audit($("#break-rule").value, $("#break-sql").value);
    renderBreak(r);
    host.refresh();
    fillBreakRules();
  } catch (e) {
    $("#break-out").innerHTML = `<p class="verdict bad">${esc(String(e.message || e).split("\n").slice(-2).join(" "))}</p>`;
  } finally {
    $("#break-run").disabled = false;
  }
}

function setupBreak() {
  fillBreakRules();
  showBreakRule(true);
  $("#break-rule").addEventListener("change", () => showBreakRule(true));
  $("#break-sql").addEventListener("keydown", (e) => { if (e.key === "Enter") runBreak(); });
  $("#break-run").addEventListener("click", runBreak);
  $("#break-reset").addEventListener("click", () => { host.reset(); fillBreakRules(); $("#break-out").innerHTML = `<p class="muted">The graph is back to the published state.</p>`; });
  window.addEventListener("qm:state", () => fillBreakRules());
}
