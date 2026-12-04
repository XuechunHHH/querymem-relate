"""The quarantine story as a 3Blue1Brown-style animation (plan: video/scenes.md).

Every number and name comes from a real `querymem demo` run on the committed store, so the picture
cannot drift from what the code does. Render from the repo root:

    uv run --with manim manim -ql video/quarantine.py Quarantine            # quick preview
    uv run --with manim manim -qh video/quarantine.py Quarantine            # 1080p60 for the video
    uv run --with manim manim -qm --format gif video/quarantine.py Quarantine  # README

Manim needs cairo, pango, pkg-config, and ffmpeg (macOS: brew install cairo pango pkgconf ffmpeg).
"""

from __future__ import annotations

from manim import (
    BLUE_C, DOWN, GREEN, GREY_B, GREY_D, LEFT, RED, RIGHT, TEAL, UP, WHITE, YELLOW,
    Circumscribe, Create, DashedLine, FadeIn, FadeOut, Indicate, LaggedStart,
    Line, RoundedRectangle, Scene, ShowPassingFlash, Text, Transform, VGroup, Write,
)

from querymem_relate import demo

SANS = "Helvetica Neue"
MONO = "Menlo"
SAME, DIFF = GREEN, RED


def label(text: str, size: int = 26, color=WHITE, mono: bool = False) -> Text:
    return Text(text, font=MONO if mono else SANS, font_size=size, color=color)


def box(text: str, color, width: float | None = None, size: int = 22) -> VGroup:
    t = label(text, size, mono=True)
    r = RoundedRectangle(corner_radius=0.12, width=width or t.width + 0.5, height=t.height + 0.32, color=color, stroke_width=2.5)
    return VGroup(r, t.move_to(r))


def mark(ok: bool) -> Text:
    return Text("✓" if ok else "✗", font=SANS, font_size=26, color=SAME if ok else DIFF)


