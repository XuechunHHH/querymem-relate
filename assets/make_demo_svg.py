"""Render the README animation from a real `querymem demo` run.

Run from the repo root: `uv run python assets/make_demo_svg.py`. It runs the demo (on a temp copy of
the store), takes its stdout, and writes assets/demo.svg: a terminal window where the lines appear
in order, with PASS, MISMATCH, and quarantined highlighted. No recording tools are needed, and the
picture always matches what the command prints.
"""

from __future__ import annotations

import html
import re
import subprocess
from pathlib import Path

OUT = Path(__file__).parent / "demo.svg"
FONT = 15
LINE = 21
CHAR = 9.03  # monospace advance at 15px
PAD = 22
TITLE = 34
STEP = 0.16  # seconds between lines
HOLD = 8.0  # seconds the full output stays before the loop restarts

COLORS = {
    "bg": "#0d1117", "bar": "#161b22", "text": "#c9d1d9", "dim": "#8b949e",
    "pass": "#3fb950", "bad": "#f85149", "accent": "#d29922", "head": "#58a6ff",
}


def keep_spaces(text: str) -> str:
    # SVG renderers collapse runs of spaces even with white-space:pre, so write them as no-break spaces.
    return re.sub(r"(?:^ +| {2,})", lambda m: "&#160;" * len(m.group(0)), text)


def colorize(line: str) -> str:
    """Escape a line and wrap the words that carry the story in colored tspans."""
    out = keep_spaces(html.escape(line))
    out = re.sub(r"\bPASS\b", f'<tspan fill="{COLORS["pass"]}">PASS</tspan>', out)
    out = re.sub(r"\bMISMATCH\b", f'<tspan fill="{COLORS["bad"]}">MISMATCH</tspan>', out)
    out = re.sub(r"\bquarantined\b", f'<tspan fill="{COLORS["bad"]}">quarantined</tspan>', out)
    out = re.sub(r"\btrusted\b", f'<tspan fill="{COLORS["pass"]}">trusted</tspan>', out)
    if re.match(r"^\d\. ", line):
        out = f'<tspan fill="{COLORS["head"]}" font-weight="bold">{out}</tspan>'
    return out


def wrap(lines: list[str], width: int) -> list[str]:
    out = []
    for ln in lines:
        while len(ln) > width:
            cut = ln.rfind(" ", 0, width)
            cut = cut if cut > 20 else width
            out.append(ln[:cut])
            ln = "     " + ln[cut:].lstrip()
        out.append(ln)
    return out


def main() -> None:
    text = subprocess.run(["uv", "run", "querymem", "demo"], capture_output=True, text=True, check=True).stdout
    width_chars = 118
    lines = ["$ uv run querymem demo", *wrap(text.rstrip("\n").splitlines(), width_chars)]
    w = int(PAD * 2 + width_chars * CHAR)
    h = TITLE + PAD + len(lines) * LINE + PAD
    total = len(lines) * STEP + HOLD
    rows = []
    for i, ln in enumerate(lines):
        start = i * STEP / total
        # Each line is hidden, then shown from its start until the end of the loop.
        rows.append(
            f'<text x="{PAD}" y="{TITLE + PAD + (i + 1) * LINE - 5}" opacity="0">'
            f'<animate attributeName="opacity" values="0;0;1;1" keyTimes="0;{start:.4f};{min(start + 0.001, 1):.4f};1" '
            f'dur="{total:.2f}s" repeatCount="indefinite"/>{colorize(ln) if i else keep_spaces(html.escape(ln))}</text>'
        )
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="querymem demo output">
<title>querymem demo: numbers, quarantine, blast radius, verified replacement</title>
<rect width="{w}" height="{h}" rx="10" fill="{COLORS["bg"]}"/>
<rect width="{w}" height="{TITLE}" rx="10" fill="{COLORS["bar"]}"/>
<rect y="{TITLE - 10}" width="{w}" height="10" fill="{COLORS["bar"]}"/>
<circle cx="20" cy="17" r="6" fill="#f85149"/><circle cx="40" cy="17" r="6" fill="#d29922"/><circle cx="60" cy="17" r="6" fill="#3fb950"/>
<text x="{w / 2}" y="22" text-anchor="middle" fill="{COLORS["dim"]}" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="13">querymem-relate</text>
<g font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="{FONT}" fill="{COLORS["text"]}" style="white-space:pre" xml:space="preserve">
{chr(10).join(rows)}
</g>
</svg>
'''
    OUT.write_text(svg)
    print(f"wrote {OUT} ({len(lines)} lines, {total:.1f}s loop)")


if __name__ == "__main__":
    main()
