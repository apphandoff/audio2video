"""Deterministic FFmpeg compiler for the validated Audio2Video image map."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import time
import uuid
from typing import Any

from PIL import Image

from .artifact_store import ArtifactStore, ArtifactValidationError, sha256_file
from .config import Settings
from .render_contract import CANVAS
from .schemas import validate_image_map
from .slide_transitions import FPS, ffmpeg_transition_graph, resolve_transition


class CompilerError(RuntimeError):
    code = "compiler_failed"


class CompilerCancelled(CompilerError):
    code = "cancelled"


class CompilerTimeout(CompilerError):
    code = "compiler_timeout"


def _transition_arguments(image_paths: list[Path], input_durations: list[float],
                          graph_name: str, output_pad: str, audio: Path) -> list[str]:
    """Keep the transition graph off the OS command line; paths are session-relative."""
    argv = ["-filter_complex_threads", "1"]
    for path, duration in zip(image_paths, input_durations):
        # Decoder threading is per input. Auto threading on hundreds of stills
        # creates thousands of threads and buffers, not one shared thread pool.
        argv.extend(["-threads", "1", "-loop", "1", "-framerate", str(FPS), "-t", f"{duration:.6f}", "-i", str(path)])
    argv.extend(["-i", str(audio), "-/filter_complex", graph_name,
                 "-map", output_pad, "-map", f"{len(image_paths)}:a:0"])
    return argv


def _ffprobe_json(path: str | Path, *, timeout_seconds: float = 60.0) -> dict[str, Any]:
    command = shutil.which("ffprobe")
    if not command:
        raise CompilerError("ffprobe is unavailable. Install FFmpeg or keep the bundled runtime discoverable.")
    try:
        result = subprocess.run(
            [command, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(Path(path).resolve())],
            capture_output=True, text=True, timeout=timeout_seconds, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise CompilerError("ffprobe timed out while validating the compiled video.") from exc
    except (OSError, ValueError) as exc:
        raise CompilerError(f"ffprobe could not be started ({type(exc).__name__}).") from exc
    if result.returncode != 0:
        raise CompilerError("ffprobe rejected the compiled video.")
    try:
        value = json.loads(result.stdout)
    except (json.JSONDecodeError, UnicodeError, TypeError) as exc:
        raise CompilerError("ffprobe returned malformed video validation data.") from exc
    if not isinstance(value, dict):
        raise CompilerError("ffprobe returned an invalid video validation object.")
    return value


def probe_compiled_video(path: str | Path, *, expected_duration: float) -> dict[str, Any]:
    source = Path(path)
    try:
        size = source.stat().st_size
    except OSError as exc:
        raise CompilerError("The compiled video file is missing.") from exc
    if size <= 0:
        raise CompilerError("The compiled video is empty.")
    payload = _ffprobe_json(source)
    streams = payload.get("streams") or []
    video = next((item for item in streams if isinstance(item, dict) and item.get("codec_type") == "video"), None)
    audio = next((item for item in streams if isinstance(item, dict) and item.get("codec_type") == "audio"), None)
    if not isinstance(video, dict) or not isinstance(audio, dict):
        raise CompilerError("The compiled video must contain both video and audio streams.")
    if int(video.get("width") or 0) != CANVAS["width"] or int(video.get("height") or 0) != CANVAS["height"]:
        raise CompilerError("The compiled video is not exactly 1536x864 (16:9).")
    duration = None
    fmt = payload.get("format")
    if isinstance(fmt, dict):
        try:
            duration = float(fmt.get("duration"))
        except (TypeError, ValueError, OverflowError):
            duration = None
    if duration is None or not math.isfinite(duration) or abs(duration - expected_duration) > 0.20:
        raise CompilerError("The compiled video duration does not cover the full source audio.")
    for stream in (video, audio):
        try:
            stream_duration = float(stream["duration"])
            stream_start = float(stream["start_time"])
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise CompilerError("The compiled streams have no verifiable timing.") from exc
        if (not math.isfinite(stream_duration) or not math.isfinite(stream_start)
                or abs(stream_start) > 0.05 or abs(stream_duration - expected_duration) > 0.20):
            raise CompilerError(f"The compiled {stream['codec_type']} stream does not cover the full source audio.")
    return {
        "bytes": size, "duration_seconds": duration, "width": int(video["width"]),
        "height": int(video["height"]), "fps": str(video.get("avg_frame_rate") or ""),
        "video_codec": str(video.get("codec_name") or ""),
        "audio_codec": str(audio.get("codec_name") or ""),
    }


def _image_facts(path: Path) -> tuple[int, int]:
    try:
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:
            if image.format not in {"PNG", "JPEG", "WEBP"}:
                raise CompilerError(f"Unsupported image format for {path.name}.")
            return int(image.width), int(image.height)
    except CompilerError:
        raise
    except (OSError, ValueError) as exc:
        raise CompilerError(f"Image artifact {path.name} is corrupt.") from exc


def _concat_path(path: Path) -> str:
    # The concat demuxer has its own quoting rules; this is not a shell string.
    value = str(path.resolve()).replace("\\", "/")
    return "'" + value.replace("'", "'\\''") + "'"


def _terminate_process(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, timeout=10, check=False)
        else:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
    except (OSError, subprocess.SubprocessError, ValueError):
        try:
            process.kill()
        except OSError:
            pass


def _command_fingerprint(argv: list[str]) -> str:
    return hashlib.sha256("\0".join(argv).encode("utf-8")).hexdigest()[:16]


def compile_session(*, session_id: str, audio_path: str | Path, duration_seconds: float,
                    artifacts: ArtifactStore, settings: Settings, image_map: dict[str, Any],
                    expected_image_hashes: dict[int, str] | None = None,
                    cancel_event: Any = None,
                    transcript_segments: list[dict[str, Any]] | None = None,
                    transition_style: str | None = None) -> dict[str, Any]:
    """Compile only validated artifacts; final MP4 is committed after ffprobe."""
    validate_image_map(
        image_map, session_id=session_id, duration_seconds=duration_seconds,
        require_image_hashes=True, enforce_pacing=True,
        transcript_segments=transcript_segments,
    )
    try:
        selected_transition = resolve_transition(str(image_map.get("genre") or "education"), transition_style)
    except ValueError as exc:
        raise CompilerError(str(exc)) from exc
    claim_hash = str(image_map.get("claim_extraction_sha256") or "")
    try:
        artifacts.verify(session_id, "claim-extraction.json", claim_hash)
    except (ArtifactError, ArtifactValidationError) as exc:
        raise CompilerError("The committed claim extraction is missing or changed.") from exc
    audio = Path(audio_path).resolve()
    if not audio.is_file():
        raise CompilerError("The retained source audio is missing.")
    image_paths: list[tuple[dict[str, Any], Path]] = []
    for slide in image_map["slides"]:
        relative = str(slide["image"])
        expected_image_hash = str(slide["image_sha256"])
        if expected_image_hashes is not None:
            number = int(slide["number"])
            if str(expected_image_hashes.get(number) or "") != expected_image_hash:
                raise CompilerError(f"Image {number} does not match the committed database hash.")
        try:
            artifacts.verify(session_id, relative, expected_image_hash)
        except (ArtifactError, ArtifactValidationError) as exc:
            raise CompilerError(f"Image artifact is missing, invalid, or changed after review: {relative}") from exc
        path = artifacts.resolve_path(session_id, relative)
        width, height = _image_facts(path)
        if width != CANVAS["width"] or height != CANVAS["height"]:
            raise CompilerError(f"Image artifact {relative} is not normalized to {CANVAS['width']}x{CANVAS['height']}.")
        image_paths.append((slide, path))

    concat_name = f".images-{uuid.uuid4().hex}.txt"
    concat_path = artifacts.session_dir(session_id) / concat_name
    concat_text = "".join(
        f"file {_concat_path(path)}\n"
        f"duration {float(slide['end_seconds']) - float(slide['start_seconds']):.6f}\n"
        for slide, path in image_paths
    )
    # The concat demuxer needs the last frame repeated to honor its duration;
    # -t below still cuts the stream to the exact probed audio duration.
    concat_text += f"file {_concat_path(image_paths[-1][1])}\n"
    artifacts.write_text(session_id, concat_name, concat_text)

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        try:
            concat_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise CompilerError("ffmpeg is unavailable. Install FFmpeg or keep the bundled runtime discoverable.")
    # Keep the container suffix last so FFmpeg can infer the muxer while the
    # file is still uncommitted. It is atomically renamed to video.mp4 only
    # after ffprobe validates the finished bytes.
    output_partial = artifacts.session_dir(session_id) / "video.partial.mp4"
    output_final = artifacts.session_dir(session_id) / "video.mp4"
    argv = [ffmpeg, "-y", "-nostdin", "-hide_banner", "-loglevel", "error"]
    graph_path = None
    if len(image_paths) > 1:
        input_durations, filter_graph, output_pad = ffmpeg_transition_graph(
            [slide for slide, _ in image_paths], selected_transition,
        )
        graph_name = f".transitions-{uuid.uuid4().hex}.txt"
        graph_path = artifacts.session_dir(session_id) / graph_name
        artifacts.write_text(session_id, graph_name, filter_graph)
        argv.extend(_transition_arguments(
            [path.relative_to(artifacts.session_dir(session_id)) for _, path in image_paths],
            input_durations, graph_name, output_pad, audio,
        ))
    else:
        argv.extend(["-f", "concat", "-safe", "0", "-i", str(concat_path),
                     "-i", str(audio), "-map", "0:v:0", "-map", "1:a:0",
                     "-vf", f"scale={CANVAS['width']}:{CANVAS['height']}:force_original_aspect_ratio=decrease,pad={CANVAS['width']}:{CANVAS['height']}:(ow-iw)/2:(oh-ih)/2:color=black"])
    argv.extend([
        "-t", f"{float(duration_seconds):.6f}",
        "-r", str(FPS), "-c:v", "libx264", "-threads", "4", "-preset", "medium", "-crf", "18",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
        "-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart",
        str(output_partial),
    ])
    try:
        process = subprocess.Popen(argv, cwd=artifacts.session_dir(session_id), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    except (OSError, ValueError) as exc:
        concat_path.unlink(missing_ok=True)
        if graph_path is not None:
            graph_path.unlink(missing_ok=True)
        raise CompilerError(f"ffmpeg could not be started ({type(exc).__name__}).") from exc
    started = time.monotonic()
    try:
        while process.poll() is None:
            if cancel_event is not None and cancel_event.wait(0.25):
                _terminate_process(process)
                raise CompilerCancelled("Video compilation was cancelled; no partial video was committed.")
            if time.monotonic() - started > settings.job_timeout_seconds:
                _terminate_process(process)
                raise CompilerTimeout("Video compilation exceeded its configured deadline.")
        stderr = process.stderr.read(4096) if process.stderr is not None else ""
        if process.stderr is not None:
            process.stderr.close()
        if process.returncode != 0:
            detail = " ".join(str(stderr).split())[:400]
            raise CompilerError(f"ffmpeg failed while compiling the video.{(' ' + detail) if detail else ''}")
        facts = probe_compiled_video(output_partial, expected_duration=duration_seconds)
        file_hash = sha256_file(output_partial)
        os.replace(output_partial, output_final)
        try:
            verified = artifacts.verify(session_id, "video.mp4", file_hash)
        except ArtifactValidationError as exc:
            raise CompilerError("The committed video failed artifact verification.") from exc
        if int(verified["bytes"]) != int(facts["bytes"]):
            raise CompilerError("The committed video hash was verified, but its byte count changed.")
        return {**facts, "path": "video.mp4", "sha256": str(verified["sha256"]),
                "transition": selected_transition,
                "command_fingerprint": f"transition:{selected_transition}:{_command_fingerprint(argv)}"}
    except CompilerError:
        raise
    except (OSError, ValueError, TypeError) as exc:
        raise CompilerError(f"The compiled video could not be committed ({type(exc).__name__}).") from exc
    finally:
        try:
            concat_path.unlink(missing_ok=True)
            if graph_path is not None:
                graph_path.unlink(missing_ok=True)
        except OSError:
            pass
        if output_partial.exists():
            try:
                output_partial.unlink()
            except OSError:
                pass
