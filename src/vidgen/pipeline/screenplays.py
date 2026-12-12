"""Reading, writing and copying a screenplay version and its rows (shots, characters, props, locations,
keyframes). Shared by the pipeline stages and the core service."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from vidgen.agents import snap_duration
from vidgen.agents.schemas import (
    Attribute,
    CastOut,
    DesignOut,
    FrameSummary,
    NumberedShot,
    ScreenplayDoc,
    ShotOut,
)
from vidgen.domain import (
    DESIGN_TABLES,
    Character,
    Keyframe,
    Location,
    Prop,
    Screenplay,
    Shot,
    ShotCharacter,
    ShotProp,
    Transition,
)


def shots_of(session: Session, sp_id) -> list[Shot]:
    return list(session.scalars(select(Shot).where(Shot.screenplay_id == sp_id).order_by(Shot.position)))


def keyframes_of(session: Session, sp_id) -> list[Keyframe]:
    return list(session.scalars(select(Keyframe).where(Keyframe.screenplay_id == sp_id).order_by(Keyframe.position)))


def designs_of(session: Session, sp_id, kind: str) -> list[Any]:
    table = DESIGN_TABLES[kind]
    return list(session.scalars(select(table).where(table.screenplay_id == sp_id).order_by(table.created_at, table.key)))


def designs_by_key(session: Session, sp_id) -> dict[str, tuple[str, Any]]:
    return {row.key: (kind, row) for kind in DESIGN_TABLES for row in designs_of(session, sp_id, kind)}


def cast_of(session: Session, shot: Shot) -> tuple[list[tuple[Character, str]], list[tuple[Prop, str]], Location | None]:
    chars = [(session.get(Character, link.character_id), link.note) for link in session.scalars(
        select(ShotCharacter).where(ShotCharacter.shot_id == shot.id).order_by(ShotCharacter.id))]
    props = [(session.get(Prop, link.prop_id), link.note) for link in session.scalars(
        select(ShotProp).where(ShotProp.shot_id == shot.id).order_by(ShotProp.id))]
    return chars, props, session.get(Location, shot.location_id) if shot.location_id else None


def shot_keys(session: Session, shot: Shot) -> set[str]:
    chars, props, place = cast_of(session, shot)
    return {c.key for c, _ in chars} | {p.key for p, _ in props} | ({place.key} if place else set())


# ----------------------------------------------------------------------------- as agent documents


def _design_out(row) -> DesignOut:
    return DesignOut(key=row.key, name=row.name, description=row.description,
                     attributes=[Attribute(name=k, value=str(v)) for k, v in (row.attributes or {}).items()])


def _shot_out(session: Session, shot: Shot) -> ShotOut:
    chars, props, place = cast_of(session, shot)
    return ShotOut(label=shot.label, description=shot.description, camera=shot.camera, lighting=shot.lighting,
                   duration_s=shot.duration_s, transition_out=shot.transition_out.value,
                   location_key=place.key if place else None,
                   characters=[CastOut(key=c.key, note=n) for c, n in chars],
                   props=[CastOut(key=p.key, note=n) for p, n in props])


def to_doc(session: Session, sp: Screenplay) -> ScreenplayDoc:
    return ScreenplayDoc(
        title=sp.title, logline=sp.logline, synopsis=sp.synopsis,
        characters=[_design_out(r) for r in designs_of(session, sp.id, "character")],
        props=[_design_out(r) for r in designs_of(session, sp.id, "prop")],
        locations=[_design_out(r) for r in designs_of(session, sp.id, "location")],
        shots=[_shot_out(session, s) for s in shots_of(session, sp.id)],
    )


def numbered_shots(session: Session, sp: Screenplay) -> list[NumberedShot]:
    out, t = [], 0.0
    for shot in shots_of(session, sp.id):
        out.append(NumberedShot(**_shot_out(session, shot).model_dump(), number=shot.position + 1, starts_at_s=t))
        t += shot.duration_s
    return out


def frame_summaries(session: Session, sp: Screenplay) -> list[FrameSummary]:
    return [FrameSummary(position=k.position, description=k.description)
            for k in keyframes_of(session, sp.id) if k.description]


# ----------------------------------------------------------------------------- writing and copying


def clear(session: Session, sp: Screenplay) -> None:
    """Delete every row of this version (before rewriting or re-copying it)."""
    shot_ids = [s.id for s in shots_of(session, sp.id)]
    if shot_ids:
        session.execute(delete(ShotCharacter).where(ShotCharacter.shot_id.in_(shot_ids)))
        session.execute(delete(ShotProp).where(ShotProp.shot_id.in_(shot_ids)))
    session.execute(delete(Shot).where(Shot.screenplay_id == sp.id))
    session.execute(delete(Keyframe).where(Keyframe.screenplay_id == sp.id))
    for table in DESIGN_TABLES.values():
        session.execute(delete(table).where(table.screenplay_id == sp.id))
    session.flush()


def write_doc(session: Session, sp: Screenplay, doc: ScreenplayDoc, allowed: list[float]) -> None:
    """Replace this version's rows with the screenplay document (the Screenwriter's output)."""
    clear(session, sp)
    sp.title, sp.logline, sp.synopsis = doc.title, doc.logline, doc.synopsis
    rows: dict[str, Any] = {}
    for kind, items in (("character", doc.characters), ("prop", doc.props), ("location", doc.locations)):
        for d in items:
            row = DESIGN_TABLES[kind](screenplay_id=sp.id, key=d.key, name=d.name, description=d.description,
                                      attributes={a.name: a.value for a in d.attributes})
            session.add(row)
            rows[d.key] = row
    session.flush()
    for position, s in enumerate(doc.shots):
        shot = Shot(screenplay_id=sp.id, position=position, label=s.label or f"Shot {position + 1}",
                    description=s.description, camera=s.camera, lighting=s.lighting,
                    duration_s=snap_duration(s.duration_s, allowed), transition_out=Transition(s.transition_out),
                    location_id=rows[s.location_key].id if s.location_key else None)
        session.add(shot)
        session.flush()
        for c in s.characters:
            session.add(ShotCharacter(shot_id=shot.id, character_id=rows[c.key].id, note=c.note))
        for p in s.props:
            session.add(ShotProp(shot_id=shot.id, prop_id=rows[p.key].id, note=p.note))
    session.flush()


def copy_rows(session: Session, src: Screenplay, dst: Screenplay) -> None:
    """Copy every row of `src` into `dst` (a new version), keeping images and clips: nothing is regenerated
    unless a change clears it. Each copy's parent_id is the row it came from."""
    dst.title, dst.logline, dst.synopsis = src.title, src.logline, src.synopsis
    new_ids: dict[Any, Any] = {}
    for table in DESIGN_TABLES.values():
        for row in session.scalars(select(table).where(table.screenplay_id == src.id)):
            copy = table(screenplay_id=dst.id, parent_id=row.id, key=row.key, name=row.name,
                         description=row.description, attributes=dict(row.attributes or {}),
                         image_prompt=row.image_prompt, image_media_id=row.image_media_id)
            session.add(copy)
            session.flush()
            new_ids[row.id] = copy.id
    for shot in shots_of(session, src.id):
        copy = Shot(screenplay_id=dst.id, position=shot.position, parent_id=shot.id, label=shot.label,
                    description=shot.description, camera=shot.camera, lighting=shot.lighting,
                    duration_s=shot.duration_s, transition_out=shot.transition_out,
                    location_id=new_ids.get(shot.location_id), motion_prompt=shot.motion_prompt,
                    clip_media_id=shot.clip_media_id)
        session.add(copy)
        session.flush()
        for link in session.scalars(select(ShotCharacter).where(ShotCharacter.shot_id == shot.id)):
            session.add(ShotCharacter(shot_id=copy.id, character_id=new_ids[link.character_id], note=link.note))
        for link in session.scalars(select(ShotProp).where(ShotProp.shot_id == shot.id)):
            session.add(ShotProp(shot_id=copy.id, prop_id=new_ids[link.prop_id], note=link.note))
    for kf in keyframes_of(session, src.id):
        session.add(Keyframe(screenplay_id=dst.id, position=kf.position, parent_id=kf.id, description=kf.description,
                             prompt=kf.prompt, element_keys=list(kf.element_keys or []),
                             image_media_id=kf.image_media_id))
    session.flush()
