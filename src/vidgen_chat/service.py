"""Chat logic, independent of the web framework.

- post_message(): user text → IntentRouter → one core command → assistant reply (+ refs to core objects).
- project_events(): core DomainEvents → event messages in the right conversation (progress, review cards).

Correlation: the user message id is passed to the core as `client_ref`; every event of that run
carries it back, which is how an event finds its conversation.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from vidgen.app import Core, CoreError, NotFound, dto

from .models import ChatBase, Conversation, Message, MessageRef, ProjectorCursor
from .router_agent import IntentRouter, RouterDecision, RouterState

DEFAULT_DURATION_S = 30.0

STAGE_TEXT = {
    "screenplay": "Writing the screenplay: the shots, characters, props and locations…",
    "designs": "Drawing the characters, props and locations…",
    "keyframes": "Drawing the storyboard frames…",
    "clips": "Animating the shots (this is the slow part)…",
    "assembly": "Putting the video together…",
}
CHANGE_TEXT = "Working out what your change touches…"
REVIEW_TEXT = {
    "screenplay": "The screenplay is ready for your review{cost}. Edit any shot, approve, or tell me what to change.",
    "designs": "The character, prop and location designs are ready. Approve, or tell me what to change.",
    "keyframes": "The storyboard is ready. Approving starts video generation{cost}.",
    "final": "Your video is ready for a final look. Approve it, or tell me what to change.",
}


class RefOut(BaseModel):
    type: str
    id: str


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    refs: list[RefOut]
    created_at: datetime


class ConversationOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    video_id: uuid.UUID | None
    title: str
    created_at: datetime


class ChatError(Exception):
    """Bad input to the chat (maps to 400)."""


class ConversationNotFound(ChatError):
    """Unknown conversation, or someone else's (maps to 404)."""


