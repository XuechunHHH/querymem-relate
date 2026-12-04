"""Narration for video/quarantine.py, one sentence per line, in order. Each sentence becomes one audio
clip and one caption, and the scene waits for it to finish before moving on.

`uv run --no-project --with kokoro-onnx --with soundfile python video/narration.py [narrated|presentation]`
writes video/audio/<script>/<key>.wav with
Kokoro (Apache-2.0), run locally. The model files go to ~/.cache/querymem-tts on the first run.
"""

from __future__ import annotations

LINES = {
    "q1": "Here is a report query from a music store's database: customers whose last name starts with g.",
    "q2": "On SQLite it returns seven people. Moved to DuckDB, it still runs, and returns no one.",
    "q3": "SQLite's LIKE ignores case. DuckDB's does not. So there is a rule: rewrite LIKE as ILIKE.",
    "p1": "QueryMem does not trust a rule because someone wrote it.",
    "p2": "Each rule is a node in a Relate graph, linked to tests that ran on both engines. This one passes all of them.",
    "p3": "And every conversion records the rules it used. Four reports were converted with this one.",
    "c1": "Now a new case turns up: a capital E with an accent.",
    "c2": "SQLite folds only plain A to Z, so it says false. DuckDB's ILIKE folds every letter, and says true.",
    "c3": "The rule fails its own test, so QueryMem quarantines it.",
    "b1": "Which reports relied on it? In the graph, that is one traversal.",
    "b2": "From the rule, back along every USED edge, to each conversion and the query it converted.",
    "b3": "Each one is checked again without the rule. Three of the four now return the wrong rows.",
    "r1": "The fix comes back as a SQL template, not code: fold A to Z on both sides, then compare with LIKE.",
    "r2": "Before it is trusted, it has to pass every test the old rule had, the counterexample included.",
    "r3": "It does. The old rule is deprecated, and the graph keeps the link between them.",
    "e1": "The three reports are checked once more, and all of them match SQLite again.",
    "e2": "Every step left its proof in the graph.",
    "end": "QueryMem on Relate. Memory your agent can check.",
}

# The presentation cut (video/presentation.md): a fast plain-language opening, then the graph story.
PRESENTATION = {
    "h1": ("Every company runs on reports. Sales. Customers. Revenue.", 1.15),
    "h2": ("Behind every report is a database query, written in SQL.", 1.15),
    "h3": ("Teams move those queries to faster databases, and AI agents now rewrite them in minutes.", 1.15),
    "h4": ("Here's the catch.", 1.0),
    "h5": ("The query still runs. No error. No warning. And it gives a different answer.", 1.1),
    "h6": ("On a real test database, plain translation got 13 of 60 reports wrong. Silently.", 1.1),
    "h7": ("So how do you trust an agent's rewrite?", 1.0),
    "r1": ("Meet QueryMem: memory for coding agents, kept in Relate. One small graph file. No server.", 1.05,
           "Meet Query Mem: memory for coding agents, kept in Relate. One small graph file. No server."),
    "r2": ("One real report in it: customers whose last name starts with g.", 1.05),
    "r3": ("Converting it adds a Conversion node, linked to the report and to the rule it used: LIKE becomes ILIKE.", 1.05,
           "Converting it adds a Conversion node, linked to the report and to the rule it used: LIKE becomes eye-like."),
    "r4": ("The rule's proof is Test nodes, each with Run nodes on SQLite and DuckDB.", 1.05),
    "r5": ("A new test, a capital E with an accent, fails. The rule is quarantined.", 1.05),
    "r6": ("Who relied on it? One Cypher query along the USED edges: four reports, in under a millisecond.", 1.05),
    "r7": ("Each is checked again. A new Conversion revises the old one, so the history stays in the graph. Three now break.", 1.05),
    "r8": ("A replacement must pass every old test, the counterexample too. It does. The three match again.", 1.05),
    "t7": ("Across 60 reports: 10 fixed, 5 explained, none broken.", 1.0),
    "c1": ("Try it in your browser. Pick a query, change one value, run it on both engines. Nothing to install.", 1.05),
    "c2": ("QueryMem on Relate. Memory your agent can check.", 0.95, "Query Mem on Relate. Memory your agent can check."),
}

# Each entry is (caption, speed) or (caption, speed, spoken): spoken is what the voice reads when the
# caption's spelling would be misread (ILIKE is not "I like").
# The playground segment, recorded live in a browser by video/record_playground.mjs.
PLAYGROUND = {
    "p1": ("Try it yourself in the playground. Pick a rule, write a test it must pass, and press Audit the rule.", 1.05),
    "p2": ("Your test runs on SQLite and DuckDB, right in the browser. They disagree, so QueryMem quarantines the rule.", 1.05,
           "Your test runs on SQLite and DuckDB, right in the browser. They disagree, so Query Mem quarantines the rule."),
    "p3": ("Then one traversal in Relate finds every report that used it. Three of four now return wrong rows.", 1.05),
    "p4": ("Every change Relate stored is listed, as Cypher.", 1.05),
    "p5": ("It isn't a mock-up. It runs the same graph functions as the command line, on Relate in your browser, and a test checks both give the same result.", 1.05),
}

SCRIPTS = {"narrated": {k: (v, 1.05) for k, v in LINES.items()}, "presentation": PRESENTATION, "playground": PLAYGROUND}
VOICE = "am_michael"


def text(script: str, key: str) -> str:
    return SCRIPTS[script][key][0]


def main() -> None:
    import sys
    from pathlib import Path

    script = sys.argv[1] if len(sys.argv) > 1 else "narrated"

    import soundfile as sf
    from kokoro_onnx import Kokoro

    models = Path.home() / ".cache" / "querymem-tts"
    base = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
    models.mkdir(parents=True, exist_ok=True)
    for name in ("kokoro-v1.0.onnx", "voices-v1.0.bin"):
        if not (models / name).is_file():
            import urllib.request

            urllib.request.urlretrieve(f"{base}/{name}", models / name)
    tts = Kokoro(str(models / "kokoro-v1.0.onnx"), str(models / "voices-v1.0.bin"))
    out = Path(__file__).parent / "audio" / script
    out.mkdir(parents=True, exist_ok=True)
    total = 0.0
    for key, entry in SCRIPTS[script].items():
        line, speed, spoken = (*entry, entry[0])[:3]
        samples, rate = tts.create(spoken, voice=VOICE, speed=speed, lang="en-us")
        sf.write(out / f"{key}.wav", samples, rate)
        total += len(samples) / rate
    print(f"wrote {len(SCRIPTS[script])} clips to {out}, {total:.1f} s of speech", flush=True)


if __name__ == "__main__":
    main()
