"""Joins the shots' clips, in order, into the final video of this screenplay version."""

from __future__ import annotations

from vidgen.domain import MediaFile
from vidgen.media import ClipInput, pick_assembler
from vidgen.providers.base import dimensions

from ..context import StageContext


async def run(ctx: StageContext) -> bool:
    frames = {k.position: k for k in ctx.keyframes()}
    inputs, clip_ids = [], []
    for shot in ctx.shots():
        media = ctx.session.get(MediaFile, shot.clip_media_id)
        inputs.append(ClipInput(
            shot_id=str(shot.id), path=ctx.deps.media.local_path(media), mime_type=media.mime_type,
            planned_duration_s=shot.duration_s, has_audio=media.has_audio,
            start_keyframe_media_id=str(frames[shot.position].image_media_id),
            end_keyframe_media_id=str(frames[shot.position + 1].image_media_id),
            transition_out=shot.transition_out.value))
        clip_ids.append(str(media.id))
    render = ctx.render
    width, height = dimensions(render.resolution, render.aspect_ratio)
    result = pick_assembler(inputs).assemble(inputs, clip_ids, ctx.deps.media.store.scratch_dir(), width=width,
                                             height=height, fps=render.fps, with_audio=render.generate_audio)
    media = ctx.deps.media.import_file(
        ctx.session, result.path, project_id=ctx.project.id, mime_type=result.mime_type, category="final",
        width=result.width, height=result.height, duration_s=result.duration_s, fps=result.fps,
        has_audio=result.has_audio)
    ctx.screenplay.final_media_id = media.id
    ctx.screenplay.timeline = [{**entry, "position": i} for i, entry in enumerate(result.timeline)]
    ctx.publish("artifact.ready", {"artifact": "video", "id": ctx.screenplay.id, "media_id": media.id,
                                   "duration_s": result.duration_s})
    return True
