"""An image for every character, prop and location that has none."""

from __future__ import annotations

from vidgen.domain import StyleGuide
from vidgen.providers import ImageRequest

from ..context import StageContext
from ..generation import GenJob, run_generations

FRAMING = {
    "character": "Character reference sheet: full body, front view, neutral pose, plain light-grey background.",
    "prop": "Prop reference: the object alone, centered, plain light-grey background, studio lighting.",
    "location": "Location reference: wide establishing view, no people.",
}


def design_prompt(style: StyleGuide, kind: str, row, note: str | None = None) -> str:
    attrs = "; ".join(f"{k}: {v}" for k, v in (row.attributes or {}).items())
    parts = [FRAMING[kind], f"{row.name}: {row.description}", f"Details: {attrs}." if attrs else "",
             f"Style: {style.visual_style}." if style.visual_style else "",
             f"Palette: {style.color_palette}." if style.color_palette else "",
             f"Era: {style.era}." if style.era else "",
             f"Avoid: {style.negative_style}." if style.negative_style else "",
             f"Note: {note}" if note else ""]
    return " ".join(p for p in parts if p)


async def run(ctx: StageContext) -> bool:
    model = ctx.image_model
    aspect = "1:1" if not model.aspect_ratios or "1:1" in model.aspect_ratios else ctx.render.aspect_ratio
    jobs = []
    for kind, row in ctx.designs():
        if row.image_media_id and not ctx.feedback:
            continue
        if ctx.feedback or not row.image_prompt:
            row.image_prompt = design_prompt(ctx.style, kind, row, ctx.feedback)
        jobs.append(GenJob(kind, row.id, ImageRequest(
            model_id=model.model_id, prompt=row.image_prompt, aspect_ratio=aspect,
            resolution=model.resolutions[0] if model.resolutions else "1K"), on_success=_done(ctx, kind, row)))
    await run_generations(ctx, jobs)
    return bool(jobs)


def _done(ctx: StageContext, kind: str, row):
    def apply(media):
        row.image_media_id = media.id
        ctx.publish("artifact.ready", {"artifact": kind, "id": row.id, "key": row.key, "media_id": media.id})
    return apply
