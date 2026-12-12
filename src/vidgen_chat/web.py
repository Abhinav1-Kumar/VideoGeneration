"""Web adapter of the chat plugin: routes, the browser UI and the event projector loop.

Loaded by the web host through settings.web_plugins = ["vidgen_chat.web:plugin"].
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from vidgen.app import dto
from vidgen.llm import make_llm_client

from .router_agent import IntentRouter
from .service import ChatError, ChatService, ConversationNotFound

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"


class NewConversation(BaseModel):
    project_id: uuid.UUID
    title: str | None = None


class NewMessage(BaseModel):
    content: str


class ChatPlugin:
    name = "chat"

    def __init__(self) -> None:
        self.chat: ChatService | None = None

    def setup(self, host) -> None:
        core = host.core
        llm = make_llm_client(core.settings.llm_backend, core.settings.llm_model,
                              api_key=core.settings.anthropic_api_key)
        self.chat = ChatService.create(core, IntentRouter(llm), create_schema=core.settings.auto_create_schema)
        host.app.include_router(self._router(host.current_user))
        host.add_background_task(self._projector_loop)
        host.app.mount("/static", StaticFiles(directory=STATIC), name="chat-static")

        @host.app.get("/", include_in_schema=False)
        def index():
            return FileResponse(STATIC / "index.html")

    async def _projector_loop(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await asyncio.to_thread(self.chat.project_events)
            except Exception:  # noqa: BLE001 - keep projecting
                log.exception("chat projector error")
            try:
                await asyncio.wait_for(stop.wait(), timeout=0.5)
            except TimeoutError:
                pass

    def _router(self, current_user) -> APIRouter:
        r = APIRouter(prefix="/chat/api", tags=["chat"])
        chat = lambda: self.chat  # noqa: E731

        def guard(fn, *args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except ConversationNotFound as exc:
                raise HTTPException(404, str(exc)) from exc

        @r.get("/conversations")
        def list_conversations(project_id: uuid.UUID, u: dto.UserDTO = Depends(current_user)):
            return chat().list_conversations(u.id, project_id)

        @r.post("/conversations", status_code=201)
        def create_conversation(body: NewConversation, u: dto.UserDTO = Depends(current_user)):
            return chat().create_conversation(u.id, body.project_id, body.title)

        @r.get("/conversations/{conversation_id}")
        def get_conversation(conversation_id: uuid.UUID, u: dto.UserDTO = Depends(current_user)):
            return guard(chat().get_conversation, u.id, conversation_id)

        @r.get("/conversations/{conversation_id}/messages")
        def list_messages(conversation_id: uuid.UUID, after: int = 0, u: dto.UserDTO = Depends(current_user)):
            return guard(chat().messages, u.id, conversation_id, after)

        @r.post("/conversations/{conversation_id}/messages")
        async def post_message(conversation_id: uuid.UUID, body: NewMessage, u: dto.UserDTO = Depends(current_user)):
            try:
                return await chat().post_message(u.id, conversation_id, body.content)
            except ConversationNotFound as exc:
                raise HTTPException(404, str(exc)) from exc
            except ChatError as exc:
                raise HTTPException(400, str(exc)) from exc

        @r.get("/conversations/{conversation_id}/stream")
        async def stream(conversation_id: uuid.UUID, request: Request, after: int = 0,
                         u: dto.UserDTO = Depends(current_user)):
            guard(chat().get_conversation, u.id, conversation_id)

            async def gen():
                position = after
                while not await request.is_disconnected():
                    for m in await asyncio.to_thread(chat().messages, u.id, conversation_id, position):
                        position = m.id
                        yield f"id: {m.id}\ndata: {json.dumps(m.model_dump(mode='json'))}\n\n"
                    yield ": keep-alive\n\n"
                    await asyncio.sleep(0.7)

            return StreamingResponse(gen(), media_type="text/event-stream")

        return r


plugin = ChatPlugin()
