"""Mock provider for development and tests.

It impersonates any model in the catalog: requests are validated against that model's real
capabilities (durations, end-frame support, reference limits, ...), so planning bugs show up
without spending money. Outputs are deterministic for the same request:

- Images: a solid-colour PNG at the requested size. The colour comes from a hash of the prompt and
  seed, and the prompt is stored in a PNG text chunk.
- Videos: with ffmpeg installed, an mp4 that cross-fades from the start frame to the end frame
  (plus a silent audio track if audio was requested). Without ffmpeg, a small JSON stub with
  mime type `application/x-mock-video+json` that describes the clip.

Knobs: `latency_s` (simulated time before the job finishes) and `failure_rate` (deterministic
per-job failures, to exercise retries).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import shutil
import struct
import time
import uuid
import zlib
from dataclasses import asdict
from pathlib import Path

from .base import (
    GeneratedMedia,
    GenerationRequest,
    ImageRequest,
    JobState,
    JobStatus,
    ModelCapabilities,
    Provider,
    ProviderError,
    VideoRequest,
    dimensions,
)
from .catalog import ALL_MODELS

MOCK_VIDEO_MIME = "application/x-mock-video+json"


class MockProvider(Provider):
    name = "mock"

    def __init__(
        self,
        output_dir: str | Path,
        models: tuple[ModelCapabilities, ...] | list[ModelCapabilities] = ALL_MODELS,
        *,
        latency_s: float = 0.0,
        failure_rate: float = 0.0,
        use_ffmpeg: bool | None = None,
    ):
        super().__init__(models)
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.latency_s = latency_s
        self.failure_rate = failure_rate
        self.ffmpeg = shutil.which("ffmpeg") if use_ffmpeg is not False else None
        if use_ffmpeg and not self.ffmpeg:
            raise ProviderError("use_ffmpeg=True but ffmpeg is not on PATH")
        self._jobs: dict[str, tuple[GenerationRequest, float]] = {}
        self._results: dict[str, JobStatus] = {}

    async def submit(self, request: GenerationRequest) -> str:
        self.validate(request)
        job_id = f"mock-{uuid.uuid4().hex[:12]}"
        self._jobs[job_id] = (request, time.monotonic())
        return job_id

    async def get_status(self, job_id: str) -> JobStatus:
        if job_id in self._results:
            return self._results[job_id]
        try:
            request, submitted_at = self._jobs[job_id]
        except KeyError:
            raise ProviderError(f"unknown job {job_id}") from None
        if time.monotonic() - submitted_at < self.latency_s:
            return JobStatus(job_id=job_id, state=JobState.RUNNING)

        if random.Random(job_id).random() < self.failure_rate:
            status = JobStatus(job_id=job_id, state=JobState.FAILED, error="mock: simulated provider failure", retryable=True)
        else:
            outputs = await asyncio.to_thread(self._render, job_id, request)
            status = JobStatus(job_id=job_id, state=JobState.SUCCEEDED, outputs=outputs, cost=self._cost(request))
        self._results[job_id] = status
        return status

    # ---------- rendering ----------

    def _cost(self, request: GenerationRequest) -> float | None:
        caps = self.capabilities(request.model_id)
        if isinstance(request, ImageRequest):
            return caps.estimate_cost(n=1)
        return caps.estimate_cost(duration_s=request.duration_s, with_audio=request.generate_audio)

    def _render(self, job_id: str, request: GenerationRequest) -> list[GeneratedMedia]:
        if isinstance(request, ImageRequest):
            return [self._render_image(job_id, request, 0)]
        return [self._render_video(job_id, request)]

    def _render_image(self, job_id: str, req: ImageRequest, index: int) -> GeneratedMedia:
        width, height = dimensions(req.resolution, req.aspect_ratio)
        seed = (req.seed or 0) + index
        rgb = _color_for(f"{req.prompt}|{seed}")
        path = self.output_dir / f"{job_id}-{index}.png"
        path.write_bytes(_solid_png(width, height, rgb, text={"prompt": req.prompt, "model": req.model_id}))
        return GeneratedMedia(uri=str(path), mime_type="image/png", width=width, height=height, seed=seed)

    def _render_video(self, job_id: str, req: VideoRequest) -> GeneratedMedia:
        width, height = dimensions(req.resolution, req.aspect_ratio)
        caps = self.capabilities(req.model_id)
        fps = caps.fps or 24
        if self.ffmpeg and _is_local(req.start_frame.uri) and (req.end_frame is None or _is_local(req.end_frame.uri)):
            path = self.output_dir / f"{job_id}.mp4"
            self._ffmpeg_crossfade(req, path, width, height, fps)
            mime = "video/mp4"
        else:
            path = self.output_dir / f"{job_id}.mockvideo.json"
            payload = {"mock": True, "width": width, "height": height, "fps": fps, **asdict(req)}
            path.write_text(json.dumps(payload, indent=2, default=str))
            mime = MOCK_VIDEO_MIME
        return GeneratedMedia(uri=str(path), mime_type=mime, width=width, height=height,
                              duration_s=float(req.duration_s), has_audio=req.generate_audio, seed=req.seed)

    def _ffmpeg_crossfade(self, req: VideoRequest, out: Path, width: int, height: int, fps: int) -> None:
        import subprocess

        d = float(req.duration_s)
        end_uri = (req.end_frame or req.start_frame).uri
        scale = f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps={fps},format=yuv420p"
        cmd = [
            self.ffmpeg, "-y", "-loglevel", "error",
            "-loop", "1", "-t", f"{d}", "-i", req.start_frame.uri,
            "-loop", "1", "-t", f"{d}", "-i", end_uri,
        ]
        filt = f"[0:v]{scale}[a];[1:v]{scale}[b];[a][b]xfade=transition=fade:duration={d * 0.8:.3f}:offset={d * 0.1:.3f}[v]"
        if req.generate_audio:
            cmd += ["-f", "lavfi", "-t", f"{d}", "-i", "anullsrc=r=48000:cl=stereo"]
        cmd += ["-filter_complex", filt, "-map", "[v]"]
        if req.generate_audio:
            cmd += ["-map", "2:a", "-c:a", "aac"]
        cmd += ["-t", f"{d}", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise ProviderError(f"mock ffmpeg failed: {result.stderr.strip()}")


# ---------- tiny dependency-free PNG writer ----------

def _color_for(key: str) -> tuple[int, int, int]:
    h = hashlib.sha256(key.encode()).digest()
    return h[0], h[1], h[2]


def _solid_png(width: int, height: int, rgb: tuple[int, int, int], text: dict[str, str] | None = None) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    row = b"\x00" + bytes(rgb) * width
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    for k, v in (text or {}).items():
        out += chunk(b"tEXt", k.encode("latin-1", "replace") + b"\x00" + v.encode("latin-1", "replace"))
    out += chunk(b"IDAT", zlib.compress(row * height, 6)) + chunk(b"IEND", b"")
    return out


def _is_local(uri: str) -> bool:
    return "://" not in uri and Path(uri).exists()
