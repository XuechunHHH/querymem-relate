"""The YouTube cover: the real Relate graph from data/querymem.rl behind the name.

    uv run --with manim manim -s -r 1920,1080 --media_dir video/media video/thumbnail.py Thumbnail

Every dot is a node in the committed store and every line a relationship. The bright path is the
blast radius from the video: R-LIKE-ILIKE, back along USED, to the four reports that used it.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import networkx as nx  # noqa: E402  (manim depends on it)
from manim import (  # noqa: E402
    BLACK, DOWN, LEFT, ORIGIN, RIGHT, TEAL, UP, WHITE, YELLOW, Circle, Dot, Line, Rectangle, Scene, Text, VGroup, config,
)
from presentation import KIND  # noqa: E402
from quarantine import DIFF, SAME, SANS  # noqa: E402

from querymem_relate import demo, graph  # noqa: E402

COLOR = {**KIND, "Trap": "#f0c36a", "Gate": "#ff8e6a", "Dialect": WHITE, "Workload": WHITE}


def store_graph() -> tuple[nx.Graph, set, set, set]:
    c = graph.connect(graph.DEFAULT_STORE, read_only=True)
    try:
        g = nx.Graph()
        for r in c.execute("MATCH (n) RETURN n").data():
            g.add_node(r["n"].id, label=r["n"].labels[0])
        for r in c.execute("MATCH (a)-[r]->(b) RETURN a, b").data():
            g.add_edge(r["a"].id, r["b"].id)
        hit = c.execute("MATCH (k:Rule {id: $id})<-[:USED]-(v:Conversion)-[:CONVERTS]->(q:Query) RETURN k, v, q",
                        {"id": demo.RULE}).data()
    finally:
        c.close()
    rule = {h["k"].id for h in hit}
    path = {(h["k"].id, h["v"].id) for h in hit} | {(h["v"].id, h["q"].id) for h in hit}
    reports = [h["q"].id for h in hit]
    convs = [h["v"].id for h in hit]
    return g, rule, path, reports, convs


class Thumbnail(Scene):
    def construct(self):
        self.camera.background_color = BLACK
        g, rule, path, reports, convs = store_graph()
        pos = nx.spring_layout(g, seed=7, k=0.09, iterations=200)
        xs, ys = [p[0] for p in pos.values()], [p[1] for p in pos.values()]
        # The graph fills the right part of the frame and runs off its edges, a field behind the name.
        w, h = config.frame_width * 0.75, config.frame_height * 1.15
        sx, sy = w / (max(xs) - min(xs)), h / (max(ys) - min(ys))
        cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
        fixed = {}
        # The blast radius, fanned out so it reads at thumbnail size: rule, conversions, reports.
        hub = RIGHT * 4.3 + DOWN * 0.6
        r = next(iter(rule))
        fixed[r] = hub
        import numpy as np
        for i, (v, q) in enumerate(zip(convs, reports)):
            a = np.deg2rad(110 + i * 38)
            d = np.array([np.cos(a), np.sin(a), 0])
            fixed[v], fixed[q] = hub + d * 1.25, hub + d * 2.5

        def at(n):
            if n in fixed:
                return fixed[n]
            x, y = pos[n]
            return RIGHT * ((x - cx) * sx + config.frame_width * 0.28) + UP * (y - cy) * sy

        on_path = {frozenset(e) for e in path}
        edges = VGroup(*[Line(at(a), at(b), stroke_width=1, color="#3a3a40", stroke_opacity=0.9)
                         for a, b in g.edges if frozenset((a, b)) not in on_path])
        dots = VGroup(*[Dot(at(n), radius=0.07 if n in convs else 0.035, color=COLOR.get(g.nodes[n]["label"], WHITE), fill_opacity=0.85)
                        for n in g.nodes if n not in rule | set(reports)])
        hot = VGroup(*[Line(at(a), at(b), stroke_width=5, color=YELLOW) for a, b in path])
        glow = VGroup(*[Line(at(a), at(b), stroke_width=16, color=YELLOW, stroke_opacity=0.18) for a, b in path])
        # Three of the four reports return wrong rows once the rule is out (demo.run()).
        rep = VGroup(*[VGroup(Circle(radius=0.3, stroke_width=0, fill_opacity=0.2, color=DIFF if i else SAME).move_to(at(n)),
                              Dot(at(n), radius=0.15, color=DIFF if i else SAME)) for i, n in enumerate(reports)])
        core = VGroup(Circle(radius=0.6, color=TEAL, stroke_width=0, fill_opacity=0.2).move_to(at(r)),
                      Dot(at(r), radius=0.26, color=TEAL))
        self.add(edges, dots, glow, hot, rep, core)

        # A dark band on the left keeps the name readable over the graph.
        for i in range(30):
            self.add(Rectangle(width=config.frame_width * (0.66 - i * 0.011), height=config.frame_height + 0.2, stroke_width=0,
                               fill_color=BLACK, fill_opacity=0.09).align_to(LEFT * config.frame_width / 2, LEFT))

        name = Text("QueryMem", font=SANS, weight="BOLD", font_size=190)
        name.set_fill(opacity=0).set_stroke(color=WHITE, width=7).scale_to_fit_width(config.frame_width * 0.56)
        on = Text("on Relate", font=SANS, weight="BOLD", font_size=84, color=TEAL)
        hook = VGroup(Text("Same query.", font=SANS, weight="BOLD", font_size=58, color=WHITE),
                      Text("Different rows.", font=SANS, weight="BOLD", font_size=58, color=YELLOW)).arrange(DOWN, aligned_edge=LEFT, buff=0.12)
        title = VGroup(name, on, hook).arrange(DOWN, aligned_edge=LEFT, buff=0.3)
        title.to_edge(LEFT, buff=0.7).shift(UP * 0.1)
        self.add(title)
