"""Applying a Screenplay Editor plan to a copied screenplay version, and estimating what is left to generate.

An edit clears exactly what must be regenerated (docs/FINAL_STATE.md, section 3); the stages then fill the
gaps. Clearing is the only mechanism: a row with no image, clip or description is produced again.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from vidgen.agents import snap_duration
from vidgen.agents.schemas import ChangePlan
from vidgen.domain import RenderSettings, Screenplay
from vidgen.providers import ProviderRegistry

from .screenplays import designs_by_key, designs_of, keyframes_of, shot_keys, shots_of


def clear_clip(shot) -> None:
    shot.clip_media_id = None
    shot.motion_prompt = None


def clear_frame(session: Session, sp: Screenplay, position: int, *, replan: bool, note: str | None = None) -> None:
    """Redraw frame `position` (and re-plan its description when `replan`). Both shots that share it lose
    their clips, since they must be animated from the new frame."""
    frames = {k.position: k for k in keyframes_of(session, sp.id)}
    kf = frames.get(position)
    if kf is not None:
        kf.image_media_id = None
        if replan:
            kf.description, kf.prompt, kf.element_keys = "", "", []
        elif note:
            kf.prompt = f"{kf.prompt} {note}".strip()
    for shot in shots_of(session, sp.id):
        if shot.position in (position - 1, position):
            clear_clip(shot)


def clear_design(session: Session, sp: Screenplay, key: str) -> None:
    """A changed character, prop or location: new image, and every shot showing it gets new frames."""
    _, row = designs_by_key(session, sp.id)[key]
    row.image_media_id, row.image_prompt = None, None
    for shot in shots_of(session, sp.id):
        if key in shot_keys(session, shot):
            clear_frame(session, sp, shot.position, replan=True)
            clear_frame(session, sp, shot.position + 1, replan=True)


def apply_plan(session: Session, sp: Screenplay, plan: ChangePlan, allowed: list[float]) -> None:
    shots = shots_of(session, sp.id)
    for edit in plan.shot_edits:
        shot = shots[edit.shot_number - 1]
        shot.description, shot.camera, shot.lighting = edit.description, edit.camera, edit.lighting
        shot.duration_s = snap_duration(edit.duration_s, allowed)
        clear_frame(session, sp, shot.position, replan=True)
        clear_frame(session, sp, shot.position + 1, replan=True)
    for edit in plan.design_edits:
        _, row = designs_by_key(session, sp.id)[edit.key]
        row.description = edit.description
        clear_design(session, sp, edit.key)
    for redo in plan.frame_redos:
        clear_frame(session, sp, redo.position, replan=False, note=redo.note)
    for redo in plan.clip_redos:
        clear_clip(shots[redo.shot_number - 1])
    session.flush()


def clip_notes(sp: Screenplay) -> dict[int, str]:
    """Shot number → note, from the clip redos of this version's change plan."""
    plan = (sp.change_plan or {}).get("plan") or {}
    return {r["shot_number"]: r["note"] for r in plan.get("clip_redos", [])}


def remaining_work(session: Session, sp: Screenplay) -> dict:
    """What is still to be generated for this version."""
    shots = shots_of(session, sp.id)
    frames = {k.position: k for k in keyframes_of(session, sp.id)}
    designs = [row for kind in ("character", "prop", "location") for row in designs_of(session, sp.id, kind)]
    frames_needed = sum(1 for i in range(len(shots) + 1) if i not in frames or not frames[i].image_media_id)
    todo = [s for s in shots if not s.clip_media_id]
    return {"designs": sum(1 for d in designs if not d.image_media_id), "keyframes": frames_needed,
            "clips": len(todo), "clip_seconds": sum(s.duration_s for s in todo)}


def estimate_cost(session: Session, sp: Screenplay, registry: ProviderRegistry, image_model: str,
                  video_model: str) -> float | None:
    """Estimated cost of what is still to be generated (None if a model has no price)."""
    render = RenderSettings.model_validate(sp.render_settings)
    work = remaining_work(session, sp)
    image = registry.capabilities(render.image_model or image_model)
    video = registry.capabilities(render.video_model or video_model)
    per_image = image.estimate_cost(n=1)
    costs = [per_image * (work["designs"] + work["keyframes"]) if per_image is not None else None]
    costs += [video.estimate_cost(duration_s=s.duration_s, with_audio=render.generate_audio)
              for s in shots_of(session, sp.id) if not s.clip_media_id]
    return None if any(c is None for c in costs) else round(sum(costs), 4)
