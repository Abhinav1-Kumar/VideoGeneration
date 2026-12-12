"""Clips: the Motion Director writes missing motion prompts, then every shot without a clip is animated
between its start and end keyframes."""

from __future__ import annotations

from vidgen.agents.schemas import MotionInput, MotionShotInput
from vidgen.domain import MediaFile
from vidgen.providers import MediaRef, VideoRequest

from ..changes import clear_clip, clip_notes
from ..context import StageContext
from ..generation import GenJob, run_generations


async def run(ctx: StageContext) -> bool:
    shots, frames = ctx.shots(), {k.position: k for k in ctx.keyframes()}
    if ctx.feedback:  # "request changes" at the final review: re-animate every shot with the comment
        for shot in shots:
            clear_clip(shot)
    await _motion_prompts(ctx, shots, frames)

    model, render = ctx.video_model, ctx.render
    jobs = []
    for shot in shots:
        if shot.clip_media_id:
            continue
        start = ctx.session.get(MediaFile, frames[shot.position].image_media_id)
        end = ctx.session.get(MediaFile, frames[shot.position + 1].image_media_id)
        jobs.append(GenJob("shot", shot.id, VideoRequest(
            model_id=model.model_id, prompt=shot.motion_prompt,
            start_frame=MediaRef(str(ctx.deps.media.local_path(start)), start.mime_type),
            end_frame=MediaRef(str(ctx.deps.media.local_path(end)), end.mime_type),
            duration_s=shot.duration_s, resolution=render.resolution, aspect_ratio=render.aspect_ratio,
            generate_audio=render.generate_audio, negative_prompt=ctx.style.negative_style or None),
            on_success=_done(ctx, shot), input_media_ids=[start.id, end.id]))
    await run_generations(ctx, jobs)
    return bool(jobs)


async def _motion_prompts(ctx: StageContext, shots, frames) -> None:
    todo = [s for s in shots if not s.motion_prompt]
    if not todo:
        return
    notes = clip_notes(ctx.screenplay)
    out = await ctx.deps.agent_runner.run(ctx.session, ctx.deps.agents.motion_director, MotionInput(
        generate_audio=ctx.render.generate_audio, style_guide=ctx.style.model_dump(), feedback=ctx.feedback,
        shots=[MotionShotInput(number=s.position + 1, description=s.description, camera=s.camera,
                               duration_s=s.duration_s, start_frame=frames[s.position].description,
                               end_frame=frames[s.position + 1].description, note=notes.get(s.position + 1))
               for s in todo]), run=ctx.run)
    by_number = {m.number: m.motion_prompt for m in out.shots}
    for shot in todo:
        shot.motion_prompt = by_number[shot.position + 1]
    ctx.session.flush()


def _done(ctx: StageContext, shot):
    def apply(media):
        shot.clip_media_id = media.id
        ctx.publish("artifact.ready", {"artifact": "clip", "id": shot.id, "position": shot.position,
                                       "media_id": media.id})
    return apply
