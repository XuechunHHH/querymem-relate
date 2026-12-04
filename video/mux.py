"""Lay the narration clips onto the rendered Narrated video, each at its caption's start time.

    uv run --no-project python video/mux.py [narrated|presentation]

The SRT and the clips are in the script's order, so cue i is clip i. ffmpeg delays
each clip to its start and mixes them; the video stream is copied, not re-encoded.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from narration import SCRIPTS  # noqa: E402

VIDEOS = {"narrated": "quarantine/1080p60/Narrated.mp4", "presentation": "presentation/1080p60/Presentation.mp4"}


def starts(srt: str) -> list[int]:
    """Cue start times in milliseconds."""
    return [((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms)
            for h, m, s, ms in re.findall(r"^(\d\d):(\d\d):(\d\d),(\d\d\d) -->", srt, re.M)]


def main() -> None:
    script = sys.argv[1] if len(sys.argv) > 1 else "narrated"
    video = HERE / "media" / "videos" / VIDEOS[script]
    out = video.with_name(video.stem + "-voiced.mp4")
    at = starts((HERE / f"{script}.srt").read_text())
    clips = [HERE / "audio" / script / f"{k}.wav" for k in SCRIPTS[script]]
    if len(at) != len(clips):
        sys.exit(f"{len(at)} captions but {len(clips)} clips: render the Narrated scene again")
    args = ["ffmpeg", "-v", "error", "-y", "-i", str(video)]
    for c in clips:
        args += ["-i", str(c)]
    delays = "".join(f"[{i + 1}:a]adelay={ms}:all=1[a{i}];" for i, ms in enumerate(at))
    mix = "".join(f"[a{i}]" for i in range(len(clips))) + f"amix=inputs={len(clips)}:normalize=0[voice]"
    args += ["-filter_complex", delays + mix, "-map", "0:v", "-map", "[voice]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", str(out)]
    subprocess.run(args, check=True)
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
