"""Joins shot clips into the final video.

- FfmpegAssembler: normalizes each clip (size, fps, planned duration) and concatenates them.
- ManifestAssembler: used when the clips are mock stubs (or no ffmpeg is found). Writes a JSON manifest
  describing the cut, so the rest of the pipeline (and the UI's animatic player) works offline.

ffmpeg comes with the `imageio-ffmpeg` dependency (a static binary installed by pip/uv); one on PATH wins.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

MANIFEST_MIME = "application/x-mock-video+json"


@dataclass(frozen=True)
class ClipInput:
    shot_id: str
    path: Path
    mime_type: str
    planned_duration_s: float
    has_audio: bool
    start_keyframe_media_id: str | None = None
    end_keyframe_media_id: str | None = None
    transition_out: str = "cut"  # cut | fade | dissolve (into the next shot)


TRANSITION_S = 0.4  # length of each half of a fade (out of one shot, into the next)


@dataclass(frozen=True)
class AssemblyResult:
    path: Path
    mime_type: str
    width: int
    height: int
    fps: int
    duration_s: float
    has_audio: bool
    timeline: list[dict]


def _timeline(clips: list[ClipInput], clip_ids: list[str]) -> list[dict]:
    t, out = 0.0, []
    for clip, clip_id in zip(clips, clip_ids, strict=True):
        out.append({
            "shot_id": clip.shot_id, "clip_media_id": clip_id, "in_s": 0.0,
            "out_s": clip.planned_duration_s, "start_s_in_video": round(t, 3),
            "transition_out": clip.transition_out,
        })
        t += clip.planned_duration_s
    return out


class ManifestAssembler:
    def assemble(self, clips: list[ClipInput], clip_ids: list[str], out_dir: Path, *, width: int, height: int,
                 fps: int, with_audio: bool) -> AssemblyResult:
        timeline = _timeline(clips, clip_ids)
        for entry, clip in zip(timeline, clips, strict=True):
            entry["start_keyframe_media_id"] = clip.start_keyframe_media_id
            entry["end_keyframe_media_id"] = clip.end_keyframe_media_id
        duration = sum(c.planned_duration_s for c in clips)
        out = Path(tempfile.mkstemp(suffix=".json", dir=out_dir)[1])
        out.write_text(json.dumps({
            "mock": True, "width": width, "height": height, "fps": fps, "duration_s": duration,
            "has_audio": with_audio, "timeline": timeline,
            "clips": [{**asdict(c), "path": str(c.path)} for c in clips],
        }, indent=2))
        return AssemblyResult(out, MANIFEST_MIME, width, height, fps, duration, with_audio, timeline)


class FfmpegAssembler:
    def __init__(self, ffmpeg: str):
        self.ffmpeg = ffmpeg

    def assemble(self, clips: list[ClipInput], clip_ids: list[str], out_dir: Path, *, width: int, height: int,
                 fps: int, with_audio: bool) -> AssemblyResult:
        work = Path(tempfile.mkdtemp(dir=out_dir))
        parts = []
        for i, clip in enumerate(clips):
            part = work / f"part{i:04d}.mp4"
            vf = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                  f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps={fps},format=yuv420p")
            # Fades and dissolves are rendered as a short fade through black, which keeps every shot at its
            # planned length (so the timeline stays exact).
            d = clip.planned_duration_s
            if clip.transition_out != "cut" and i < len(clips) - 1:
                vf += f",fade=t=out:st={max(0.0, d - TRANSITION_S):.3f}:d={TRANSITION_S}"
            if i > 0 and clips[i - 1].transition_out != "cut":
                vf += f",fade=t=in:st=0:d={TRANSITION_S}"
            cmd = [self.ffmpeg, "-y", "-loglevel", "error", "-i", str(clip.path)]
            if with_audio and not clip.has_audio:  # keep every part's stream layout identical
                cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
            cmd += ["-t", f"{clip.planned_duration_s}", "-vf", vf, "-map", "0:v:0"]
            if with_audio:
                cmd += ["-map", "0:a:0" if clip.has_audio else "1:a:0", "-c:a", "aac", "-ar", "48000", "-ac", "2"]
            else:
                cmd += ["-an"]
            cmd += ["-c:v", "libx264", "-preset", "veryfast", str(part)]
            _run(cmd)
            parts.append(part)

        concat_list = work / "concat.txt"
        concat_list.write_text("".join(f"file '{p.name}'\n" for p in parts))
        out = work / "final.mp4"
        _run([self.ffmpeg, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(concat_list),
              "-c", "copy", str(out)])
        duration = sum(c.planned_duration_s for c in clips)
        final = Path(out_dir) / f"{work.name}.mp4"
        shutil.move(out, final)
        shutil.rmtree(work, ignore_errors=True)
        return AssemblyResult(final, "video/mp4", width, height, fps, duration, with_audio, _timeline(clips, clip_ids))


def _run(cmd: list[str]) -> None:
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {result.stderr.strip()[:2000]}")


def find_ffmpeg() -> str | None:
    """ffmpeg on PATH, else the binary bundled with imageio-ffmpeg."""
    if path := shutil.which("ffmpeg"):
        return path
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        return None


def pick_assembler(clips: list[ClipInput]):
    """Real ffmpeg assembly when the clips are real videos, otherwise the JSON manifest stand-in."""
    ffmpeg = find_ffmpeg()
    if ffmpeg and clips and all(c.mime_type == "video/mp4" for c in clips):
        return FfmpegAssembler(ffmpeg)
    return ManifestAssembler()