class Quarantine(Scene):
    def construct(self):
        r = demo.run()
        rule, repl = demo.RULE, demo.REPLACEMENT
        reports = [a["query"] for a in r["broken"]["affected"]]
        broken = {a["query"] for a in r["broken"]["affected"] if a["after"] != "PASS"}
        restored = {a["query"] for a in r["after"]["affected"] if a["after"] == "PASS"}
        n_tests = r["audit"]["tests"] - 1  # the seed tests, before the counterexample

        caption = label("", 30)
        caption.to_edge(UP, buff=0.45)

        def say(text: str):
            new = label(text, 30).to_edge(UP, buff=0.45)
            return Transform(caption, new) if caption.text else FadeIn(new)

        # ---- 1. The rule ------------------------------------------------------------------------
        sql = label("WHERE LastName LIKE 'g%'", 40, mono=True)
        sqlite = VGroup(label("SQLite", 28, BLUE_C), label("7 customers", 28)).arrange(DOWN, buff=0.2)
        duck = VGroup(label("DuckDB", 28, YELLOW), label("0 customers", 28, DIFF)).arrange(DOWN, buff=0.2)
        engines = VGroup(sqlite, duck).arrange(RIGHT, buff=3).next_to(sql, DOWN, buff=1)
        first = label("SQLite LIKE ignores case. DuckDB LIKE does not.", 30).to_edge(UP, buff=0.45)
        self.play(Write(sql), run_time=1.2)
        self.play(FadeIn(sqlite, shift=UP * 0.2), FadeIn(duck, shift=UP * 0.2), FadeIn(first))
        self.wait(1.2)
        fixed = label("WHERE LastName ILIKE 'g%'", 40, mono=True).move_to(sql)
        tag = label(rule, 24, TEAL, mono=True).next_to(fixed, UP, buff=0.35)
        self.play(Transform(sql, fixed), FadeIn(tag, shift=DOWN * 0.2), Transform(duck[1], label("7 customers", 28, SAME).move_to(duck[1])))
        self.wait(1.5)
        caption = first

        # ---- 2. The proof -----------------------------------------------------------------------
        node = box(rule, TEAL, size=24).move_to(UP * 0.1)
        self.play(FadeOut(engines), Transform(VGroup(sql, tag), node), say("Trusted: it passes every test, run on both engines."))
        rule_node = node
        self.remove(sql, tag)
        self.add(rule_node)

        tests = VGroup(*[box(f"test #{i}", GREY_B, width=2.2) for i in range(n_tests)]).arrange(DOWN, buff=0.45).move_to(LEFT * 4.3 + UP * 1.1).to_edge(LEFT, buff=1.1)
        test_marks = VGroup(*[mark(True).next_to(t, LEFT, buff=0.2) for t in tests])
        checks = VGroup(*[Line(t.get_right(), rule_node.get_left(), color=GREY_D, stroke_width=2) for t in tests])
        self.play(LaggedStart(*[FadeIn(t, shift=RIGHT * 0.3) for t in tests], lag_ratio=0.3))
        self.play(LaggedStart(*[Create(c) for c in checks], lag_ratio=0.3), LaggedStart(*[FadeIn(m) for m in test_marks], lag_ratio=0.3))

        rep = VGroup(*[box(q, SAME, width=4.3, size=20) for q in reports]).arrange(DOWN, buff=0.5).move_to(RIGHT * 4.2 + DOWN * 0.1)
        used = VGroup(*[Line(rule_node.get_right(), b.get_left(), color=GREY_D, stroke_width=2) for b in rep])
        self.play(say(f"{len(reports)} Chinook reports were converted with it."))
        self.play(LaggedStart(*[Create(u) for u in used], lag_ratio=0.2), LaggedStart(*[FadeIn(b, shift=LEFT * 0.3) for b in rep], lag_ratio=0.2), run_time=1.6)
        self.wait(1.5)

        # ---- 3. The counterexample --------------------------------------------------------------
        ce = box("SELECT 'É' LIKE 'é'", GREY_B, size=22).next_to(tests, DOWN, buff=0.7).align_to(tests, LEFT)
        ce_line = Line(ce.get_right(), rule_node.get_left(), color=GREY_D, stroke_width=2)
        self.play(say("One more test: an accented capital."), FadeIn(ce, shift=RIGHT * 0.5))
        verdicts = VGroup(
            VGroup(label("SQLite", 22, BLUE_C), label("false", 22)).arrange(RIGHT, buff=0.15),
            VGroup(label("DuckDB ILIKE", 22, YELLOW), label("true", 22)).arrange(RIGHT, buff=0.15),
        ).arrange(DOWN, aligned_edge=LEFT, buff=0.12).next_to(ce, DOWN, buff=0.25).align_to(ce, LEFT)
        self.play(Create(ce_line), FadeIn(verdicts))
        ce_mark = mark(False).next_to(ce, LEFT, buff=0.2)
        self.wait(1)
        self.play(FadeIn(ce_mark), Circumscribe(verdicts, color=DIFF))
        self.wait(0.8)
        q_label = label("quarantined", 22, DIFF).next_to(rule_node, DOWN, buff=0.2)
        self.play(Indicate(rule_node, color=DIFF, scale_factor=1.15))
        self.play(rule_node[0].animate.set_color(DIFF), FadeIn(q_label), say("The rule fails it, so it is quarantined."))
        self.wait(1.2)

        # ---- 4. The blast radius ----------------------------------------------------------------
        self.play(say("Which reports relied on it? One traversal from the rule."))
        cypher = label("MATCH (:Rule {id: $rule})<-[:USED]-(c:Conversion)-[:CONVERTS]->(q:Query)", 20, GREY_B, mono=True).to_edge(DOWN, buff=0.45)
        self.play(Write(cypher), run_time=1.6)
        flashes = [ShowPassingFlash(u.copy().set_color(DIFF).set_stroke(width=6), time_width=0.5) for u in used]
        self.play(LaggedStart(*flashes, lag_ratio=0.15), run_time=1.4)
        recolor = []
        for b, q in zip(rep, reports):
            if q in broken:
                recolor.append(b[0].animate.set_color(DIFF))
        self.play(LaggedStart(*recolor, lag_ratio=0.25), say(f"Re-checked without it: {len(broken)} of {len(reports)} now return wrong rows."))
        self.wait(3)

        # ---- 5. The replacement -----------------------------------------------------------------
        new_node = box(repl, TEAL, size=22).move_to(UP * 2.3)
        self.play(FadeOut(cypher), say("A replacement, as a SQL template: fold A-Z on both sides, then LIKE."), FadeIn(new_node, shift=DOWN * 0.3))
        self.wait(0.8)
        self.play(say("It must pass every test of the old rule, the counterexample included."))
        all_tests = [*tests, ce]
        new_checks = VGroup(*[Line(t.get_right(), new_node.get_left(), color=GREY_D, stroke_width=2) for t in all_tests])
        self.play(*[Transform(old, new) for old, new in zip([*checks, ce_line], new_checks)], run_time=1.2)
        self.play(Transform(ce_mark, mark(True).move_to(ce_mark)), Indicate(new_node, color=SAME))
        deprecated = label("deprecated", 22, GREY_B).move_to(q_label)
        dep = DashedLine(rule_node.get_top(), new_node.get_bottom(), color=GREY_B, dash_length=0.12)
        self.play(rule_node[0].animate.set_stroke(GREY_B, opacity=0.4), rule_node[1].animate.set_opacity(0.4), Transform(q_label, deprecated), Create(dep))
        self.wait(1)

        # ---- 6. Restored ------------------------------------------------------------------------
        new_used = VGroup(*[Line(new_node.get_right(), b.get_left(), color=GREY_D, stroke_width=2) for b in rep])
        self.play(say("The affected reports are re-checked with it."), *[Transform(u, n) for u, n in zip(used, new_used)], run_time=1.2)
        flashes = [ShowPassingFlash(u.copy().set_color(SAME).set_stroke(width=6), time_width=0.5) for u in new_used]
        self.play(LaggedStart(*flashes, lag_ratio=0.15), run_time=1.4)
        green = [b[0].animate.set_color(SAME) for b, q in zip(rep, reports) if q in broken and q in restored]
        hist = VGroup(*[
            label("PASS → MISMATCH → PASS" if q in broken else "PASS → PASS", 16, GREY_B).next_to(b, DOWN, buff=0.08)
            for b, q in zip(rep, reports)
        ])
        self.play(LaggedStart(*green, lag_ratio=0.25), FadeIn(hist), say(f"{len(broken & restored)} of {len(broken)} restored, and nothing else changed."))
        self.wait(3)

        end = VGroup(
            label("QueryMem on Relate", 44),
            label("Every rule links to the engine runs that prove it.", 28, GREY_B),
        ).arrange(DOWN, buff=0.35)
        self.play(*[FadeOut(m) for m in self.mobjects])
        self.play(FadeIn(end, shift=UP * 0.2))
        self.wait(2.5)


