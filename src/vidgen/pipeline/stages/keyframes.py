"""Keyframes: N+1 boundary frames for N shots. The Keyframe Director describes the frames that have no
description; then each frame without an image is drawn with the images of what it shows."""

from __future__ import annotations

from vidgen.agents.schemas import DesignRef, KeyframeInput
from vidgen.domain import Keyframe, MediaFile
from vidgen.providers import ImageRequest, MediaRef

from ..changes import estimate_cost
from ..context import StageContext
from ..generation import GenJob, run_generations
from ..screenplays import frame_summaries, numbered_shots

IMAGE_RES_FOR_VIDEO = {"1080p": "2K", "4k": "4K"}  # keyframe image resolution for a video resolution


async def run(ctx: StageContext) -> bool:
    frames = _ensure_rows(ctx)
    if ctx.feedback:  # "request changes" at the keyframe review: re-plan and redraw every frame
        for kf in frames:
            kf.description, kf.prompt, kf.element_keys, kf.image_media_id = "", "", [], None
    planned = await _plan(ctx, frames)
    jobs = _draw(ctx, frames)
    await run_generations(ctx, jobs)
    cfg = ctx.deps.config
    ctx.run.est_cost = estimate_cost(ctx.session, ctx.screenplay, ctx.deps.registry, cfg.default_image_model,
                                     cfg.default_video_model)
    return bool(planned or jobs)


def _ensure_rows(ctx: StageContext) -> list[Keyframe]:
    n = len(ctx.shots())
    existing = {k.position: k for k in ctx.keyframes()}
    for position, kf in existing.items():
        if position > n:
            ctx.session.delete(kf)
    for position in range(n + 1):
        if position not in existing:
            ctx.session.add(Keyframe(screenplay_id=ctx.screenplay.id, position=position))
    ctx.session.flush()
    return ctx.keyframes()


async def _plan(ctx: StageContext, frames: list[Keyframe]) -> bool:
    todo = [kf.position for kf in frames if not kf.description]
    if not todo:
        return False
    out = await ctx.deps.agent_runner.run(ctx.session, ctx.deps.agents.keyframe_director, KeyframeInput(
        aspect_ratio=ctx.render.aspect_ratio, style_guide=ctx.style.model_dump(),
        shots=numbered_shots(ctx.session, ctx.screenplay),
        designs=[DesignRef(key=row.key, kind=kind, name=row.name, description=row.description)
                 for kind, row in ctx.designs()],
        existing=frame_summaries(ctx.session, ctx.screenplay), plan_positions=todo, feedback=ctx.feedback),
        run=ctx.run)
    by_position = {k.position: k for k in out.keyframes}
    for kf in frames:
        if kf.position in by_position:
            planned = by_position[kf.position]
            kf.description, kf.prompt, kf.element_keys = planned.description, planned.prompt, planned.element_keys
            kf.image_media_id = None
    ctx.session.flush()
    return True


def _draw(ctx: StageContext, frames: list[Keyframe]) -> list[GenJob]:
    model = ctx.image_model
    resolution = IMAGE_RES_FOR_VIDEO.get(ctx.render.resolution, "1K")
    if model.resolutions and resolution not in model.resolutions:
        resolution = model.resolutions[0]
    images = {row.key: row.image_media_id for _, row in ctx.designs() if row.image_media_id}
    jobs = []
    for kf in frames:
        if kf.image_media_id:
            continue
        refs, ref_ids = [], []
        for key in kf.element_keys:
            media = ctx.session.get(MediaFile, images[key]) if key in images else None
            if media is not None:
                refs.append(MediaRef(str(ctx.deps.media.local_path(media)), media.mime_type))
                ref_ids.append(media.id)
        refs, ref_ids = refs[: model.max_reference_images], ref_ids[: model.max_reference_images]
        jobs.append(GenJob("keyframe", kf.id, ImageRequest(
            model_id=model.model_id, prompt=kf.prompt, aspect_ratio=ctx.render.aspect_ratio, resolution=resolution,
            reference_images=tuple(refs), negative_prompt=ctx.style.negative_style or None),
            on_success=_done(ctx, kf), input_media_ids=ref_ids))
    return jobs


def _done(ctx: StageContext, kf: Keyframe):
    def apply(media):
        kf.image_media_id = media.id
        ctx.publish("artifact.ready", {"artifact": "keyframe", "id": kf.id, "position": kf.position,
                                       "media_id": media.id})
    return apply
