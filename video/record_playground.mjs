// Records the playground's "Break a rule" flow in a real browser, with the narration's captions
// drawn on the page, for the presentation video (video/assemble.py splices it in).
//
//   node video/record_playground.mjs [url]     (needs Playwright: npx playwright install chromium)
//
// Each narration line from video/audio/playground/<key>.wav shows its caption, runs its actions,
// then waits for the line to end, so the picture follows the voice. Writes
// video/media/playground/raw.webm and video/media/playground/cues.json (cue times, in seconds,
// from the start of the recording).
import { createRequire } from "node:module";
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, readdirSync, renameSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PW || "playwright");
const URL_ = process.argv[2] || "https://xuechunhhh.github.io/querymem-relate/play.html";
const out = join(here, "media", "playground");
mkdirSync(out, { recursive: true });

// Captions come from narration.py, so the words match the voice exactly.
const lines = JSON.parse(execFileSync("python3", ["-c",
  "import json,sys; sys.path.insert(0, 'video'); from narration import PLAYGROUND as P; print(json.dumps({k: v[0] for k, v in P.items()}))"],
  { cwd: join(here, ".."), encoding: "utf8" }));
const dur = (k) => {  // a 16-bit PCM WAV: data bytes / (rate * 2)
  const b = readFileSync(join(here, "audio", "playground", `${k}.wav`));
  return (b.length - 44) / (b.readUInt32LE(24) * 2);
};

const W = 1280, H = 720;
const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: W, height: H }, recordVideo: { dir: out, size: { width: W, height: H } }, reducedMotion: "reduce" });
const page = await ctx.newPage();
const t0 = Date.now();
await page.goto(URL_);
await page.waitForFunction(() => !document.querySelector("#break-run").disabled, null, { timeout: 180000 });
await page.addStyleTag({ content: `
  #qm-cap { position: fixed; left: 50%; bottom: 22px; transform: translateX(-50%); max-width: 1100px; z-index: 9999;
    font: 500 22px/1.35 system-ui, -apple-system, sans-serif; color: #fff; background: rgba(0,0,0,.82); padding: 10px 18px; border-radius: 6px; text-align: center; }
  #qm-callout { position: fixed; inset: 0; display: grid; place-items: center; z-index: 9998; background: rgba(10,17,20,.55); }
  #qm-callout div { max-width: 820px; background: #fff; color: #0a1114; padding: 28px 34px; border-radius: 10px; border-left: 6px solid #0a6190;
    font: 600 30px/1.3 system-ui, -apple-system, sans-serif; box-shadow: 0 12px 40px rgba(0,0,0,.25); }
  #qm-callout small { display: block; margin-top: 12px; font-weight: 400; font-size: 20px; color: #59656a; }` });
await page.evaluate(() => { const c = document.createElement("div"); c.id = "qm-cap"; c.hidden = true; document.body.append(c); });
await page.locator("#break").scrollIntoViewIfNeeded();
await page.evaluate(() => window.scrollBy(0, document.querySelector("#break").getBoundingClientRect().top - 70));
await page.waitForTimeout(800);

const cues = [];
const start = Date.now();
const now = () => (Date.now() - t0) / 1000;
async function line(key, act) {
  const at = now(), began = Date.now();
  await page.evaluate((t) => { const c = document.querySelector("#qm-cap"); c.textContent = t; c.hidden = false; }, lines[key]);
  await act();
  const rest = dur(key) * 1000 - (Date.now() - began);
  if (rest > 0) await page.waitForTimeout(rest);
  await page.waitForTimeout(250);
  cues.push({ key, start: at, end: at + dur(key), text: lines[key] });
}
const scrollTo = (sel, offset = 80) => page.evaluate(([s, o]) => window.scrollTo({ top: window.scrollY + document.querySelector(s).getBoundingClientRect().top - o, behavior: "smooth" }), [sel, offset]);

await line("p1", async () => {
  await page.selectOption("#break-rule", "R-LIKE-ILIKE");
  await page.waitForTimeout(700);
  await page.fill("#break-sql", "");
  await page.type("#break-sql", "SELECT 'É' LIKE 'é'", { delay: 70 });
  await page.waitForTimeout(500);
  await page.click("#break-run");
});
await line("p2", async () => {
  await page.waitForFunction(() => /verdict/.test(document.querySelector("#break-out").innerHTML) && !document.querySelector("#break-run").disabled, null, { timeout: 60000 });
  await scrollTo("#break-out .verdict", 120);
});
await line("p3", async () => {
  await page.waitForTimeout(400);
  await scrollTo("#break-out h4", 90);
  await page.waitForTimeout(2600);
  await scrollTo("#break-out h4:last-of-type", 90);
});
await line("p4", async () => {
  await page.click("#break-out .writes summary");
  await scrollTo("#break-out .writes", 90);
});
await line("p5", async () => {
  await page.evaluate(() => {
    const d = document.createElement("div"); d.id = "qm-callout";
    d.innerHTML = "<div>It isn't a mock-up.<small>Same graph functions as the CLI's counterexample and audit commands, on Relate WASM in this page. A test checks both paths give the same result.</small></div>";
    document.body.append(d);
  });
});
const end = now();
await ctx.close();
await browser.close();
const raw = readdirSync(out).filter((f) => f.endsWith(".webm") && f !== "raw.webm").map((f) => join(out, f)).pop();
renameSync(raw, join(out, "raw.webm"));
const first = cues[0].start;
writeFileSync(join(out, "cues.json"), JSON.stringify({ trim: first, end, cues: cues.map((c) => ({ ...c, start: c.start - first, end: c.end - first })) }, null, 1));
console.log(`recorded ${(end - first).toFixed(1)} s from ${URL_}`);
