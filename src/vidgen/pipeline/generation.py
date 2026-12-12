"""Runs the image/video generations of a stage: one Generation row per item, provider calls in parallel,
outputs imported into media storage. A failed call is retried up to `max_generation_attempts` times.

DB work happens before and after the concurrent provider calls, never during them, so one SQLAlchemy
session can be used safely.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import tempfile
import time
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from vidgen.domain import Generation, GenerationKind, GenerationStatus, MediaFile
from vidgen.providers import CapabilityError, ImageRequest, JobState, JobStatus, ProviderError, VideoRequest

from .context import StageContext

log = logging.getLogger(__name__)


class StageFailed(RuntimeError):
    pass


@dataclass
class GenJob:
    subject_type: str  # character | prop | location | keyframe | shot
    subject_id: uuid.UUID
    request: ImageRequest | VideoRequest
    on_success: Callable[[MediaFile], None]
    input_media_ids: list[uuid.UUID] = field(default_factory=list)


async def run_generations(ctx: StageContext, jobs: list[GenJob]) -> None:
    if not jobs:
        return
    gens = []
    for job in jobs:
        req = job.request
        gen = Generation(
            id=uuid.uuid4(), pipeline_run_id=ctx.run.id, subject_type=job.subject_type, subject_id=job.subject_id,
            kind=GenerationKind.IMAGE if isinstance(req, ImageRequest) else GenerationKind.VIDEO,
            provider=ctx.deps.registry.provider_for(req.model_id).name, model_id=req.model_id, prompt=req.prompt,
            params=_params(req), input_media_ids=[str(m) for m in job.input_media_ids],
            status=GenerationStatus.RUNNING)
        ctx.session.add(gen)
        gens.append(gen)
        log.debug("generation request %s %s → %s/%s\n--- prompt ---\n%s\n--- params ---\n%s\n--- input media ---\n%s",
                  job.subject_type, job.subject_id, gen.provider, req.model_id, req.prompt,
                  json.dumps(gen.params, indent=2), gen.input_media_ids)
    ctx.commit()  # make "running" visible to other readers

    sem = asyncio.Semaphore(ctx.deps.config.max_parallel_generations)
    results = await asyncio.gather(*(_call(ctx, job.request, sem) for job in jobs))
    failures = []
    for job, gen, (status, attempts, latency_ms, error) in zip(jobs, gens, results, strict=True):
        gen.attempts, gen.latency_ms = attempts, latency_ms
        if status is not None:
            gen.provider_job_id, gen.cost = status.job_id, status.cost
            ctx.run.actual_cost = (ctx.run.actual_cost or 0.0) + (status.cost or 0.0)
        if status is not None and status.state == JobState.SUCCEEDED and status.outputs:
            try:
                media = _import_output(ctx, job, status)
            except Exception as exc:  # noqa: BLE001 - recorded, the stage fails below
                error = f"could not import output: {exc}"
            else:
                gen.status, gen.output_media_id = GenerationStatus.SUCCEEDED, media.id
                job.on_success(media)
                log.info("generation %s %s → %s ok: %s attempt(s), cost %s, %d ms, media %s (%s)",
                         job.subject_type, job.subject_id, gen.model_id, attempts, gen.cost, latency_ms,
                         media.id, media.storage_uri)
                continue
        gen.status = GenerationStatus.MODERATED if status and status.state == JobState.MODERATED \
            else GenerationStatus.FAILED
        gen.error = error or (status.error if status else None) or "generation failed"
        failures.append(gen.error)
        log.warning("generation %s %s → %s %s: %s", job.subject_type, job.subject_id, gen.model_id,
                    gen.status.value, gen.error)
    ctx.commit()
    if failures:
        raise StageFailed(f"{len(failures)} of {len(jobs)} generations failed: {failures[0]}")


async def _call(ctx: StageContext, request, sem: asyncio.Semaphore) -> tuple[JobStatus | None, int, int, str | None]:
    """Submit and poll, retrying transient failures. Returns (status, attempts, latency_ms, error)."""
    cfg = ctx.deps.config
    provider = ctx.deps.registry.provider_for(request.model_id)
    started = time.monotonic()
    error, status, attempts = None, None, 0
    async with sem:
        for attempts in range(1, cfg.max_generation_attempts + 1):
            try:
                job_id = await provider.submit(request)
                deadline = time.monotonic() + cfg.provider_timeout_s
                while True:
                    status = await provider.get_status(job_id)
                    if status.state.is_terminal:
                        break
                    if time.monotonic() > deadline:
                        raise ProviderError("timed out", retryable=True)
                    await asyncio.sleep(cfg.poll_interval_s)
            except CapabilityError as exc:
                return None, attempts, _ms(started), f"capability error: {exc}"
            except ProviderError as exc:
                error, status = str(exc), None
                if not exc.retryable:
                    break
                continue
            if status.state == JobState.SUCCEEDED:
                return status, attempts, _ms(started), None
            error = status.error
            if status.state == JobState.MODERATED or not status.retryable:
                break
    return status, attempts, _ms(started), error


def _import_output(ctx: StageContext, job: GenJob, status: JobStatus) -> MediaFile:
    out = status.outputs[0]
    src = _materialize(out.uri, ctx.deps.media.store.scratch_dir())
    return ctx.deps.media.import_file(
        ctx.session, src, project_id=ctx.project.id, mime_type=out.mime_type, category=job.subject_type,
        width=out.width, height=out.height, duration_s=out.duration_s,
        fps=(ctx.render.fps if isinstance(job.request, VideoRequest) else None), has_audio=out.has_audio)


def _materialize(uri: str, scratch: Path) -> Path:
    """Provider outputs are local files (mock) or URLs (hosted providers). Return a local file we own."""
    if uri.startswith(("http://", "https://")):
        fd, tmp = tempfile.mkstemp(dir=scratch)
        with urllib.request.urlopen(uri, timeout=300) as resp, open(fd, "wb") as f:  # noqa: S310
            shutil.copyfileobj(resp, f)
        return Path(tmp)
    path = Path(uri)
    copy = scratch / f"{uuid.uuid4().hex}{''.join(path.suffixes)}"
    shutil.copy2(path, copy)
    return copy


def _params(req: ImageRequest | VideoRequest) -> dict:
    params = {"aspect_ratio": req.aspect_ratio, "resolution": req.resolution, "seed": req.seed,
              "negative_prompt": req.negative_prompt, "reference_count": len(req.reference_images)}
    if isinstance(req, VideoRequest):
        params.update(duration_s=req.duration_s, generate_audio=req.generate_audio)
    return params


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)