class Voiced(Scene):
    """A scene narrated by video/narration.py's SCRIPT. Each `line(key)` block shows that sentence as a
    caption, runs the animations inside it, then waits for the sentence's clip to end. tear_down
    writes video/<SCRIPT>.srt, and video/mux.py lays the clips onto the render at those times."""

    SCRIPT = ""
    SRT = ""  # defaults to SCRIPT

    def setup(self):
        import sys
        import textwrap
        import wave
        from contextlib import contextmanager
        from pathlib import Path

        sys.path.insert(0, str(Path(__file__).parent))
        from narration import text

        audio = Path(__file__).parent / "audio" / self.SCRIPT
        self.cues = []
        sub = [None]

        @contextmanager
        def line(key: str):
            with wave.open(str(audio / f"{key}.wav")) as w:
                dur = w.getnframes() / w.getframerate()
            start = self.renderer.time
            words = text(self.SCRIPT, key)
            new = Text(textwrap.fill(words, 72), font=SANS, font_size=24, color=WHITE, line_spacing=0.9).to_edge(DOWN, buff=0.3)
            if sub[0] is not None:
                self.remove(sub[0])
            self.add(new)
            sub[0] = self.subtitle = new
            yield
            rest = dur - (self.renderer.time - start)
            if rest > 0:
                self.wait(rest)
            self.wait(0.25)
            self.cues.append((key, start, start + dur, words))

        self.line = line

    def tear_down(self):
        from pathlib import Path

        def ts(s: float) -> str:
            ms = int(round(s * 1000))
            return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"

        srt = "\n".join(f"{i}\n{ts(a)} --> {ts(b)}\n{t}\n" for i, (_, a, b, t) in enumerate(self.cues, 1))
        (Path(__file__).parent / f"{self.SRT or self.SCRIPT}.srt").write_text(srt)


