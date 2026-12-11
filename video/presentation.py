"""The story part of the presentation video (plan: video/presentation.md; video/assemble.py adds the playground recording and the end card). Part 1 is fast kinetic type for people
who do not know SQL; Parts 2 and 3 slow into the graph story. Names and numbers come from the repo:
the Chinook reports, a real `querymem demo` run, and a playground screenshot.

    uv run --no-project --with kokoro-onnx --with soundfile python video/narration.py presentation
    uv run --with manim manim -qh --media_dir video/media video/presentation.py Presentation
    uv run --no-project python video/mux.py presentation
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from manim import (  # noqa: E402
    BLACK, BLUE_C, DOWN, GREEN, GREY_B, GREY_D, LEFT, ORIGIN, RED, RIGHT, TEAL, UP, WHITE, YELLOW,
    Create, DashedLine, Dot, FadeIn, FadeOut, Group, ImageMobject, Indicate, LaggedStart, Line, ValueTracker, always_redraw,
    RoundedRectangle, Scene, ShowPassingFlash, SurroundingRectangle, Text, Transform, VGroup, Write,
)
from quarantine import DIFF, SAME, SANS, Voiced, box, label, mark  # noqa: E402

from querymem_relate import demo, workload  # noqa: E402

HERE = Path(__file__).parent


def chinook_totals() -> dict:
    t = {"reports": 0, "wrong": 0, "failed": 0, "fixed": 0, "explained": 0, "broken": 0}
    for suffix in ("sqlite", "pg"):
        r = json.loads((workload.PACKAGE_ROOT / "workload" / "chinook" / f"report.{suffix}.json").read_text())["totals"]
        t["reports"] += sum(v for k, v in r.items() if k != "invalid_query")
        t["wrong"] += sum(v for k, v in r.items() if k.startswith("silent_drift"))
        t["failed"] += sum(v for k, v in r.items() if k.startswith("loud_failure"))
        t["fixed"] += sum(v for k, v in r.items() if "_fixed_" in k)
        t["explained"] += sum(v for k, v in r.items() if k.endswith("_explained"))
        t["broken"] += r["broken_by_querymem"]
    return t


def counter(start: int, size: int, color=WHITE):
    """A number that animates (Integer needs LaTeX; this is plain text). Returns (mobject, tracker)."""
    v = ValueTracker(start)
    return always_redraw(lambda: Text(f"{int(round(v.get_value())):,}", font=SANS, font_size=size, color=color, weight="BOLD")), v


# Node colours by label, the same pastels the web page uses.
KIND = {"Query": "#9aa8ff", "Conversion": "#f29bd0", "Rule": TEAL, "Test": BLUE_C, "Run": GREY_B}


def prop_text(s: str, color=GREY_B) -> Text:
    return Text(s, font="Menlo", font_size=15, color=color)


def gnode(kind: str, title: str, prop: str | None, color, width: float, ok: bool | None = None) -> VGroup:
    """A graph node as Relate stores it: its label, a name, and one property. [rect, label, title, prop]."""
    h = 0.98 if prop else 0.72
    rect = RoundedRectangle(corner_radius=0.1, width=width, height=h, color=color, stroke_width=2.5, fill_color=BLACK, fill_opacity=1)
    kind_t = Text(f":{kind}", font="Menlo", font_size=13, color=color).move_to(rect.get_corner(UP + LEFT) + RIGHT * 0.12 + DOWN * 0.15, aligned_edge=UP + LEFT)
    tcolor = WHITE if ok is None else (SAME if ok else DIFF)
    head = ("✓ " if ok else "✗ ") if ok is not None else ""
    title_t = Text(head + title, font="Menlo", font_size=17, color=tcolor)
    title_t.move_to(rect.get_center() + (DOWN * 0.05 if not prop else UP * 0.02))
    if title_t.width > width - 0.25:
        title_t.scale_to_fit_width(width - 0.25)
    prop_t = prop_text(prop or "").next_to(title_t, DOWN, buff=0.08) if prop else VGroup()
    # Text above its own card, so recolouring the card (which redraws it) never hides the text.
    for m in (kind_t, title_t, prop_t):
        m.set_z_index(1)
    return VGroup(rect, kind_t, title_t, prop_t)


def rel(a, b, name: str, above: bool = True) -> VGroup:
    """An edge with its relationship type written on it."""
    ln = Line(a, b, color=GREY_D, stroke_width=1.5)
    lbl = Text(name, font="Menlo", font_size=12, color=GREY_B).move_to(ln.get_center() + (UP if above else DOWN) * 0.16)
    return VGroup(ln, lbl)


def body(s: str, small: bool = False) -> Text:
    return Text(s, font="Menlo", font_size=15 if small else 22, color=WHITE)


def card(head: str, text: str, relate: str, color, width: float, small_body: bool = False) -> VGroup:
    """A plain-words card: what it is (head), what it holds (text), and its Relate label, small.
    [rect, head, text, relate]."""
    rect = RoundedRectangle(corner_radius=0.12, width=width, height=1.05, color=color, stroke_width=2.5, fill_color=BLACK, fill_opacity=1)
    head_t = Text(head, font=SANS, font_size=17, color=color).move_to(rect.get_top() + DOWN * 0.2)
    text_t = body(text, small_body).move_to(rect.get_center() + DOWN * 0.02)
    if text_t.width > width - 0.25:
        text_t.scale_to_fit_width(width - 0.25)
    rel_t = Text(relate, font="Menlo", font_size=11, color=GREY_D).move_to(rect.get_bottom() + UP * 0.16)
    if rel_t.width > width - 0.2:
        rel_t.scale_to_fit_width(width - 0.2)
    for m in (head_t, text_t, rel_t):
        m.set_z_index(1)
    return VGroup(rect, head_t, text_t, rel_t)


def arrow(a, b, color=GREY_B) -> Line:
    return Line(a, b, color=color, stroke_width=2, buff=0.08).add_tip(tip_length=0.15, tip_width=0.15)


def relate_facts() -> dict:
    """Facts about the real store for the narration: its size, node count, and how fast Relate answers
    the blast-radius traversal after the counterexample (median of 50 runs)."""
    import shutil
    import statistics
    import tempfile
    import time

    from querymem_relate import graph, memory

    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d) / "v.rl"
        shutil.copy(graph.DEFAULT_STORE, tmp)
        memory.add_counterexample(tmp, demo.RULE, demo.COUNTEREXAMPLE)
        memory.audit(tmp, demo.RULE)
        c = graph.connect(tmp, read_only=True)
        try:
            q = "MATCH (:Rule {id: $rule})<-[:USED]-(c:Conversion)-[:CONVERTS]->(q:Query) RETURN q.name, c.verdict"
            ms = []
            for _ in range(50):
                t0 = time.perf_counter()
                c.execute(q, {"rule": demo.RULE}).data()
                ms.append((time.perf_counter() - t0) * 1000)
            nodes = c.execute("MATCH (n) RETURN count(n) AS n").data()[0]["n"]
        finally:
            c.close()
    committed = graph.connect(graph.DEFAULT_STORE, read_only=True)
    try:
        n0 = committed.execute("MATCH (n) RETURN count(n) AS n").data()[0]["n"]
    finally:
        committed.close()
    return {"ms": statistics.median(ms), "nodes": n0, "kb": round(graph.DEFAULT_STORE.stat().st_size / 1024)}


CHAPTERS = {1: "The problem", 2: "Our solution", 3: "How it works", 4: "Results", 5: "Try it yourself"}


def chapter_pill(n: int) -> VGroup:
    """The section label in the top-left corner, so a reviewer always knows which part this is."""
    t = Text(f"{n}   {CHAPTERS[n]}", font=SANS, font_size=26, color=TEAL, weight="BOLD")
    box_ = RoundedRectangle(corner_radius=0.22, width=t.width + 0.6, height=t.height + 0.36, stroke_color=TEAL, stroke_width=1.5,
                            fill_color="#0b0b0e", fill_opacity=0.9)
    g = VGroup(box_, t.move_to(box_))
    g.set_z_index(5)
    return g.to_corner(UP + LEFT, buff=0.35)


class Chapters:
    """Mixin: show chapter n, replacing the previous label without taking any time."""

    chap = None

    def chapter(self, n: int) -> None:
        if self.chap is not None:
            self.remove(self.chap)
        self.chap = chapter_pill(n)
        self.add(self.chap)


class ChapterTry(Scene):
    """The label alone, transparent, laid over the playground recording by assemble.py."""

    def construct(self):
        self.add(chapter_pill(5))


def big(text: str, size: int = 72, color=WHITE) -> Text:
    return Text(text, font=SANS, font_size=size, color=color, weight="BOLD")


class Presentation(Chapters, Voiced):
    SCRIPT = "presentation"
    MAIN_ONLY = False

    def construct(self):
        t = chinook_totals()
        # The narration says these numbers out loud; refuse to render a video that disagrees with the repo.
        from narration import text
        assert f"{t['wrong']} of {t['reports']}" in text("presentation", "h6"), t
        assert t["broken"] == 0, t
        from querymem_relate.export import workloads
        # The held-out number is the first run on Spider train, before anything was learned from it.
        spider = next(w for w in workloads() if w["label"].startswith("Spider train") and w["first_run"])
        said = text("presentation", "t7")
        assert all(f"{spider[k]:,}" in said for k in ("queries", "fixed")) and f"{spider['wrong'] + spider['failed']:,}" in said, spider
        line = self.line

        # ---- Part 1: the problem, fast -----------------------------------------------------------
        self.chapter(1)
        with line("h1"):
            head = big("Every company runs on reports.", 56).shift(UP * 1.2)
            self.play(FadeIn(head, shift=UP * 0.2), run_time=0.5)
            words = VGroup(*[big(w, 64, c) for w, c in (("Sales.", BLUE_C), ("Customers.", TEAL), ("Revenue.", YELLOW))]).arrange(RIGHT, buff=0.7).shift(DOWN * 0.4)
            for w in words:
                self.play(FadeIn(w, scale=1.4), run_time=0.35)
                self.wait(0.1)
        with line("h2"):
            sheet = RoundedRectangle(corner_radius=0.2, width=6, height=3.2, color=GREY_B, stroke_width=2.5)
            title = label("Revenue by country", 30).next_to(sheet.get_top(), DOWN, buff=0.35)
            bars = VGroup(*[RoundedRectangle(corner_radius=0.05, width=0.6, height=h, color=TEAL, fill_opacity=0.8, stroke_width=0)
                            for h in (1.6, 1.2, 0.9, 0.7, 0.5)]).arrange(RIGHT, buff=0.3, aligned_edge=DOWN).move_to(sheet.get_bottom() + UP * 1.2)
            report = VGroup(sheet, title, bars)
            self.play(FadeOut(head), FadeOut(words), FadeIn(report, shift=UP * 0.3), run_time=0.6)
            sql = label("SELECT BillingCountry, SUM(Total)\nFROM Invoice\nGROUP BY BillingCountry", 24, mono=True).move_to(sheet)
            self.wait(0.6)
            self.play(report.animate.stretch(0.02, 0), run_time=0.3)
            flipped = RoundedRectangle(corner_radius=0.2, width=sql.width + 1, height=3.2, color=GREY_B, stroke_width=2.5).move_to(sheet)
            self.play(Transform(report, VGroup(flipped, sql)), run_time=0.4)
        with line("h3"):
            src = box("SQLite", BLUE_C, width=3, size=30).shift(LEFT * 4.5)
            dst = box("DuckDB", YELLOW, width=3, size=30).shift(RIGHT * 4.5)
            self.play(FadeOut(report, shift=LEFT * 2), FadeIn(src), FadeIn(dst), run_time=0.6)
            queries = VGroup(*[RoundedRectangle(corner_radius=0.05, width=0.5, height=0.32, color=GREY_B, stroke_width=2).move_to(src.get_right() + RIGHT * 0.4 + UP * (0.5 - i * 0.25)) for i in range(5)])
            count, count_v = counter(1, 60)
            count.add_updater(lambda m: m.next_to(VGroup(src, dst), DOWN, buff=1))
            agent = label("queries rewritten by an AI agent", 26, GREY_B).next_to(VGroup(src, dst), DOWN, buff=2)
            self.play(FadeIn(queries), FadeIn(count), FadeIn(agent), run_time=0.4)
            self.play(LaggedStart(*[q.animate.move_to(dst.get_left() + LEFT * 0.4 + UP * (0.5 - i * 0.25)) for i, q in enumerate(queries)], lag_ratio=0.2),
                      count_v.animate.set_value(1000), run_time=2.2)
        with line("h5"):
            q = label("WHERE LastName LIKE 'g%'", 44, mono=True).shift(UP * 1.4)
            a = VGroup(label("SQLite", 32, BLUE_C), big("7 customers", 44)).arrange(DOWN, buff=0.2)
            b = VGroup(label("DuckDB", 32, YELLOW), big("0 customers", 44, DIFF)).arrange(DOWN, buff=0.2)
            ab = VGroup(a, b).arrange(RIGHT, buff=2.5).shift(DOWN * 0.5)
            self.play(*[FadeOut(m) for m in (src, dst, queries, count, agent)], Write(q), run_time=0.6)
            self.play(FadeIn(a, shift=UP * 0.2), run_time=0.4)
            self.play(FadeIn(b, shift=UP * 0.2), run_time=0.4)
            self.play(Create(SurroundingRectangle(b[1], color=DIFF, buff=0.15)), run_time=0.5)
        with line("h6"):
            self.play(*[FadeOut(m) for m in list(self.mobjects) if m not in (self.subtitle_mobs())], run_time=0.3)
            dots = VGroup(*[Dot(radius=0.16, color=GREY_D) for _ in range(t["reports"])]).arrange_in_grid(rows=5, buff=0.32).shift(UP * 0.6)
            self.play(LaggedStart(*[FadeIn(d, scale=0.5) for d in dots], lag_ratio=0.02), run_time=1.2)
            wrong = [dots[i] for i in (2, 7, 11, 16, 20, 23, 29, 33, 38, 41, 47, 52, 58)][: t["wrong"]]
            self.play(LaggedStart(*[d.animate.set_color(DIFF).scale(1.25) for d in wrong], lag_ratio=0.12), run_time=1.6)
            note = label(f"{t['wrong']} of {t['reports']} reports: wrong rows, no error", 30, GREY_B).next_to(dots, DOWN, buff=0.5)
            self.play(FadeIn(note))
        with line("h7"):
            self.play(FadeOut(dots), FadeOut(note), run_time=0.3)
            qmark = big("?", 160, TEAL)
            self.play(FadeIn(qmark, scale=0.6), run_time=0.5)

        # ---- Part 2: one rule, its proof, and the reports that used it --------------------------
        # Plain words on every card; the Relate label sits small underneath for readers who want it.
        g = relate_facts()
        r = demo.run()
        rule, repl = demo.RULE, demo.REPLACEMENT
        affected = [a["query"] for a in r["broken"]["affected"]]
        broken = {a["query"] for a in r["broken"]["affected"] if a["after"] != "PASS"}
        n_tests = r["audit"]["tests"] - 1
        words = {3: "three", 4: "four"}
        assert g["ms"] < 1.0 and f"all {words[len(affected)]}" in text("presentation", "r6"), g
        assert f"{words[len(affected)].capitalize()} reports" in text("presentation", "r4")
        assert words[len(broken)].capitalize() in text("presentation", "r7")

        self.chapter(2)
        with line("r1"):
            file = VGroup(RoundedRectangle(corner_radius=0.15, width=4.0, height=3.6, color=TEAL, stroke_width=3),
                          label("querymem.rl", 30, TEAL, mono=True))
            facts = VGroup(*[label(s, 22, GREY_B) for s in ("Relate graph database", "embedded, one file", f"{g['kb']} KB · {g['nodes']} nodes", "no server")]).arrange(DOWN, buff=0.18)
            file[1].move_to(file[0].get_top() + DOWN * 0.7)
            facts.move_to(file[0].get_center() + DOWN * 0.4)
            self.play(FadeOut(qmark), Create(file[0]), Write(file[1]), run_time=0.9)
            self.play(LaggedStart(*[FadeIn(f, shift=UP * 0.1) for f in facts], lag_ratio=0.3), run_time=1.6)
        tag = label("inside querymem.rl", 18, TEAL, mono=True).to_corner(UP + LEFT, buff=0.35).shift(RIGHT * 3.6 + DOWN * 0.08)

        XP, XU, XQ = -4.7, 0.0, 4.7  # proof, rule, reports
        rule_c = card("rule", "LIKE  →  ILIKE", f":Rule {rule}", TEAL, 3.2).move_to(RIGHT * XU + UP * 0.4)
        with line("r2"):
            self.play(Transform(VGroup(file, facts), tag), run_time=0.8)
            self.play(FadeIn(rule_c, scale=0.9), run_time=0.8)
        ys = [1.9 - i * 1.25 for i in range(n_tests + 1)]
        proofs = [card("proof", "✓ SQLite   ✓ DuckDB", f":Test #{i + 1}, 2 :Run", BLUE_C, 3.1, small_body=True).move_to(RIGHT * XP + UP * ys[i]) for i in range(n_tests)]
        p_arrows = [arrow(p_[0].get_right(), rule_c[0].get_left()) for p_ in proofs]
        proof_head = label("tested on both databases", 18, BLUE_C).next_to(VGroup(*proofs), UP, buff=0.25)
        self.chapter(3)
        with line("r3"):
            self.play(LaggedStart(*[FadeIn(p_, shift=RIGHT * 0.3) for p_ in proofs], lag_ratio=0.4), FadeIn(proof_head), run_time=1.4)
            self.play(*[Create(a) for a in p_arrows], run_time=0.7)
            self.play(Indicate(rule_c[0], color=SAME, scale_factor=1.05), run_time=0.6)
        qys = [1.9 - i * 1.25 for i in range(len(affected))]
        reports = [card("report", q, ":Query", KIND["Query"], 3.4, small_body=True).move_to(RIGHT * XQ + UP * qys[i]) for i, q in enumerate(affected)]
        q_arrows = [arrow(q_[0].get_left(), rule_c[0].get_right()) for q_ in reports]
        used_lbl = label("each records the rule it used  (:USED)", 18, KIND["Query"]).next_to(VGroup(*reports), UP, buff=0.25)
        with line("r4"):
            self.play(LaggedStart(*[FadeIn(q_, shift=LEFT * 0.3) for q_ in reports], lag_ratio=0.3), run_time=1.4)
            self.play(LaggedStart(*[Create(a) for a in q_arrows], lag_ratio=0.2), FadeIn(used_lbl), run_time=1.0)
        bad = card("new proof", "'É' LIKE 'é'", "SQLite false · DuckDB true", DIFF, 3.1, small_body=True).move_to(RIGHT * XP + UP * ys[n_tests])
        bad_arrow = arrow(bad[0].get_right(), rule_c[0].get_left(), DIFF)
        with line("r5"):
            self.play(FadeIn(bad, shift=RIGHT * 0.3), Create(bad_arrow), run_time=0.9)
            self.play(Indicate(rule_c, color=DIFF, scale_factor=1.08), run_time=0.6)
            out = label("out of use", 20, DIFF).next_to(rule_c, DOWN, buff=0.15)
            self.play(rule_c[0].animate.set_stroke(color=DIFF), FadeIn(out), run_time=0.6)

        cypher = label("MATCH (:Rule {id: 'R-LIKE-ILIKE'})<-[:USED]-(c:Conversion)-[:CONVERTS]->(q:Query)", 13, GREY_B, mono=True).to_edge(UP, buff=0.32).to_edge(RIGHT, buff=0.4)
        timing = label(f"one graph query · {len(affected)} reports · {g['ms']:.2f} ms on Relate", 18, TEAL).next_to(cypher, DOWN, buff=0.12)
        with line("r6"):
            self.play(FadeIn(cypher), run_time=0.6)
            self.play(LaggedStart(*[ShowPassingFlash(a.copy().set_color(YELLOW).set_stroke(width=7), time_width=0.7) for a in reversed(q_arrows)], lag_ratio=0.15), run_time=1.4)
            self.play(*[q_[0].animate.set_stroke(color=YELLOW) for q_ in reports], FadeIn(timing, shift=UP * 0.1), run_time=0.6)
        with line("r7"):
            self.play(FadeOut(cypher), FadeOut(timing), run_time=0.3)
            heads = {q: Text("✗ wrong rows" if q in broken else "✓ same rows", font=SANS, font_size=17, color=DIFF if q in broken else SAME).set_z_index(1).move_to(q_[1])
                     for q, q_ in zip(affected, reports)}
            self.play(LaggedStart(*[q_[0].animate.set_stroke(color=DIFF if q in broken else SAME) for q, q_ in zip(affected, reports)], lag_ratio=0.25),
                      *[Transform(q_[1], heads[q]) for q, q_ in zip(affected, reports)], run_time=1.4)
            hist = label("old answers kept  (:REVISES)", 18, KIND["Query"]).next_to(VGroup(*reports), UP, buff=0.25)
            self.play(Transform(used_lbl, hist), run_time=0.5)
        new_rule = card("replacement rule", "fold A-Z, then LIKE", f":Rule {repl}", TEAL, 3.2).move_to(RIGHT * XU + DOWN * 1.5)
        with line("r8"):
            self.play(FadeIn(new_rule, shift=UP * 0.3), run_time=0.8)
            self.play(*[Transform(a, arrow(p_[0].get_right(), new_rule[0].get_left())) for a, p_ in zip([*p_arrows, bad_arrow], [*proofs, bad])], run_time=0.9)
            self.play(Transform(bad[2], body("✓ SQLite   ✓ DuckDB", True).set_z_index(1).move_to(bad[2])), bad[0].animate.set_stroke(color=BLUE_C),
                      bad[1].animate.set_color(BLUE_C), Transform(bad[3], Text(f":Test #{n_tests + 1}, 2 :Run", font="Menlo", font_size=11, color=GREY_D).set_z_index(1).move_to(bad[3])),
                      run_time=0.6)
            self.play(rule_c.animate.set_opacity(0.3), out.animate.set_opacity(0.3),
                      *[Transform(a, arrow(q_[0].get_left(), new_rule[0].get_right())) for a, q_ in zip(q_arrows, reports)], run_time=0.9)
            self.play(*[q_[0].animate.set_stroke(color=SAME) for q_ in reports],
                      *[Transform(q_[1], Text("✓ same rows", font=SANS, font_size=17, color=SAME).set_z_index(1).move_to(q_[1])) for q_ in reports], run_time=0.8)
        with line("t7"):
            self.chapter(4)
            self.play(*[FadeOut(m) for m in list(self.mobjects) if m not in self.subtitle_mobs()], run_time=0.4)
            trackers, cols = [], []
            for i, (c, lbl) in enumerate(((SAME, "fixed"), (TEAL, "explained"), (WHITE, "broken"))):
                n, v = counter(0, 96, c)
                x = (i - 1) * 4.2
                n.add_updater(lambda m, x=x: m.move_to(RIGHT * x + UP * 1.1))
                trackers.append(v)
                cols.append(VGroup(n, label(lbl, 28, GREY_B).move_to(RIGHT * x + DOWN * 0.1)))
            nums = VGroup(*cols)
            of = label(f"of {spider['wrong'] + spider['failed']:,} that plain transpile gets wrong, in {spider['queries']:,} held-out Spider queries",
                       26, GREY_B).next_to(nums, DOWN, buff=0.6)
            held = label(f"Chinook: {t['reports']} reports · {t['fixed']} fixed · {t['broken']} broken", 26, GREY_B).next_to(of, DOWN, buff=0.4)
            self.play(FadeIn(nums), FadeIn(of), run_time=0.4)
            self.play(*[v.animate.set_value(spider[k]) for v, k in zip(trackers, ("fixed", "explained", "broken"))], run_time=1.6)
            self.play(FadeIn(held, shift=UP * 0.15), run_time=0.5)

        if self.MAIN_ONLY:
            return  # assemble.py splices in the live playground recording, then EndCard

        # ---- Part 3: try it -----------------------------------------------------------------------
        with line("c1"):
            self.play(FadeOut(nums), FadeOut(of), FadeOut(held), run_time=0.3)
            shot = ImageMobject(str(HERE / "assets" / "playground.png"))
            shot.height = 5.5
            shot.move_to(UP * 0.75)
            frame = SurroundingRectangle(shot, color=GREY_B, buff=0.05, stroke_width=2)
            self.play(FadeIn(shot, scale=0.9), Create(frame), run_time=0.8)
            self.play(Group(shot, frame).animate.scale(1.04), run_time=1.8)
        with line("c2"):
            self.play(FadeOut(shot), FadeOut(frame), run_time=0.4)
            end = VGroup(big("QueryMem on Relate", 64), label("Memory your agent can check.", 32, GREY_B),
                         label("github.com/XuechunHHH/querymem-relate", 24, TEAL, mono=True)).arrange(DOWN, buff=0.35).shift(UP * 0.4)
            self.play(FadeIn(end, shift=UP * 0.2), run_time=0.6)
        self.wait(1.5)

    def subtitle_mobs(self) -> list:
        """The caption on screen, which a wipe of the scene keeps."""
        return [self.subtitle] + ([self.chap] if self.chap is not None else [])


class PresentationMain(Presentation):
    """Parts 1 and 2; video/assemble.py adds the playground recording and EndCard."""
    SRT = "presentation-main"
    MAIN_ONLY = True


class EndCard(Chapters, Voiced):
    SCRIPT = "presentation"
    SRT = "presentation-end"

    def construct(self):
        self.chapter(5)
        with self.line("p5"):
            title = big("It isn't a mock-up.", 48).to_edge(UP, buff=0.75).shift(RIGHT * 0.9)
            self.play(FadeIn(title, shift=UP * 0.2), run_time=0.6)
            web = card("playground", "in your browser", "play.html", BLUE_C, 3.2).move_to(LEFT * 4.6 + UP * 0.95)
            cli = card("command line", "querymem audit", "uv run querymem", BLUE_C, 3.2).move_to(LEFT * 4.6 + DOWN * 0.65)
            same = card("same graph functions", "counterexample · audit", "querymem_relate.graph", TEAL, 3.6).move_to(UP * 0.15)
            rel_c = card("Relate", "WASM · one file", "@relate/relate-wasm · relate-db", KIND["Query"], 3.2).move_to(RIGHT * 4.6 + UP * 0.15)
            a1, a2 = arrow(web[0].get_right(), same[0].get_left()), arrow(cli[0].get_right(), same[0].get_left())
            a3 = arrow(same[0].get_right(), rel_c[0].get_left())
            self.play(LaggedStart(FadeIn(web, shift=RIGHT * 0.3), FadeIn(cli, shift=RIGHT * 0.3), lag_ratio=0.3), run_time=1.0)
            self.play(Create(a1), Create(a2), FadeIn(same, scale=0.9), run_time=1.0)
            self.play(Create(a3), FadeIn(rel_c, shift=LEFT * 0.3), run_time=0.9)
            check = label("✓  a test checks both give the same result", 26, SAME).next_to(VGroup(cli, same, rel_c), DOWN, buff=0.4)
            self.play(FadeIn(check, shift=UP * 0.15), run_time=0.6)
        with self.line("c2"):
            self.play(*[FadeOut(m) for m in (title, web, cli, same, rel_c, a1, a2, a3, check, self.chap)], run_time=0.4)
            end = VGroup(big("QueryMem on Relate", 64), label("Memory your agent can check.", 32, GREY_B),
                         label("xuechunhhh.github.io/querymem-relate", 24, TEAL, mono=True)).arrange(DOWN, buff=0.35).shift(UP * 0.4)
            self.play(FadeIn(end, shift=UP * 0.2), run_time=0.6)
        self.wait(1.5)
