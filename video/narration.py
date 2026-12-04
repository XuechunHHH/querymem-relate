"""Narration for video/quarantine.py, one sentence per line, in order. Each sentence becomes one audio
clip and one caption, and the scene waits for it to finish before moving on.

`uv run --with kokoro-onnx --with soundfile python video/narration.py` writes video/audio/<key>.wav with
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

VOICE = "am_michael"
SPEED = 1.05


def main() -> None:
    from pathlib import Path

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
    out = Path(__file__).parent / "audio"
    out.mkdir(exist_ok=True)
    total = 0.0
    for key, text in LINES.items():
        samples, rate = tts.create(text, voice=VOICE, speed=SPEED, lang="en-us")
        sf.write(out / f"{key}.wav", samples, rate)
        total += len(samples) / rate
    print(f"wrote {len(LINES)} clips to {out}, {total:.1f} s of speech")


if __name__ == "__main__":
    main()
