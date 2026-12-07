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
    RoundedRectangle, ShowPassingFlash, SurroundingRectangle, Text, Transform, VGroup, Write,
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


def big(text: str, size: int = 72, color=WHITE) -> Text:
    return Text(text, font=SANS, font_size=size, color=color, weight="BOLD")


class Presentation(Voiced):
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
        with line("h1"):
            head = big("Every company runs on reports.", 56).shift(UP * 1.2)
            self.play(FadeIn(head, shift=UP * 0.2), run_time=0.5)
            words = VGroup(*[big(w, 64, c) for w, c in (("Sales.", BLUE_C), ("Customers.", TEAL), ("Revenue.", YELLOW))]).arrange(RIGHT, buff=0.7).shift(DOWN * 0.4)
            for w in words:
                self.play(FadeIn(w, scale=1.4), run_time=0.35)
                self.wait(0.1)
        with line("h2"):
            card = RoundedRectangle(corner_radius=0.2, width=6, height=3.2, color=GREY_B, stroke_width=2.5)
            title = label("Revenue by country", 30).next_to(card.get_top(), DOWN, buff=0.35)
            bars = VGroup(*[RoundedRectangle(corner_radius=0.05, width=0.6, height=h, color=TEAL, fill_opacity=0.8, stroke_width=0)
                            for h in (1.6, 1.2, 0.9, 0.7, 0.5)]).arrange(RIGHT, buff=0.3, aligned_edge=DOWN).move_to(card.get_bottom() + UP * 1.2)
            report = VGroup(card, title, bars)
            self.play(FadeOut(head), FadeOut(words), FadeIn(report, shift=UP * 0.3), run_time=0.6)
            sql = label("SELECT BillingCountry, SUM(Total)\nFROM Invoice\nGROUP BY BillingCountry", 24, mono=True).move_to(card)
            self.wait(0.6)
            self.play(report.animate.stretch(0.02, 0), run_time=0.3)
            flipped = RoundedRectangle(corner_radius=0.2, width=sql.width + 1, height=3.2, color=GREY_B, stroke_width=2.5).move_to(card)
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

        # ---- Part 2: one real report, followed through the Relate graph --------------------------
        g = relate_facts()
        r = demo.run()
        rule, repl = demo.RULE, demo.REPLACEMENT
        affected = r["broken"]["affected"]
        main_q = "customers_last_name_g"
        others = [a["query"] for a in affected if a["query"] != main_q]
        broken = {a["query"] for a in affected if a["after"] != "PASS"}
        n_tests = r["audit"]["tests"] - 1
        assert g["ms"] < 1.0 and f"{len(affected)} reports" in text("presentation", "r6").lower().replace("four", "4"), g

        with line("r1"):
            file = VGroup(RoundedRectangle(corner_radius=0.15, width=4.0, height=3.6, color=TEAL, stroke_width=3),
                          label("querymem.rl", 30, TEAL, mono=True))
            facts = VGroup(*[label(s, 22, GREY_B) for s in ("Relate graph database", "embedded, one file", f"{g['kb']} KB · {g['nodes']} nodes", "no server")]).arrange(DOWN, buff=0.18)
            file[1].move_to(file[0].get_top() + DOWN * 0.7)
            facts.move_to(file[0].get_center() + DOWN * 0.4)
            self.play(FadeOut(qmark), Create(file[0]), Write(file[1]), run_time=0.9)
            self.play(LaggedStart(*[FadeIn(f, shift=UP * 0.1) for f in facts], lag_ratio=0.3), run_time=1.6)
        tag = label("inside querymem.rl", 18, TEAL, mono=True).to_corner(UP + LEFT, buff=0.35)

        Y = 1.15
        XR, XT, XU, XC, XQ = -6.45, -4.85, -1.85, 1.45, 4.95  # Run, Test, Rule, Conversion, Query columns
        query = gnode("Query", main_q, "LIKE 'g%'", KIND["Query"], 3.3).move_to(RIGHT * XQ + UP * Y)
        conv = gnode("Conversion", "conversion", "verdict: PASS", KIND["Conversion"], 2.2).move_to(RIGHT * XC + UP * Y)
        rule_n = gnode("Rule", rule, "status: trusted", KIND["Rule"], 2.5).move_to(RIGHT * XU + UP * Y)
        with line("r2"):
            self.play(Transform(VGroup(file, facts), tag), run_time=0.8)
            self.play(FadeIn(query, shift=LEFT * 0.3), run_time=0.8)
        converts = rel(conv[0].get_right(), query[0].get_left(), ":CONVERTS")
        used = rel(conv[0].get_left(), rule_n[0].get_right(), ":USED")
        with line("r3"):
            self.play(FadeIn(conv, shift=LEFT * 0.3), Create(converts[0]), FadeIn(converts[1]), run_time=0.9)
            self.wait(0.8)
            self.play(FadeIn(rule_n, shift=LEFT * 0.3), Create(used[0]), FadeIn(used[1]), run_time=0.9)
            fix = label("LIKE  →  ILIKE", 20, TEAL, mono=True).next_to(rule_n, DOWN, buff=0.15)
            self.play(Write(fix), run_time=0.6)
        tests = [gnode("Test", f"test #{i}", None, KIND["Test"], 1.8).move_to(RIGHT * XT + UP * (Y + 0.75 - i * 1.5)) for i in range(n_tests)]
        runs = [gnode("Run", "", None, KIND["Run"], 0.9, ok=True).move_to(RIGHT * XR + t_.get_center()[1] * UP) for t_ in tests]
        checks = [rel(t_[0].get_right(), rule_n[0].get_left(), ":CHECKS") for t_ in tests]
        ofs = [rel(rn[0].get_right(), t_[0].get_left(), ":OF", above=False) for rn, t_ in zip(runs, tests)]
        with line("r4"):
            self.play(LaggedStart(*[FadeIn(x) for x in tests], lag_ratio=0.3), LaggedStart(*[Create(c[0]) for c in checks], lag_ratio=0.3),
                      LaggedStart(*[FadeIn(c[1]) for c in checks], lag_ratio=0.3), run_time=1.4)
            self.play(LaggedStart(*[FadeIn(x) for x in runs], lag_ratio=0.3), LaggedStart(*[Create(o[0]) for o in ofs], lag_ratio=0.3),
                      LaggedStart(*[FadeIn(o[1]) for o in ofs], lag_ratio=0.3), run_time=1.4)
            sides = label("SQLite vs DuckDB", 14, GREY_B).next_to(VGroup(*runs), UP, buff=0.15).align_to(runs[0], LEFT)
            self.play(FadeIn(sides), run_time=0.4)
        ce = gnode("Test", "'É' LIKE 'é'", None, KIND["Test"], 1.8).move_to(RIGHT * XT + UP * (Y + 0.75 - n_tests * 1.5))
        ce_run = gnode("Run", "", None, KIND["Run"], 0.9, ok=False).move_to(RIGHT * XR + ce.get_center()[1] * UP)
        ce_check = rel(ce[0].get_right(), rule_n[0].get_left(), ":CHECKS")
        ce_of = rel(ce_run[0].get_right(), ce[0].get_left(), ":OF", above=False)
        with line("r5"):
            self.play(FadeIn(ce, shift=RIGHT * 0.3), Create(ce_check[0]), FadeIn(ce_check[1]), run_time=0.8)
            self.play(FadeIn(ce_run), Create(ce_of[0]), FadeIn(ce_of[1]), run_time=0.7)
            self.play(Indicate(rule_n, color=DIFF, scale_factor=1.1), run_time=0.6)
            self.play(rule_n[0].animate.set_stroke(color=DIFF), Transform(rule_n[3], prop_text("status: quarantined", DIFF).set_z_index(1).move_to(rule_n[3])), run_time=0.6)

        cypher = VGroup(label("MATCH (:Rule {id: 'R-LIKE-ILIKE'})<-[:USED]-(c:Conversion)", 18, WHITE, mono=True),
                        label("      -[:CONVERTS]->(q:Query) RETURN q.name, c.verdict", 18, WHITE, mono=True)).arrange(DOWN, aligned_edge=LEFT, buff=0.08)
        cypher.to_edge(UP, buff=0.3).shift(RIGHT * 1.2)
        rows = []
        for i, q in enumerate(others):
            yy = Y - 1.05 - i * 0.85
            c_ = gnode("Conversion", "conversion", None, KIND["Conversion"], 2.2).move_to(RIGHT * XC + UP * yy)
            q_ = gnode("Query", q, None, KIND["Query"], 3.3).move_to(RIGHT * XQ + UP * yy)
            rows.append((q, c_, q_, Line(c_[0].get_right(), q_[0].get_left(), color=GREY_D, stroke_width=1.5),
                         Line(c_[0].get_left(), rule_n[0].get_right(), color=GREY_D, stroke_width=1.5)))
        timing = label(f"{len(affected)} rows · {g['ms']:.2f} ms on Relate", 18, TEAL, mono=True).next_to(cypher, DOWN, buff=0.12, aligned_edge=LEFT)
        with line("r6"):
            self.play(FadeOut(fix), Write(cypher), run_time=1.6)
            self.play(*[FadeIn(VGroup(c_, q_)) for _, c_, q_, _, _ in rows], *[Create(a) for *_, a, b in rows], *[Create(b) for *_, a, b in rows], run_time=1)
            paths = [used[0], *[b for *_, b in rows], converts[0], *[a for *_, a, _ in rows]]
            self.play(LaggedStart(*[ShowPassingFlash(x.copy().set_color(YELLOW).set_stroke(width=6), time_width=0.6) for x in paths], lag_ratio=0.08), run_time=1.6)
            self.play(FadeIn(timing, shift=UP * 0.1), run_time=0.4)
        new_conv = gnode("Conversion", "conversion", "verdict: MISMATCH", KIND["Conversion"], 2.2).move_to(conv)
        new_conv[0].set_stroke(color=DIFF)
        back = UP * 0.32 + RIGHT * 0.32
        revises = label(":REVISES", 13, GREY_B, mono=True).next_to(conv, UP, buff=0.02).shift(back + RIGHT * 0.4)
        with line("r7"):
            self.play(FadeOut(cypher), FadeOut(timing), run_time=0.4)
            for m in conv[1:]:
                m.set_z_index(-1)  # behind the new card in front
            conv[0].set_z_index(-2)
            self.play(conv.animate.shift(back).set_opacity(0.35), run_time=0.5)
            self.play(FadeIn(new_conv, scale=0.9), FadeIn(revises), run_time=0.7)
            self.play(LaggedStart(*[c_[0].animate.set_stroke(color=DIFF) for q, c_, *_ in rows if q in broken], lag_ratio=0.3),
                      query[0].animate.set_stroke(color=DIFF), *[q_[0].animate.set_stroke(color=DIFF) for q, c_, q_, *_ in rows if q in broken], run_time=1.4)
        new_rule = gnode("Rule", repl, "status: trusted", KIND["Rule"], 2.9).move_to(RIGHT * XU + DOWN * 1.55)
        dep = DashedLine(rule_n[0].get_bottom() + DOWN * 0.45, new_rule[0].get_top(), color=GREY_B, dash_length=0.1)
        dep_lbl = label(":DEPRECATED_BY", 14, GREY_B, mono=True).next_to(dep, RIGHT, buff=0.1)
        with line("r8"):
            self.play(FadeIn(new_rule, shift=UP * 0.3), Create(dep), FadeIn(dep_lbl), run_time=0.9)
            new_checks = [Line(x[0].get_right(), new_rule[0].get_left(), color=GREY_D, stroke_width=1.5) for x in [*tests, ce]]
            self.play(*[Transform(c[0], n) for c, n in zip([*checks, ce_check], new_checks)], *[FadeOut(c[1]) for c in [*checks, ce_check]], run_time=1)
            self.play(Transform(ce_run, gnode("Run", "", None, KIND["Run"], 0.9, ok=True).move_to(ce_run)), run_time=0.5)
            self.play(rule_n[0].animate.set_stroke(opacity=0.35), *[m.animate.set_opacity(0.35) for m in rule_n[1:]], run_time=0.4)
            new_used = [Line(x[0].get_left(), new_rule[0].get_right(), color=GREY_D, stroke_width=1.5) for x in [new_conv, *[c_ for _, c_, *_ in rows]]]
            self.play(*[Transform(u, n) for u, n in zip([used[0], *[b for *_, b in rows]], new_used)], FadeOut(used[1]), run_time=0.8)
            pass_conv = gnode("Conversion", "conversion", "verdict: PASS", KIND["Conversion"], 2.2).move_to(new_conv)
            for m in new_conv[1:]:
                m.set_z_index(-1)
            new_conv[0].set_z_index(-2)
            self.play(conv.animate.shift(back).set_opacity(0.15), new_conv.animate.shift(back).set_opacity(0.35), revises.animate.shift(back), run_time=0.5)
            self.play(FadeIn(pass_conv, scale=0.9), query[0].animate.set_stroke(color=KIND["Query"]),
                      *[c_[0].animate.set_stroke(color=KIND["Conversion"]) for q, c_, *_ in rows], *[q_[0].animate.set_stroke(color=KIND["Query"]) for q, c_, q_, *_ in rows],
                      run_time=1)
        with line("t7"):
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
        return [self.subtitle]


class PresentationMain(Presentation):
    """Parts 1 and 2; video/assemble.py adds the playground recording and EndCard."""
    SRT = "presentation-main"
    MAIN_ONLY = True


class EndCard(Voiced):
    SCRIPT = "presentation"
    SRT = "presentation-end"

    def construct(self):
        with self.line("c2"):
            end = VGroup(big("QueryMem on Relate", 64), label("Memory your agent can check.", 32, GREY_B),
                         label("xuechunhhh.github.io/querymem-relate", 24, TEAL, mono=True)).arrange(DOWN, buff=0.35).shift(UP * 0.4)
            self.play(FadeIn(end, shift=UP * 0.2), run_time=0.6)
        self.wait(1.5)
