"""Real media regressions for independently timed video/audio tracks."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from PIL import Image

from backend.compiler import CompilerError, probe_compiled_video
from backend.artifact_store import ArtifactStore
from backend.slide_transitions import ffmpeg_transition_graph


class CompilerStreamTimingTest(unittest.TestCase):
    def test_long_audio_cannot_mask_truncated_video(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "truncated.mp4"
            subprocess.run([shutil.which("ffmpeg"), "-y", "-v", "error",
                            "-f", "lavfi", "-i", "color=s=1536x864:r=30:d=0.4",
                            "-f", "lavfi", "-i", "sine=duration=1",
                            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                            str(path)], check=True)
            with self.assertRaisesRegex(CompilerError, "video stream"):
                probe_compiled_video(path, expected_duration=1.0)

    def test_real_six_frame_transition_graph_keeps_full_video_duration(self):
        self._check_transition_chain(6)

    def test_long_transition_chain_keeps_full_video_duration(self):
        self._check_transition_chain(237)

    def test_long_looped_png_chain_keeps_full_video_duration(self):
        self._check_transition_chain(237, image_inputs=True)

    def test_long_png_chain_with_audio_keeps_full_video_duration(self):
        self._check_transition_chain(237, image_inputs=True, audio=True)

    def _check_transition_chain(self, count, image_inputs=False, audio=False):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "transitions.mp4"
            slides = [{"start_seconds": index * 5, "end_seconds": (index + 1) * 5}
                      for index in range(count)]
            durations, graph, pad = ffmpeg_transition_graph(slides, "dissolve")
            artifacts = ArtifactStore(Path(name) / "artifacts")
            artifacts.create_session("ABCD1234")
            artifacts.write_text("ABCD1234", "graph.txt", graph)
            graph_path = artifacts.session_dir("ABCD1234") / "graph.txt"
            command = [shutil.which("ffmpeg"), "-y", "-v", "error", "-filter_complex_threads", "1"]
            if image_inputs:
                for color in ("red", "blue"):
                    Image.new("RGB", (64, 36), color).save(Path(name) / f"{color}.png")
            for index, duration in enumerate(durations):
                color = "red" if index % 2 else "blue"
                if image_inputs:
                    command.extend(["-loop", "1", "-framerate", "30", "-t", f"{duration:.6f}",
                                    "-i", str(Path(name) / f"{color}.png")])
                else:
                    command.extend(["-f", "lavfi", "-i", f"color=c={color}:s=64x36:r=30:d={duration}"])
            if audio:
                command.extend(["-f", "lavfi", "-i", f"sine=duration={count * 5}"])
                command.extend(["-map", f"{count}:a:0", "-c:a", "aac"])
            command.extend(["-/filter_complex", str(graph_path), "-map", pad, "-c:v", "libx264",
                            "-preset", "ultrafast", "-t", str(count * 5), str(path)])
            subprocess.run(command, check=True)
            result = subprocess.run([shutil.which("ffprobe"), "-v", "error", "-show_streams",
                                     "-of", "json", str(path)], capture_output=True, text=True, check=True)
            self.assertAlmostEqual(float(json.loads(result.stdout)["streams"][0]["duration"]), count * 5, delta=1 / 30)