class Narrated(Voiced):
    """The same story at about 100 s, with a narrator and captions.

        uv run --no-project --with kokoro-onnx --with soundfile python video/narration.py
        uv run --with manim manim -qh --media_dir video/media video/quarantine.py Narrated
        uv run --no-project python video/mux.py narrated   # adds the voice at the caption times
    """

    SCRIPT = "narrated"

    def construct(self):
        r = demo.run()
        rule, repl = demo.RULE, demo.REPLACEMENT
        reports = [a["query"] for a in r["broken"]["affected"]]
        broken = {a["query"] for a in r["broken"]["affected"] if a["after"] != "PASS"}
        restored = {a["query"] for a in r["after"]["affected"] if a["after"] == "PASS"}
        n_tests = r["audit"]["tests"] - 1
        line = self.line

        # ---- 1. The rule ------------------------------------------------------------------------
        sql = label("WHERE LastName LIKE 'g%'", 40, mono=True).shift(UP * 0.6)
        sqlite = VGroup(label("SQLite", 28, BLUE_C), label("7 customers", 28)).arrange(DOWN, buff=0.2)
        duck = VGroup(label("DuckDB", 28, YELLOW), label("0 customers", 28, DIFF)).arrange(DOWN, buff=0.2)
        engines = VGroup(sqlite, duck).arrange(RIGHT, buff=3).next_to(sql, DOWN, buff=1)
        with line("q1"):
            self.play(Write(sql), run_time=1.6)
        with line("q2"):
            self.play(FadeIn(sqlite, shift=UP * 0.2))
            self.wait(1.2)
            self.play(FadeIn(duck, shift=UP * 0.2))
        fixed = label("WHERE LastName ILIKE 'g%'", 40, mono=True).move_to(sql)
        tag = label(rule, 24, TEAL, mono=True).next_to(fixed, UP, buff=0.35)
        with line("q3"):
            self.play(Circumscribe(sql, color=YELLOW))
            self.wait(1.5)
            self.play(Transform(sql, fixed), FadeIn(tag, shift=DOWN * 0.2), Transform(duck[1], label("7 customers", 28, SAME).move_to(duck[1])))

        # ---- 2. The proof -----------------------------------------------------------------------
        node = box(rule, TEAL, size=24).move_to(UP * 0.4)
        with line("p1"):
            self.play(FadeOut(engines), Transform(VGroup(sql, tag), node))
            self.remove(sql, tag)
            self.add(node)
        rule_node = node
        tests = VGroup(*[box(f"test #{i}", GREY_B, width=2.2) for i in range(n_tests)]).arrange(DOWN, buff=0.45).move_to(UP * 1.4).to_edge(LEFT, buff=1.1)
        test_marks = VGroup(*[mark(True).next_to(t, LEFT, buff=0.2) for t in tests])
        checks = VGroup(*[Line(t.get_right(), rule_node.get_left(), color=GREY_D, stroke_width=2) for t in tests])
        with line("p2"):
            self.play(LaggedStart(*[FadeIn(t, shift=RIGHT * 0.3) for t in tests], lag_ratio=0.3))
            self.play(LaggedStart(*[Create(c) for c in checks], lag_ratio=0.3), LaggedStart(*[FadeIn(m) for m in test_marks], lag_ratio=0.3))
        rep = VGroup(*[box(q, SAME, width=4.3, size=20) for q in reports]).arrange(DOWN, buff=0.45).move_to(RIGHT * 4.2 + UP * 0.25)
        used = VGroup(*[Line(rule_node.get_right(), b.get_left(), color=GREY_D, stroke_width=2) for b in rep])
        with line("p3"):
            self.play(LaggedStart(*[Create(u) for u in used], lag_ratio=0.2), LaggedStart(*[FadeIn(b, shift=LEFT * 0.3) for b in rep], lag_ratio=0.2), run_time=2)

        # ---- 3. The counterexample --------------------------------------------------------------
        ce = box("SELECT 'É' LIKE 'é'", GREY_B, size=22).next_to(tests, DOWN, buff=0.7).align_to(tests, LEFT)
        ce_line = Line(ce.get_right(), rule_node.get_left(), color=GREY_D, stroke_width=2)
        verdicts = VGroup(
            VGroup(label("SQLite", 22, BLUE_C), label("false", 22)).arrange(RIGHT, buff=0.15),
            VGroup(label("DuckDB ILIKE", 22, YELLOW), label("true", 22)).arrange(RIGHT, buff=0.15),
        ).arrange(DOWN, aligned_edge=LEFT, buff=0.12).next_to(ce, DOWN, buff=0.25).align_to(ce, LEFT)
        ce_mark = mark(False).next_to(ce, LEFT, buff=0.2)
        with line("c1"):
            self.play(FadeIn(ce, shift=RIGHT * 0.5), Create(ce_line))
        with line("c2"):
            self.play(FadeIn(verdicts[0]))
            self.wait(1.8)
            self.play(FadeIn(verdicts[1]))
        q_label = label("quarantined", 22, DIFF).next_to(rule_node, DOWN, buff=0.2)
        with line("c3"):
            self.play(FadeIn(ce_mark), Circumscribe(verdicts, color=DIFF))
            self.play(Indicate(rule_node, color=DIFF, scale_factor=1.15))
            self.play(rule_node[0].animate.set_color(DIFF), FadeIn(q_label))

        # ---- 4. The blast radius ----------------------------------------------------------------
        cypher = label("MATCH (:Rule {id: $rule})<-[:USED]-(c:Conversion)-[:CONVERTS]->(q:Query)", 20, GREY_B, mono=True).to_edge(DOWN, buff=1.6)
        with line("b1"):
            self.play(Write(cypher), run_time=2)
        with line("b2"):
            for _ in range(2):
                self.play(LaggedStart(*[ShowPassingFlash(u.copy().set_color(DIFF).set_stroke(width=6), time_width=0.5) for u in used], lag_ratio=0.15), run_time=1.4)
        with line("b3"):
            self.wait(1.2)
            self.play(LaggedStart(*[b[0].animate.set_color(DIFF) for b, q in zip(rep, reports) if q in broken], lag_ratio=0.3), run_time=1.5)

        # ---- 5. The replacement -----------------------------------------------------------------
        new_node = box(repl, TEAL, size=22).move_to(UP * 2.55)
        with line("r1"):
            self.play(FadeOut(cypher), FadeIn(new_node, shift=DOWN * 0.3))
        all_tests = [*tests, ce]
        new_checks = VGroup(*[Line(t.get_right(), new_node.get_left(), color=GREY_D, stroke_width=2) for t in all_tests])
        with line("r2"):
            self.play(*[Transform(old, new) for old, new in zip([*checks, ce_line], new_checks)], run_time=1.6)
        deprecated = label("deprecated", 22, GREY_B).move_to(q_label)
        dep = DashedLine(rule_node.get_top(), new_node.get_bottom(), color=GREY_B, dash_length=0.12)
        with line("r3"):
            self.play(Transform(ce_mark, mark(True).move_to(ce_mark)), Indicate(new_node, color=SAME))
            self.play(rule_node[0].animate.set_stroke(GREY_B, opacity=0.4), rule_node[1].animate.set_opacity(0.4), Transform(q_label, deprecated), Create(dep))

        # ---- 6. Restored ------------------------------------------------------------------------
        new_used = VGroup(*[Line(new_node.get_right(), b.get_left(), color=GREY_D, stroke_width=2) for b in rep])
        hist = VGroup(*[
            label("PASS → MISMATCH → PASS" if q in broken else "PASS → PASS", 16, GREY_B).next_to(b, DOWN, buff=0.08)
            for b, q in zip(rep, reports)
        ])
        with line("e1"):
            self.play(*[Transform(u, n) for u, n in zip(used, new_used)], run_time=1.2)
            self.play(LaggedStart(*[ShowPassingFlash(u.copy().set_color(SAME).set_stroke(width=6), time_width=0.5) for u in new_used], lag_ratio=0.15), run_time=1.4)
            self.play(LaggedStart(*[b[0].animate.set_color(SAME) for b, q in zip(rep, reports) if q in broken and q in restored], lag_ratio=0.25), FadeIn(hist))
        with line("e2"):
            self.play(Circumscribe(VGroup(tests, ce, rule_node, new_node, rep), color=TEAL, buff=0.25), run_time=2)

        end = VGroup(
            label("QueryMem on Relate", 44),
            label("Every rule links to the engine runs that prove it.", 28, GREY_B),
        ).arrange(DOWN, buff=0.35).shift(UP * 0.4)
        with line("end"):
            self.play(*[FadeOut(m) for m in self.mobjects if not isinstance(m, Text) or m.font_size != 24])
            self.play(FadeIn(end, shift=UP * 0.2))
        self.wait(1.5)
