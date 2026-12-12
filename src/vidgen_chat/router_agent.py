"""Intent router: turns a chat message into one core command (or just a reply).

It is a single structured LLM call (vidgen.llm), not a tool loop: the set of actions is small and
fixed, which keeps it cheap and predictable. The mock decides with keyword rules, for offline use.
"""

from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel

from vidgen.llm import LLMClient, LLMRequest

SYSTEM_PROMPT = """You are the assistant inside a video-generation app. The user chats with you about ONE video.
Production runs through four reviews: screenplay (shots, characters, props, locations) → designs (their
images) → keyframes (the storyboard) → final (the video). At each review the user can approve, or ask for changes.

Decide the single action that best serves the user's latest message, given the conversation state:
- create_video: the video doesn't exist yet and the user described what they want. Put the full description in
  `description` (keep their words and details) and the target length in seconds in `target_duration_s` if they
  gave one, else null.
- approve: the user accepts what is under review.
- request_changes: the user wants changes to what is under review. Put the change request in `comment`.
- edit_shot: only at the screenplay review, when the user gives an exact new text for one shot. `shot_number` is
  1-based; `new_description` is the new paragraph.
- regenerate_keyframe: only at the keyframes review, when the user wants one frame redone. `keyframe_number` is
  0-based as shown in the storyboard; `comment` is what to change.
- change_video: the video is finished (`finished` is true, nothing under review) and the user wants something
  different. Put the change in `comment`, in their words (keep any shot number or moment such as "at 0:42"): a new
  screenplay version is made and only what the change touches is regenerated.
- status: the user asks where things stand.
- reply: anything else (questions, chit-chat, or an action that isn't possible right now; explain why).

Always write `reply`: a short, friendly message telling the user what you're doing. Don't claim work is done
when it has only been started. Leave fields that don't apply as null."""


class RouterDecision(BaseModel):
    action: Literal["create_video", "approve", "request_changes", "edit_shot", "regenerate_keyframe", "change_video",
                    "status", "reply"]
    reply: str
    description: str | None
    target_duration_s: float | None
    comment: str | None
    shot_number: int | None
    new_description: str | None
    keyframe_number: int | None


class RouterState(BaseModel):
    has_video: bool
    video_title: str | None = None
    status: str | None = None
    review: str | None = None  # the review open now: screenplay | designs | keyframes | final
    shot_count: int = 0
    keyframe_count: int = 0
    finished: bool = False  # a finished version exists and nothing is in production


APPROVE_WORDS = re.compile(r"^\s*(approve[ds]?|approved|looks? good|lgtm|yes|ok(ay)?|go ahead|continue|ship it|"
                           r"perfect|great)\b[.! ]*", re.I)
DURATION = re.compile(r"(\d+(?:\.\d+)?)\s*(?:s\b|sec|secs|second|seconds)", re.I)
MINUTES = re.compile(r"(\d+(?:\.\d+)?)\s*(?:min|mins|minute|minutes)\b", re.I)


def mock_decide(message: str, state: RouterState) -> RouterDecision:
    def d(action, reply, **kw):
        base = dict(description=None, target_duration_s=None, comment=None, shot_number=None, new_description=None,
                    keyframe_number=None)
        return RouterDecision(action=action, reply=reply, **{**base, **kw})

    text = message.strip()
    if not state.has_video:
        duration = None
        if m := DURATION.search(text):
            duration = float(m.group(1))
        elif m := MINUTES.search(text):
            duration = float(m.group(1)) * 60
        return d("create_video", "Got it, I'm starting on your video. First I'll write the screenplay.",
                 description=text, target_duration_s=duration)
    if re.search(r"\bstatus\b|where are we|how.s it going", text, re.I):
        return d("status", "Here's where things stand.")
    if state.review and APPROVE_WORDS.match(text):
        return d("approve", f"Approved the {state.review}. Moving on.")
    if state.review == "screenplay" and (m := re.match(r"shot\s+(\d+)\s*[:\-–]\s*(.+)", text, re.I | re.S)):
        return d("edit_shot", f"Updated shot {m.group(1)}.", shot_number=int(m.group(1)),
                 new_description=m.group(2).strip())
    if state.review == "keyframes" and (m := re.match(r"(?:key)?frame\s+(\d+)\s*[:\-–]?\s*(.*)", text, re.I | re.S)):
        return d("regenerate_keyframe", f"Redrawing frame {m.group(1)}.", keyframe_number=int(m.group(1)),
                 comment=m.group(2).strip() or None)
    if state.review:
        return d("request_changes", "Thanks, I'll revise it with your notes.", comment=text)
    if state.finished:
        return d("change_video", "I'll work out what that changes and redo only those parts.", comment=text)
    return d("reply", "Your video is in production. I'll post here when something needs your review.")


class IntentRouter:
    def __init__(self, llm: LLMClient):
        self.llm = llm

    async def decide(self, message: str, state: RouterState, recent: list[dict]) -> RouterDecision:
        user = json.dumps({"state": state.model_dump(), "recent_messages": recent[-8:], "message": message}, indent=2)
        result = await self.llm.complete(LLMRequest(
            system=SYSTEM_PROMPT, user=user, output_schema=RouterDecision, name="router",
            mock_response=lambda: mock_decide(message, state), max_tokens=2000,
        ))
        return result.output
