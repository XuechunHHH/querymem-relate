// Try your own query (LLD-11). Pyodide runs sqlglot, the QueryMem converter, and SQLite; duckdb-wasm runs
// DuckDB; the rules that apply come from the graph state selected on the page (Relate WASM).
const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.27.7/full/";
const DUCKDB = "https://cdn.jsdelivr.net/npm/@duckdb/duckdb-wasm@1.33.1-dev57.0/+esm";

const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const STATE_NAMES = { committed: "1. Trusted rule", after_audit: "2. Counterexample quarantines it", after_replacement: "3. Verified replacement restores it" };

let host, examples = [], current = null, py = null, duck = null, duckVersion = "";

const VERDICT = {
  rewrite: ["good", "QueryMem rewrote the query with a verified rule, and DuckDB now returns the same rows as SQLite."],
  safe: ["good", "Same rows on both engines. This query needed no rule."],
  warn: ["warn", "Same rows here, but a confirmed trap fired: other data could still differ. Read it below."],
  mismatch: ["bad", "DuckDB returns different rows than SQLite, even after QueryMem's conversion."],
  block: ["bad", "Blocked: a confirmed gate says this has no safe DuckDB equivalent."],
  unverified: ["warn", "Not verified: the query failed on SQLite, so there was nothing to compare against."],
  error: ["bad", ""],
};

function setStatus(text, ready = false) {
  $("#engine-status").textContent = text;
  $("#run-check").disabled = !ready;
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
`);
  return p;
}

// ---- Examples and the query ---------------------------------------------------------------------

function sqlFor(ex, value) { return ex.sql.replace("{value}", value); }

function pickExample(id) {
  current = examples.find((e) => e.id === id);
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
  const rows = side.rows.map((r) => `<tr>${r.map((c) => `<td class="mono">${esc(typeof c === "object" && c !== null ? JSON.stringify(c) : c)}</td>`).join("")}</tr>`).join("");
  const more = side.count > side.rows.length ? `<p class="muted small">First ${side.rows.length} of ${side.count} rows.</p>` : "";
  return `<div class="scroll"><table>${rows}</table></div>${more}`;
}

function column(title, how, side, same) {
  const mark = same === true ? `<span class="same">same rows as SQLite</span>` : same === false ? `<span class="diff">different from SQLite</span>` : "";
  const count = side.error ? "error" : `${side.count} ${side.count === 1 ? "row" : "rows"}`;
  return `<div class="pcol${same === false ? " differs" : ""}"><div class="engine">${esc(title)}</div><div class="how">${esc(how)}</div><div class="pcount">${esc(count)}</div>${mark}${rowsTable(side)}</div>`;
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
    <div class="pcols">
      ${column("SQLite", "the source", r.source, null)}
      ${column("DuckDB", "after plain transpile", r.plain, r.plain.same)}
      ${column("DuckDB", "after QueryMem", r.querymem, r.querymem.same)}
    </div>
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
    renderResult(JSON.parse(await py.globals.get("check_json")(querySql())));
    $("#check-out").insertAdjacentHTML("beforeend", `<p class="muted small">Checked in ${((performance.now() - t0) / 1000).toFixed(2)} s.</p>`);
  } catch (e) {
    $("#check-out").innerHTML = `<p class="verdict bad">${esc(String(e.message || e).split("\n").slice(-2).join(" "))}</p>`;
  } finally {
    $("#run-check").disabled = false;
  }
}

// ---- Setup ----------------------------------------------------------------------------------

export async function setup(api) {
  host = api;
  examples = await (await fetch("play/examples.json")).json();
  $("#ex-list").innerHTML = examples.map((e) => `<button type="button" data-id="${esc(e.id)}" aria-pressed="false">${esc(e.title)}</button>`).join("");
  $("#ex-list").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => pickExample(b.dataset.id)));
  $("#free").addEventListener("toggle", () => { if ($("#free").open) $("#free-sql").value = sqlFor(current, $("#ex-value").value); });
  $("#free-sql").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); runCheck(); } });
  $("#run-check").addEventListener("click", runCheck);
  const showState = () => { $("#play-state").textContent = STATE_NAMES[host.state()]; };
  window.addEventListener("qm:state", showState);
  showState();
  pickExample(examples[0].id);
  setStatus("Loading SQLite, DuckDB, and the QueryMem converter in your browser. The first time takes about 10 seconds.");
  try {
    const t0 = performance.now();
    [py, duck] = await Promise.all([startPython(), startDuckDB()]);
    setStatus(`Ready in ${((performance.now() - t0) / 1000).toFixed(1)} s. Both engines hold the Chinook database.`, true);
  } catch (e) {
    const lines = String(e.message || e).trim().split("\n");
    console.error(e);
    setStatus(`Could not start the engines (${lines[lines.length - 1]}). The rest of the page still works; or run it locally: querymem try.`);
  }
}
