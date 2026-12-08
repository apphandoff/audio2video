"""Build the five bundled UI videos with the same FFmpeg graph as final renders.

Run from the repository root:
    python -m scripts.build_transition_previews --images output/ZGOS9074/images
"""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import subprocess

from backend.slide_transitions import FPS, TRANSITIONS, ffmpeg_transition_graph


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--images", type=Path, required=True, help="Folder with 001.png through 004.png")
    parser.add_argument("--output", type=Path, default=Path("dashboard/public/transition-previews"))
    args = parser.parse_args()
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        parser.error("FFmpeg is required on PATH")
    paths = [args.images / f"{index:03d}.png" for index in range(1, 5)]
    for path in paths:
        if not path.is_file():
            parser.error(f"Missing preview source: {path}")
    args.output.mkdir(parents=True, exist_ok=True)
    slides = [{"start_seconds": float(index), "end_seconds": float(index + 1)}
              for index in range(len(paths))]
    for style in TRANSITIONS:
        durations, graph, pad = ffmpeg_transition_graph(slides, style["id"])
        command = [ffmpeg, "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
                   "-filter_complex_threads", "1"]
        for path, duration in zip(paths, durations):
            command += ["-loop", "1", "-framerate", str(FPS), "-t", f"{duration:.6f}", "-i", str(path)]
        command += ["-filter_complex", f"{graph};{pad}scale=1280:720[preview]",
                    "-map", "[preview]", "-an", "-t", "4.000000", "-r", str(FPS),
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "25",
                    "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                    str(args.output / f"{style['id']}.mp4")]
        subprocess.run(command, check=True)
        print(f"{style['id']}: {args.output / (style['id'] + '.mp4')}")


if __name__ == "__main__":
    main()
