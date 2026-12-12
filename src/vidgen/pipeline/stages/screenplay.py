"""Screenplay stage. First request: the Screenwriter writes the screenplay. Change: the version starts as a
copy of its parent and the Screenplay Editor decides what changes; only that is cleared for regeneration."""

from __future__ import annotations

from vidgen.agents.schemas import ChangePlan, EditorInput, ScreenwriterInput
from vidgen.domain import Brief, Screenplay

from ..changes import apply_plan, estimate_cost, remaining_work
from ..context import StageContext
from ..screenplays import clear, copy_rows, frame_summaries, numbered_shots, to_doc, write_doc


async def run(ctx: StageContext) -> bool:
    if ctx.screenplay.parent_id is None:
        await _write(ctx)
    else:
        await _edit(ctx)
    cfg = ctx.deps.config
    ctx.run.est_cost = estimate_cost(ctx.session, ctx.screenplay, ctx.deps.registry, cfg.default_image_model,
                                     cfg.default_video_model)
    return True


def _allowed(ctx: StageContext) -> list[float]:
    return [float(d) for d in ctx.video_model.durations_s]


async def _write(ctx: StageContext) -> None:
    sp = ctx.screenplay
    has_rows = bool(ctx.shots())
    if has_rows and not ctx.feedback:
        return  # resumed after a crash: already written
    brief = ctx.session.get(Brief, sp.brief_id)
    doc = await ctx.deps.agent_runner.run(ctx.session, ctx.deps.agents.screenwriter, ScreenwriterInput(
        request=brief.text, target_duration_s=ctx.video.target_duration_s, allowed_shot_durations_s=_allowed(ctx),
        style_guide=ctx.style.model_dump(), feedback=ctx.feedback,
        previous=to_doc(ctx.session, sp) if has_rows else None), run=ctx.run)
    write_doc(ctx.session, sp, doc, _allowed(ctx))
    ctx.publish("stage.progress", {"shots": len(doc.shots), "characters": len(doc.characters),
                                   "props": len(doc.props), "locations": len(doc.locations)})


async def _edit(ctx: StageContext) -> None:
    sp = ctx.screenplay
    if sp.change_plan and not ctx.feedback:
        return  # resumed after a crash: already planned
    previous = ChangePlan.model_validate(sp.change_plan["plan"]) if sp.change_plan else None
    clear(ctx.session, sp)  # (re)start from an exact copy of the parent
    copy_rows(ctx.session, ctx.session.get(Screenplay, sp.parent_id), sp)
    brief = ctx.session.get(Brief, sp.brief_id)
    doc = to_doc(ctx.session, sp)
    plan = await ctx.deps.agent_runner.run(ctx.session, ctx.deps.agents.screenplay_editor, EditorInput(
        request=brief.text, title=doc.title, logline=doc.logline, synopsis=doc.synopsis,
        characters=doc.characters, props=doc.props, locations=doc.locations,
        shots=numbered_shots(ctx.session, sp), keyframes=frame_summaries(ctx.session, sp),
        allowed_shot_durations_s=_allowed(ctx), feedback=ctx.feedback, previous_plan=previous), run=ctx.run)
    apply_plan(ctx.session, sp, plan, _allowed(ctx))
    sp.change_plan = {"plan": plan.model_dump(mode="json"), "work": remaining_work(ctx.session, sp)}
    ctx.publish("stage.progress", {"summary": plan.summary, "work": sp.change_plan["work"]})
