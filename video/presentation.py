"""The ~90 s presentation cut (plan: video/presentation.md). Part 1 is fast kinetic type for people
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
    BLUE_C, DOWN, GREEN, GREY_B, GREY_D, LEFT, ORIGIN, RED, RIGHT, TEAL, UP, WHITE, YELLOW,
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


def big(text: str, size: int = 72, color=WHITE) -> Text:
    return Text(text, font=SANS, font_size=size, color=color, weight="BOLD")


class Presentation(Voiced):
    SCRIPT = "presentation"

    def construct(self):
        t = chinook_totals()
        # The narration says these numbers out loud; refuse to render a video that disagrees with the repo.
        from narration import text
        assert f"{t['wrong']} of {t['reports']}" in text("presentation", "h6"), t
        assert f"{t['fixed']} fixed, {t['explained']} explained" in text("presentation", "t7"), t
        assert t["broken"] == 0, t
        line = self.line

        # ---- Part 1: the problem, fast -----------------------------------------------------------
        with line("h1"):
            head = big("Every company runs on reports.", 56).shift(UP * 1.2)
            self.play(FadeIn(head, shift=UP * 0.2), run_time=0.5)
            words = VGroup(*[big(w, 64, c) for w, c in (("Sales.", BLUE_C), ("Customers.", TEAL), ("Revenue.", YELLOW))]).arrange(RIGHT, buff=0.7).shift(DOWN * 0.4)
            for w in words:
                self.play(FadeIn(w, scale=1.4), run_time=0.35)
                self.wait(0.25)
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
        with line("h4"):
            self.play(*[FadeOut(m) for m in (src, dst, queries, count, agent)], run_time=0.2)
            catch = big("Here's the catch.", 80)
            self.play(FadeIn(catch, scale=1.2), run_time=0.3)
        with line("h5"):
            q = label("WHERE LastName LIKE 'g%'", 44, mono=True).shift(UP * 1.4)
            a = VGroup(label("SQLite", 32, BLUE_C), big("7 customers", 44)).arrange(DOWN, buff=0.2)
            b = VGroup(label("DuckDB", 32, YELLOW), big("0 customers", 44, DIFF)).arrange(DOWN, buff=0.2)
            ab = VGroup(a, b).arrange(RIGHT, buff=2.5).shift(DOWN * 0.5)
            self.play(FadeOut(catch), Write(q), run_time=0.6)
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

        # ---- Part 2: QueryMem, at 3Blue1Brown pace ------------------------------------------------
        r = demo.run()
        rule, repl = demo.RULE, demo.REPLACEMENT
        reports = [x["query"] for x in r["broken"]["affected"]]
        broken = {x["query"] for x in r["broken"]["affected"] if x["after"] != "PASS"}
        n_tests = r["audit"]["tests"] - 1
        with line("t1"):
            name = VGroup(big("QueryMem", 80, TEAL), label("memory for coding agents, stored as a graph in Relate", 30, GREY_B)).arrange(DOWN, buff=0.35)
            self.play(Transform(qmark, name[0]), FadeIn(name[1]), run_time=0.8)
            self.wait(1.4)
            node = box(rule, TEAL, size=24).move_to(UP * 0.4)
            self.play(Transform(qmark, node), FadeOut(name[1]), run_time=0.8)
            self.remove(qmark)
            self.add(node)
        tests = VGroup(*[box(f"test #{i}", GREY_B, width=2.2) for i in range(n_tests)]).arrange(DOWN, buff=0.45).move_to(UP * 1.4).to_edge(LEFT, buff=1.1)
        marks = VGroup(*[mark(True).next_to(x, LEFT, buff=0.2) for x in tests])
        checks = VGroup(*[Line(x.get_right(), node.get_left(), color=GREY_D, stroke_width=2) for x in tests])
        engines_tag = label("each test runs on SQLite and DuckDB", 22, GREY_B).next_to(tests, UP, buff=0.3).align_to(tests, LEFT)
        with line("t2"):
            fix = label("LIKE  →  ILIKE", 26, TEAL, mono=True).next_to(node, UP, buff=0.3)
            self.play(FadeIn(fix, shift=DOWN * 0.2))
            self.wait(1.5)
            self.play(LaggedStart(*[FadeIn(x, shift=RIGHT * 0.3) for x in tests], lag_ratio=0.3), FadeIn(engines_tag))
            self.play(LaggedStart(*[Create(c) for c in checks], lag_ratio=0.3), LaggedStart(*[FadeIn(m) for m in marks], lag_ratio=0.3))
        rep = VGroup(*[box(q, SAME, width=4.3, size=20) for q in reports]).arrange(DOWN, buff=0.45).move_to(RIGHT * 4.2 + UP * 0.25)
        used = VGroup(*[Line(node.get_right(), b.get_left(), color=GREY_D, stroke_width=2) for b in rep])
        with line("t3"):
            self.play(LaggedStart(*[Create(u) for u in used], lag_ratio=0.2), LaggedStart(*[FadeIn(b, shift=LEFT * 0.3) for b in rep], lag_ratio=0.2), run_time=1.6)
        ce = box("SELECT 'É' LIKE 'é'", GREY_B, size=22).next_to(tests, DOWN, buff=0.7).align_to(tests, LEFT)
        ce_line = Line(ce.get_right(), node.get_left(), color=GREY_D, stroke_width=2)
        ce_mark = mark(False).next_to(ce, LEFT, buff=0.2)
        q_label = label("quarantined", 22, DIFF).next_to(node, DOWN, buff=0.2)
        with line("t4"):
            self.play(FadeIn(ce, shift=RIGHT * 0.5), Create(ce_line), FadeOut(fix))
            self.play(FadeIn(ce_mark), Indicate(node, color=DIFF, scale_factor=1.15))
            self.play(node[0].animate.set_color(DIFF), FadeIn(q_label))
        cypher = label("MATCH (:Rule {id: $rule})<-[:USED]-(c:Conversion)-[:CONVERTS]->(q:Query)", 20, GREY_B, mono=True).to_edge(DOWN, buff=1.6)
        with line("t5"):
            self.play(Write(cypher), run_time=1.2)
            self.play(LaggedStart(*[ShowPassingFlash(u.copy().set_color(DIFF).set_stroke(width=6), time_width=0.5) for u in used], lag_ratio=0.15), run_time=1.2)
            self.play(LaggedStart(*[b[0].animate.set_color(DIFF) for b, q in zip(rep, reports) if q in broken], lag_ratio=0.3), run_time=1.2)
        new_node = box(repl, TEAL, size=22).move_to(UP * 2.55)
        with line("t6"):
            self.play(FadeOut(cypher), FadeIn(new_node, shift=DOWN * 0.3), FadeOut(engines_tag), run_time=0.6)
            new_checks = VGroup(*[Line(x.get_right(), new_node.get_left(), color=GREY_D, stroke_width=2) for x in [*tests, ce]])
            self.play(*[Transform(o, n) for o, n in zip([*checks, ce_line], new_checks)], run_time=1.2)
            self.play(Transform(ce_mark, mark(True).move_to(ce_mark)), Indicate(new_node, color=SAME))
            dep = DashedLine(node.get_top(), new_node.get_bottom(), color=GREY_B, dash_length=0.12)
            self.play(node[0].animate.set_stroke(GREY_B, opacity=0.4), node[1].animate.set_opacity(0.4),
                      Transform(q_label, label("deprecated", 22, GREY_B).move_to(q_label)), Create(dep), run_time=0.8)
            new_used = VGroup(*[Line(new_node.get_right(), b.get_left(), color=GREY_D, stroke_width=2) for b in rep])
            self.play(*[Transform(u, n) for u, n in zip(used, new_used)], run_time=0.8)
            self.play(LaggedStart(*[ShowPassingFlash(u.copy().set_color(SAME).set_stroke(width=6), time_width=0.5) for u in new_used], lag_ratio=0.15), run_time=1)
            hist = VGroup(*[label("PASS → MISMATCH → PASS" if q in broken else "PASS → PASS", 16, GREY_B).next_to(b, DOWN, buff=0.08) for b, q in zip(rep, reports)])
            self.play(LaggedStart(*[b[0].animate.set_color(SAME) for b, q in zip(rep, reports) if q in broken], lag_ratio=0.25), FadeIn(hist))
        with line("t7"):
            self.play(*[FadeOut(m) for m in list(self.mobjects) if m not in self.subtitle_mobs()], run_time=0.4)
            trackers, cols = [], []
            for i, (c, lbl) in enumerate(((SAME, "fixed"), (TEAL, "explained"), (WHITE, "broken"))):
                n, v = counter(0, 96, c)
                x = (i - 1) * 4
                n.add_updater(lambda m, x=x: m.move_to(RIGHT * x + UP * 1.1))
                trackers.append(v)
                cols.append(VGroup(n, label(lbl, 28, GREY_B).move_to(RIGHT * x + DOWN * 0.1)))
            nums = VGroup(*cols)
            of = label(f"across {t['reports']} reports, on two pairs of real engines", 26, GREY_B).next_to(nums, DOWN, buff=0.6)
            self.play(FadeIn(nums), FadeIn(of), run_time=0.4)
            self.play(trackers[0].animate.set_value(t["fixed"]), trackers[1].animate.set_value(t["explained"]), run_time=1.4)

        # ---- Part 3: try it -----------------------------------------------------------------------
        with line("c1"):
            self.play(FadeOut(nums), FadeOut(of), run_time=0.3)
            shot = ImageMobject(str(HERE / "assets" / "playground.png"))
            shot.height = 5.6
            shot.move_to(UP * 0.75)
            frame = SurroundingRectangle(shot, color=GREY_B, buff=0.05, stroke_width=2)
            self.play(FadeIn(shot, scale=0.9), Create(frame), run_time=0.8)
            self.play(Group(shot, frame).animate.scale(1.08), run_time=3)
        with line("c2"):
            self.play(FadeOut(shot), FadeOut(frame), run_time=0.4)
            end = VGroup(big("QueryMem on Relate", 64), label("Memory your agent can check.", 32, GREY_B),
                         label("github.com/XuechunHHH/querymem-relate", 24, TEAL, mono=True)).arrange(DOWN, buff=0.35).shift(UP * 0.4)
            self.play(FadeIn(end, shift=UP * 0.2), run_time=0.6)
        self.wait(1.5)

    def subtitle_mobs(self) -> list:
        """The caption on screen, which a wipe of the scene keeps."""
        return [self.subtitle]