@dataclass
class ChatService:
    core: Core
    router: IntentRouter
    session_factory: sessionmaker[Session]

    @classmethod
    def create(cls, core: Core, router: IntentRouter, *, create_schema: bool = True) -> ChatService:
        url = core.settings.database_url
        engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30}
                               if url.startswith("sqlite") else {})
        if url.startswith("sqlite"):
            @event.listens_for(engine, "connect")
            def _wal(dbapi_conn, _):  # pragma: no cover - trivial
                dbapi_conn.execute("PRAGMA journal_mode=WAL")
        if create_schema:
            ChatBase.metadata.create_all(engine)
        return cls(core=core, router=router, session_factory=sessionmaker(bind=engine, expire_on_commit=False))

    # ------------------------------------------------------------------ conversations

    def create_conversation(self, user_id: uuid.UUID, project_id: uuid.UUID, title: str | None = None) -> ConversationOut:
        self.core.service.get_project(user_id, project_id)  # ownership check by the core
        with self.session_factory.begin() as s:
            conv = Conversation(user_id=user_id, project_id=project_id, title=title or "New video")
            s.add(conv)
            s.flush()
            s.add(Message(conversation_id=conv.id, role="assistant",
                          content="Describe the video you'd like: what happens, the look and feel, and how long "
                                  "it should be."))
            return ConversationOut.model_validate(conv, from_attributes=True)

    def list_conversations(self, user_id: uuid.UUID, project_id: uuid.UUID) -> list[ConversationOut]:
        with self.session_factory() as s:
            rows = s.scalars(select(Conversation).where(Conversation.user_id == user_id,
                                                        Conversation.project_id == project_id)
                             .order_by(Conversation.created_at.desc()))
            return [ConversationOut.model_validate(c, from_attributes=True) for c in rows]

    def get_conversation(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> ConversationOut:
        with self.session_factory() as s:
            return ConversationOut.model_validate(self._conversation(s, user_id, conversation_id), from_attributes=True)

    def messages(self, user_id: uuid.UUID, conversation_id: uuid.UUID, after: int = 0) -> list[MessageOut]:
        with self.session_factory() as s:
            self._conversation(s, user_id, conversation_id)
            msgs = list(s.scalars(select(Message).where(Message.conversation_id == conversation_id, Message.id > after)
                                  .order_by(Message.id)))
            refs: dict[int, list[RefOut]] = {}
            if msgs:
                for r in s.scalars(select(MessageRef).where(MessageRef.message_id.in_([m.id for m in msgs]))):
                    refs.setdefault(r.message_id, []).append(RefOut(type=r.ref_type, id=r.ref_id))
            return [MessageOut(id=m.id, role=m.role, content=m.content, refs=refs.get(m.id, []),
                               created_at=m.created_at) for m in msgs]

    # ------------------------------------------------------------------ user messages

    async def post_message(self, user_id: uuid.UUID, conversation_id: uuid.UUID, content: str) -> list[MessageOut]:
        if not content.strip():
            raise ChatError("empty message")
        with self.session_factory.begin() as s:
            conv = self._conversation(s, user_id, conversation_id)
            user_msg = Message(conversation_id=conv.id, role="user", content=content.strip())
            s.add(user_msg)
            s.flush()
            user_msg_id, video_id, project_id = user_msg.id, conv.video_id, conv.project_id
            recent = [{"role": m.role, "content": m.content[:500]} for m in s.scalars(
                select(Message).where(Message.conversation_id == conv.id).order_by(Message.id.desc()).limit(8))][::-1]

        state, sp = self._state(user_id, video_id)
        decision = await self.router.decide(content, state, recent)
        reply, refs, command = self._execute(user_id, conversation_id, project_id, video_id, user_msg_id, decision,
                                             content, sp)

        with self.session_factory.begin() as s:
            msg = Message(conversation_id=conversation_id, role="assistant", content=reply,
                          command={"action": decision.action, **command})
            s.add(msg)
            s.flush()
            for ref_type, ref_id in refs:
                s.add(MessageRef(message_id=msg.id, ref_type=ref_type, ref_id=str(ref_id)))
        return self.messages(user_id, conversation_id, after=user_msg_id - 1)

    def _state(self, user_id, video_id) -> tuple[RouterState, dto.ScreenplayDTO | None]:
        """What the router needs to know, and the screenplay version the user is looking at."""
        if video_id is None:
            return RouterState(has_video=False), None
        video = self.core.service.get_video(user_id, video_id)
        latest = video.latest
        if latest is None:  # created but the brief never went through: still "no video" for the router
            return RouterState(has_video=False), None
        in_production = latest.run is not None and latest.run.status in ("queued", "running", "waiting_for_human")
        shown = latest.id if in_production or not video.current_screenplay_id else video.current_screenplay_id
        sp = self.core.service.get_screenplay(user_id, shown)  # a cancelled or failed change: the finished one
        return RouterState(
            has_video=True, video_title=sp.title or video.title, status=sp.status, review=sp.review,
            shot_count=len(sp.shots), keyframe_count=len(sp.keyframes),
            finished=video.current_screenplay_id is not None and not in_production,
        ), sp

    def _execute(self, user_id, conversation_id, project_id, video_id, user_msg_id, d: RouterDecision, content: str,
                 sp: dto.ScreenplayDTO | None):
        svc = self.core.service
        refs: list[tuple[str, uuid.UUID]] = []
        reply = d.reply
        try:
            if d.action == "create_video":
                if sp is not None:
                    return "This conversation already has a video. Start a new conversation for another one.", [], {}
                duration = d.target_duration_s or DEFAULT_DURATION_S
                description = d.description or content
                title = description[:60] + ("…" if len(description) > 60 else "")
                if video_id is None:
                    video_id = svc.create_video(user_id, project_id, title, duration).id
                    with self.session_factory.begin() as s:
                        conv = s.get(Conversation, conversation_id)
                        conv.video_id, conv.title = video_id, title
                run = svc.submit_brief(user_id, video_id, description, target_duration_s=duration,
                                       client_ref=f"chat:{user_msg_id}")
                refs.append(("pipeline_run", run.id))
                if not d.target_duration_s:
                    reply += f" I'll aim for about {duration:g} seconds; tell me if you want a different length."
                return reply, refs, {"video_id": str(video_id), "run_id": str(run.id)}

            if d.action in ("approve", "request_changes", "edit_shot", "regenerate_keyframe") and (
                    sp is None or sp.review is None):
                return "There's nothing waiting for your review right now.", [], {}

            if d.action == "approve":
                run = svc.approve(user_id, sp.id)
                refs.append(("pipeline_run", run.id))
                return reply, refs, {"screenplay_id": str(sp.id), "review": sp.review}
            if d.action == "request_changes":
                run = svc.request_changes(user_id, sp.id, d.comment or content)
                refs.append(("pipeline_run", run.id))
                return reply, refs, {"screenplay_id": str(sp.id), "review": sp.review}
            if d.action == "edit_shot":
                n = (d.shot_number or 0) - 1
                if not 0 <= n < len(sp.shots) or not d.new_description:
                    return "Which shot? Say e.g. \"shot 2: …new description…\".", [], {}
                shot = svc.edit_shot(user_id, sp.shots[n].id, description=d.new_description)
                refs.append(("screenplay", sp.id))
                return reply, refs, {"shot_id": str(shot.id)}
            if d.action == "regenerate_keyframe":
                k = d.keyframe_number if d.keyframe_number is not None else -1
                if not 0 <= k < len(sp.keyframes):
                    return "Which frame? Say e.g. \"frame 2: make it night\".", [], {}
                run = svc.regenerate_keyframe(user_id, sp.keyframes[k].id, d.comment)
                refs.append(("pipeline_run", run.id))
                return reply, refs, {"keyframe_id": str(sp.keyframes[k].id)}
            if d.action == "change_video":
                if sp is None or sp.status != "ready":
                    return "The video isn't finished yet; use the review in progress to change it.", [], {}
                run = svc.request_change(user_id, video_id, d.comment or content, client_ref=f"chat:{user_msg_id}")
                refs.append(("pipeline_run", run.id))
                return reply, refs, {"run_id": str(run.id)}
            if d.action == "status":
                return self._status_text(user_id, video_id), refs, {}
            return reply, refs, {}
        except CoreError as exc:
            return f"I couldn't do that: {exc}", [], {"error": str(exc)}

    def _status_text(self, user_id, video_id) -> str:
        if video_id is None:
            return "No video yet. Describe what you'd like and I'll start."
        video = self.core.service.get_video(user_id, video_id)
        latest = video.latest
        if latest is None:
            return "Waiting for your description."
        parts = [f"\"{latest.title or video.title}\", version {latest.version}: {latest.status.replace('_', ' ')}."]
        if latest.review:
            parts.append(f"Waiting for your {latest.review} review.")
        if latest.run:
            parts.append(f"Spent so far: ${latest.run.actual_cost:.2f}.")
            if latest.run.error:
                parts.append(f"Last error: {latest.run.error}")
        return " ".join(parts)

    # ------------------------------------------------------------------ event projection

    def project_events(self) -> int:
        """Turn new core events into chat messages. Returns how many messages were written."""
        written = 0
        with self.session_factory() as s:
            user_ids = list(s.scalars(select(Conversation.user_id).distinct()))
        for user_id in user_ids:
            with self.session_factory.begin() as s:
                cursor = s.get(ProjectorCursor, user_id)
                if cursor is None:
                    cursor = ProjectorCursor(user_id=user_id, last_event_id=0)
                    s.add(cursor)
                try:
                    events = self.core.service.events_since(user_id, cursor.last_event_id)
                except NotFound:
                    continue
                for e in events:
                    cursor.last_event_id = e.id
                    rendered = self._render_event(e)
                    if rendered is None:
                        continue
                    conv = self._conversation_for_event(s, user_id, e)
                    if conv is None:
                        continue
                    text, refs = rendered
                    msg = Message(conversation_id=conv.id, role="event", content=text, core_event_id=e.id)
                    s.add(msg)
                    s.flush()
                    for ref_type, ref_id in refs:
                        s.add(MessageRef(message_id=msg.id, ref_type=ref_type, ref_id=str(ref_id)))
                    written += 1
        return written

    def _conversation_for_event(self, s: Session, user_id, e: dto.EventDTO) -> Conversation | None:
        if e.client_ref and e.client_ref.startswith("chat:"):
            msg = s.get(Message, int(e.client_ref.split(":", 1)[1]))
            if msg is not None:
                return s.get(Conversation, msg.conversation_id)
        if e.video_id is not None:
            return s.scalar(select(Conversation).where(Conversation.user_id == user_id,
                                                       Conversation.video_id == e.video_id)
                            .order_by(Conversation.created_at.desc()).limit(1))
        return None

    @staticmethod
    def _render_event(e: dto.EventDTO) -> tuple[str, list[tuple[str, str]]] | None:
        p = e.payload
        sp = p.get("screenplay_id")
        if e.type == "stage.started":
            return STAGE_TEXT.get(p.get("stage"), "Working…"), []
        if e.type == "stage.progress" and p.get("summary"):  # a change: the Screenplay Editor's plan
            return f"Plan: {p['summary']}", [("screenplay", sp)]
        if e.type == "run.started" and p.get("change"):
            return CHANGE_TEXT, []
        if e.type == "review.requested":
            cost = p.get("estimated_cost")
            text = REVIEW_TEXT[p["review"]].format(cost=f" (estimated cost of what is left ${cost:.2f})" if cost else "")
            return text, [("review", p["review"]), ("screenplay", sp)]
        if e.type == "video.ready":
            return "All done! Your video is ready.", [("video", sp)]
        if e.type == "run.cancelled":
            return "Cancelled. The video stays as it was.", [("pipeline_run", e.pipeline_run_id)]
        if e.type == "run.failed":
            return f"Something went wrong while {p.get('stage', 'working')}: {p.get('error')}", \
                [("pipeline_run", e.pipeline_run_id)]
        return None

    # ------------------------------------------------------------------ internals

    def _conversation(self, s: Session, user_id, conversation_id) -> Conversation:
        conv = s.get(Conversation, conversation_id)
        if conv is None or conv.user_id != user_id:
            raise ConversationNotFound("conversation not found")
        return conv
