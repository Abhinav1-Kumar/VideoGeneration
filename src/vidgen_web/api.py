"""REST API over CoreService. Thin: parse → call the core → return its DTOs."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from vidgen.app import CoreService, dto

from .auth import current_user

User = dto.UserDTO


class ProjectIn(BaseModel):
    name: str
    render_settings: dto.RenderSettings = dto.RenderSettings()
    style_guide: dto.StyleGuide = dto.StyleGuide()
    auto_approve: bool = False


class ProjectPatch(BaseModel):
    name: str | None = None
    render_settings: dto.RenderSettings | None = None
    style_guide: dto.StyleGuide | None = None
    auto_approve: bool | None = None


class VideoIn(BaseModel):
    title: str = ""
    target_duration_s: float = 30.0


class BriefIn(BaseModel):
    text: str
    target_duration_s: float | None = None
    client_ref: str | None = None


class ChangeIn(BaseModel):
    instruction: str
    client_ref: str | None = None


class CommentIn(BaseModel):
    comment: str | None = None


class ShotPatch(BaseModel):
    description: str | None = None
    camera: str | None = None
    lighting: str | None = None
    duration_s: float | None = None
    label: str | None = None


class DesignPatch(BaseModel):
    description: str | None = None
    name: str | None = None


class NoteIn(BaseModel):
    note: str | None = None


DesignKind = Literal["character", "prop", "location"]


def svc(request: Request) -> CoreService:
    return request.app.state.core.service


def router() -> APIRouter:
    r = APIRouter(prefix="/api", tags=["core"])

    # ---- catalog
    @r.get("/models")
    def models(kind: str | None = None, s: CoreService = Depends(svc), _: User = Depends(current_user)):
        return s.list_models(kind)

    # ---- projects
    @r.get("/projects")
    def list_projects(s: CoreService = Depends(svc), u: User = Depends(current_user)):
        return s.list_projects(u.id)

    @r.post("/projects", status_code=201)
    def create_project(body: ProjectIn, s: CoreService = Depends(svc), u: User = Depends(current_user)):
        return s.create_project(u.id, body.name, body.render_settings, body.style_guide, body.auto_approve)

    @r.get("/projects/{project_id}")
    def get_project(project_id: uuid.UUID, s: CoreService = Depends(svc), u: User = Depends(current_user)):
        return s.get_project(u.id, project_id)

    @r.patch("/projects/{project_id}")
    def update_project(project_id: uuid.UUID, body: ProjectPatch, s: CoreService = Depends(svc),
                       u: User = Depends(current_user)):
        return s.update_project(u.id, project_id, name=body.name, render_settings=body.render_settings,
                                style_guide=body.style_guide, auto_approve=body.auto_approve)

    # ---- videos
    @r.get("/projects/{project_id}/videos")
    def list_videos(project_id: uuid.UUID, s: CoreService = Depends(svc), u: User = Depends(current_user)):
        return s.list_videos(u.id, project_id)

    @r.post("/projects/{project_id}/videos", status_code=201)
    def create_video(project_id: uuid.UUID, body: VideoIn, s: CoreService = Depends(svc),
                     u: User = Depends(current_user)):
        return s.create_video(u.id, project_id, body.title, body.target_duration_s)

    @r.get("/videos/{video_id}")
    def get_video(video_id: uuid.UUID, s: CoreService = Depends(svc), u: User = Depends(current_user)):
        return s.get_video(u.id, video_id)

    @r.post("/videos/{video_id}/brief", status_code=202)
    def submit_brief(video_id: uuid.UUID, body: BriefIn, s: CoreService = Depends(svc),
                     u: User = Depends(current_user)):
        return s.submit_brief(u.id, video_id, body.text, target_duration_s=body.target_duration_s,
                              client_ref=body.client_ref)

    @r.post("/videos/{video_id}/changes", status_code=202)
    def request_change(video_id: uuid.UUID, body: ChangeIn, s: CoreService = Depends(svc),
                       u: User = Depends(current_user)):
        """A change to a finished video: a new screenplay version."""
        return s.request_change(u.id, video_id, body.instruction, client_ref=body.client_ref)

    @r.get("/videos/{video_id}/runs")
    def list_runs(video_id: uuid.UUID, s: CoreService = Depends(svc), u: User = Depends(current_user)):
        return s.list_runs(u.id, video_id)

    # ---- screenplays (one per version of a video)
    @r.get("/videos/{video_id}/screenplays")
    def list_screenplays(video_id: uuid.UUID, s: CoreService = Depends(svc), u: User = Depends(current_user)):
        return s.list_screenplays(u.id, video_id)

    @r.get("/screenplays/{screenplay_id}")
    def get_screenplay(screenplay_id: uuid.UUID, s: CoreService = Depends(svc), u: User = Depends(current_user)):
        return s.get_screenplay(u.id, screenplay_id)

    @r.get("/screenplays/{screenplay_id}/diff")
    def diff(screenplay_id: uuid.UUID, against: uuid.UUID, s: CoreService = Depends(svc),
             u: User = Depends(current_user)):
        """What changed from `against` (usually the parent version) to this version."""
        return s.diff_screenplays(u.id, against, screenplay_id)

    # ---- reviews
    @r.post("/screenplays/{screenplay_id}/approve")
    def approve(screenplay_id: uuid.UUID, body: CommentIn | None = None, s: CoreService = Depends(svc),
                u: User = Depends(current_user)):
        return s.approve(u.id, screenplay_id, body.comment if body else None)

    @r.post("/screenplays/{screenplay_id}/request-changes")
    def request_changes(screenplay_id: uuid.UUID, body: CommentIn | None = None, s: CoreService = Depends(svc),
                        u: User = Depends(current_user)):
        return s.request_changes(u.id, screenplay_id, (body.comment if body else None) or "")

    # ---- edits and redos during a review
    @r.patch("/shots/{shot_id}")
    def edit_shot(shot_id: uuid.UUID, body: ShotPatch, s: CoreService = Depends(svc), u: User = Depends(current_user)):
        return s.edit_shot(u.id, shot_id, **body.model_dump())

    @r.patch("/{kind}s/{design_id}")
    def edit_design(kind: DesignKind, design_id: uuid.UUID, body: DesignPatch, s: CoreService = Depends(svc),
                    u: User = Depends(current_user)):
        edit = {"character": s.edit_character, "prop": s.edit_prop, "location": s.edit_location}[kind]
        return edit(u.id, design_id, description=body.description, name=body.name)

    @r.post("/{kind}s/{design_id}/regenerate")
    def regen_design(kind: DesignKind, design_id: uuid.UUID, body: NoteIn | None = None,
                     s: CoreService = Depends(svc), u: User = Depends(current_user)):
        return s.regenerate_design(u.id, kind, design_id, body.note if body else None)

    @r.post("/keyframes/{keyframe_id}/regenerate")
    def regen_keyframe(keyframe_id: uuid.UUID, body: NoteIn | None = None, s: CoreService = Depends(svc),
                       u: User = Depends(current_user)):
        return s.regenerate_keyframe(u.id, keyframe_id, body.note if body else None)

    @r.post("/shots/{shot_id}/regenerate-clip")
    def regen_clip(shot_id: uuid.UUID, body: NoteIn | None = None, s: CoreService = Depends(svc),
                   u: User = Depends(current_user)):
        return s.regenerate_clip(u.id, shot_id, body.note if body else None)

    # ---- runs
    @r.get("/runs/{run_id}")
    def get_run(run_id: uuid.UUID, s: CoreService = Depends(svc), u: User = Depends(current_user)):
        return s.get_run(u.id, run_id)

    @r.get("/runs/{run_id}/report")
    def run_report(run_id: uuid.UUID, s: CoreService = Depends(svc), u: User = Depends(current_user)):
        return s.run_report(u.id, run_id)

    @r.post("/runs/{run_id}/retry")
    def retry(run_id: uuid.UUID, s: CoreService = Depends(svc), u: User = Depends(current_user)):
        return s.retry_run(u.id, run_id)

    @r.post("/runs/{run_id}/cancel")
    def cancel(run_id: uuid.UUID, s: CoreService = Depends(svc), u: User = Depends(current_user)):
        return s.cancel_run(u.id, run_id)

    # ---- media
    @r.get("/media/{media_id}")
    def media(media_id: uuid.UUID, s: CoreService = Depends(svc), u: User = Depends(current_user)):
        info, path = s.media_file(u.id, media_id)
        mime = "application/json" if info.mime_type.endswith("+json") else info.mime_type
        return FileResponse(path, media_type=mime)

    # ---- events (server-sent events)
    @r.get("/events")
    def events(cursor: int = 0, video_id: uuid.UUID | None = None, s: CoreService = Depends(svc),
               u: User = Depends(current_user)):
        return s.events_since(u.id, cursor, video_id=video_id)

    @r.get("/events/stream")
    async def event_stream(request: Request, cursor: int | None = None, video_id: uuid.UUID | None = None,
                           u: User = Depends(current_user)):
        service: CoreService = request.app.state.core.service
        position = service.latest_event_id() if cursor is None else cursor

        async def gen():
            nonlocal position
            while not await request.is_disconnected():
                for e in await asyncio.to_thread(service.events_since, u.id, position, video_id=video_id):
                    position = e.id
                    yield f"id: {e.id}\nevent: {e.type}\ndata: {json.dumps(e.model_dump(mode='json'))}\n\n"
                yield ": keep-alive\n\n"
                await asyncio.sleep(1.0)

        return StreamingResponse(gen(), media_type="text/event-stream")

    return r
