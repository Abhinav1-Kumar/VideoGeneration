from __future__ import annotations

import re

from .base import Agent
from .schemas import ChangePlan, ClipRedo, DesignEdit, EditorInput, FrameRedo, ShotEdit

MOTION_ONLY = re.compile(r"\b(slow(er)?|fast(er)?|speed|pace|pan|zoom|tilt|dolly|camera|motion|move(ment)?)\b", re.I)
SHOT_REF = re.compile(r"\bshot\s+(\d+)\b", re.I)
FRAME_REF = re.compile(r"\bframe\s+(\d+)\b", re.I)
AT_CLOCK = re.compile(r"\b(\d+):(\d{2})\b")
AT_SECONDS = re.compile(r"\bat\s+(\d+(?:\.\d+)?)\s*s(?:ec(?:ond)?s?)?\b", re.I)
WORD = re.compile(r"[a-z]{4,}")


class ScreenplayEditorAgent(Agent[EditorInput, ChangePlan]):
    """Turns a change request on a finished video into the smallest set of edits to its screenplay."""

    name = "screenplay_editor"
    input_schema = EditorInput
    output_schema = ChangePlan

    def mock(self, inp: EditorInput) -> ChangePlan:
        text = inp.request.strip().rstrip(".")
        if inp.feedback:
            text = f"{text} ({inp.feedback})"
        plan = ChangePlan(summary="", shot_edits=[], design_edits=[], frame_redos=[], clip_redos=[])
        if (m := FRAME_REF.search(text)) and int(m.group(1)) <= len(inp.shots):
            plan.frame_redos.append(FrameRedo(position=int(m.group(1)), note=text))
            plan.summary = f"Redraw frame {m.group(1)}: {text}"
            return plan
        lowered = text.lower()
        for d in (*inp.characters, *inp.props, *inp.locations):
            if d.key.replace("_", " ") in lowered or d.name.lower() in lowered:
                plan.design_edits.append(DesignEdit(key=d.key, description=f"{d.description} {text}."))
                plan.summary = f"Change {d.name} everywhere it appears: {text}"
                return plan
        number = self._shot(inp, text)
        shot = inp.shots[number - 1]
        if MOTION_ONLY.search(text):
            plan.clip_redos.append(ClipRedo(shot_number=number, note=text))
            plan.summary = f"Re-animate shot {number}: {text}"
        else:
            plan.shot_edits.append(ShotEdit(shot_number=number, description=f"{shot.description} {text}.",
                                            camera=shot.camera, lighting=shot.lighting, duration_s=shot.duration_s))
            plan.summary = f"Rewrite shot {number}: {text}"
        return plan

    @staticmethod
    def _shot(inp: EditorInput, text: str) -> int:
        if (m := SHOT_REF.search(text)) and 1 <= int(m.group(1)) <= len(inp.shots):
            return int(m.group(1))
        at = None
        if m := AT_CLOCK.search(text):
            at = int(m.group(1)) * 60 + int(m.group(2))
        elif m := AT_SECONDS.search(text):
            at = float(m.group(1))
        if at is not None:
            for s in reversed(inp.shots):
                if s.starts_at_s <= at:
                    return s.number
        words = set(WORD.findall(text.lower()))
        overlaps = [len(words & set(WORD.findall(s.description.lower()))) for s in inp.shots]
        return overlaps.index(max(overlaps)) + 1

    def validate(self, inp: EditorInput, out: ChangePlan) -> str | None:
        n = len(inp.shots)
        if not (out.shot_edits or out.design_edits or out.frame_redos or out.clip_redos):
            return "the plan changes nothing; include at least one edit"
        numbers = [e.shot_number for e in out.shot_edits] + [c.shot_number for c in out.clip_redos]
        if any(not 1 <= x <= n for x in numbers):
            return f"shot numbers must be between 1 and {n}"
        if len({e.shot_number for e in out.shot_edits}) != len(out.shot_edits):
            return "edit each shot at most once"
        known = {d.key for d in (*inp.characters, *inp.props, *inp.locations)}
        if unknown := sorted({e.key for e in out.design_edits} - known):
            return f"unknown keys: {unknown}; known: {sorted(known)}"
        if any(not 0 <= f.position <= n for f in out.frame_redos):
            return f"frame positions must be between 0 and {n}"
        allowed = inp.allowed_shot_durations_s
        if allowed and any(e.duration_s not in allowed for e in out.shot_edits):
            return f"shot durations must be one of {allowed}"
        return None
