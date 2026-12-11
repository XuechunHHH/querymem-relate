"""Builds the presentation video: the Manim story, the live playground recording, and the end card,
each with its narration placed at its caption times, plus one SRT for the whole thing.

    uv run --with manim manim -qh --media_dir video/media video/presentation.py PresentationMain
    uv run --with manim manim -qh --media_dir video/media video/presentation.py EndCard
    node video/record_playground.mjs
    uv run --no-project python video/assemble.py

Writes video/media/presentation-full.mp4 and video/presentation-full.srt.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from narration import SCRIPTS  # noqa: E402

V = HERE / "media" / "videos" / "presentation" / "1080p60"
OUT = HERE / "media" / "presentation-full.mp4"
COVER = HERE / "media" / "images" / "thumbnail" / "Thumbnail_ManimCE_v0.22.1.png"  # video/thumbnail.py
CHAPTER = HERE / "media" / "images" / "presentation" / "ChapterTry_ManimCE_v0.22.1.png"  # "5 Try it yourself", transparent
COVER_S = 1.0  # seconds of cover first, so the first frame of the video is the cover
SPEED = 1.08  # the whole cut, picture and voice (pitch kept), so it fits the 2-minute limit


def srt_cues(path: Path) -> list[tuple[float, float, str]]:
    def s(h, m, sec, ms):
        return (int(h) * 60 + int(m)) * 60 + int(sec) + int(ms) / 1000

    return [(s(*m[:4]), s(*m[4:8]), m[8]) for m in re.findall(
        r"(\d\d):(\d\d):(\d\d),(\d+) --> (\d\d):(\d\d):(\d\d),(\d+)\n(.+)", path.read_text())]


def duration(path: Path) -> float:
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                                capture_output=True, text=True, check=True).stdout)


def main() -> None:
    main_cues = srt_cues(HERE / "presentation-main.srt")
    end_cues = srt_cues(HERE / "presentation-end.srt")
    rec = json.loads((HERE / "media" / "playground" / "cues.json").read_text())
    # A recording made before a line moved out of the playground script ends where that line began.
    dropped = [c for c in rec["cues"] if c["key"] not in SCRIPTS["playground"]]
    rec["cues"] = [c for c in rec["cues"] if c["key"] in SCRIPTS["playground"]]
    pres, play = list(SCRIPTS["presentation"]), list(SCRIPTS["playground"])
    main_keys = pres[: len(main_cues)]
    end_keys = ["p5", "c2"]  # EndCard's lines, in order
    assert main_keys[-1] == "t7" and len(end_cues) == len(end_keys), (main_keys, end_cues)

    main_mp4, end_mp4, raw = V / "PresentationMain.mp4", V / "EndCard.mp4", HERE / "media" / "playground" / "raw.webm"
    clip_len = dropped[0]["start"] if dropped else rec["end"] - rec["trim"]
    a_len, b_len = duration(main_mp4), clip_len
    lead = COVER_S * SPEED  # cover length before the speed-up, so it plays for COVER_S
    # Every clip of narration: (wav, start in the final video).
    voice = [(HERE / "audio" / "presentation" / f"{k}.wav", c[0]) for k, c in zip(main_keys, main_cues)]
    voice += [(HERE / "audio" / "playground" / f"{c['key']}.wav", a_len + c["start"]) for c in rec["cues"]]
    voice += [(HERE / "audio" / "presentation" / f"{k}.wav", a_len + b_len + c[0]) for k, c in zip(end_keys, end_cues)]
    voice = [(w, at + lead) for w, at in voice]

    args = ["ffmpeg", "-v", "error", "-y", "-loop", "1", "-framerate", "60", "-t", f"{lead:.3f}", "-i", str(COVER), "-i", str(main_mp4), "-ss", f"{rec['trim']:.3f}", "-t", f"{clip_len:.3f}", "-i", str(raw), "-i", str(end_mp4),
            "-i", str(CHAPTER)]
    for wav, _ in voice:
        args += ["-i", str(wav)]
    norm = "fps=60,scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,format=yuv420p"
    fc = f"[0:v]{norm}[vc];[1:v]{norm}[v0];[2:v]{norm}[r1];[4:v]format=rgba[ov];[r1][ov]overlay=0:0:format=auto,format=yuv420p[v1];[3:v]{norm}[v2];[vc][v0][v1][v2]concat=n=4:v=1:a=0[v];"
    fc += "".join(f"[{i + 5}:a]aresample=48000,adelay={int(at * 1000)}:all=1[a{i}];" for i, (_, at) in enumerate(voice))
    fc += "".join(f"[a{i}]" for i in range(len(voice))) + f"amix=inputs={len(voice)}:normalize=0[mix];"
    fc = fc.replace("concat=n=4:v=1:a=0[v];", f"concat=n=4:v=1:a=0,setpts=PTS/{SPEED},fps=60[v];")
    fc += f"[mix]atempo={SPEED}[a]"
    args += ["-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "medium", "-crf", "20",
             "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(OUT)]
    subprocess.run(args, check=True)

    def ts(x: float) -> str:
        ms = int(round(x * 1000))
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"

    cues = [(a, b, t) for a, b, t in main_cues]
    cues += [(a_len + c["start"], a_len + c["end"], c["text"]) for c in rec["cues"]]
    cues += [(a_len + b_len + a, a_len + b_len + b, t) for a, b, t in end_cues]
    cues = [((a + lead) / SPEED, (b + lead) / SPEED, t) for a, b, t in cues]
    (HERE / "presentation-full.srt").write_text("\n".join(f"{i}\n{ts(a)} --> {ts(b)}\n{t}\n" for i, (a, b, t) in enumerate(cues, 1)))
    print(f"wrote {OUT} ({duration(OUT):.1f} s, {len(cues)} captions)")


if __name__ == "__main__":
    main()
