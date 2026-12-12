"""CoreService: the commands and queries every interface uses.

Rules:
- Every method takes the acting user's id (`actor`) and checks ownership.
- Methods return DTOs (app/dto.py), never ORM objects.
- Commands that start or resume work only queue the run; a Worker does the work
  (`Core.run_pending()` inline, or the web host's background worker).
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from vidgen.agents import AgentRunner, Agents
from vidgen.domain import (
    DESIGN_TABLES,
    AgentRun,
    Brief,
    DomainEvent,
    Generation,
    Keyframe,
    MediaFile,
    PipelineRun,
    Project,
    RenderSettings,
    Review,
    RunStatus,
    Screenplay,
    ScreenplayStatus,
    Shot,
    Stage,
    StyleGuide,
    User,
    Video,
)
from vidgen.domain.base import utcnow
from vidgen.events import EventTypes, publish, read_since
from vidgen.infra.db import session_scope
from vidgen.media import MediaService
from vidgen.pipeline import PipelineConfig, reviews
from vidgen.pipeline.changes import clear_clip, clear_design, clear_frame, estimate_cost
from vidgen.pipeline.screenplays import cast_of, designs_of, keyframes_of, shots_of
from vidgen.pipeline.stages.designs import design_prompt
from vidgen.providers import CapabilityError, MediaKind, ProviderRegistry

from . import dto
from .errors import InvalidState, NotFound, PermissionDenied, ValidationFailed

ACTIVE_RUN_STATUSES = (RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.WAITING_FOR_HUMAN)


class CoreService:
    def __init__(self, session_factory: sessionmaker[Session], registry: ProviderRegistry, media: MediaService,
                 config: PipelineConfig, agents: Agents, agent_runner: AgentRunner):
        self._sf = session_factory
        self._registry = registry
        self._media = media
        self._config = config
        self._agents = agents
        self._agent_runner = agent_runner

    # ======================================================================== identity

    def login(self, auth_provider: str, auth_subject: str, email: str, display_name: str = "") -> dto.UserDTO:
        """Find or create the user for an external identity (called by the interface after authentication)."""
        with session_scope(self._sf) as s:
            user = s.scalar(select(User).where(User.auth_provider == auth_provider, User.auth_subject == auth_subject))
            if user is None:
                if s.scalar(select(User).where(User.email == email)):
                    raise InvalidState(f"{email} is already registered with another sign-in method")
                user = User(auth_provider=auth_provider, auth_subject=auth_subject, email=email,
                            display_name=display_name or email.split("@")[0])
                s.add(user)
            user.last_login_at = utcnow()
            s.flush()
            return dto.UserDTO.model_validate(user)

    def get_user(self, user_id: uuid.UUID) -> dto.UserDTO:
        with session_scope(self._sf) as s:
            return dto.UserDTO.model_validate(self._user(s, user_id))

    # ======================================================================== catalog

    def list_prompts(self) -> list[dto.PromptDTO]:
        """The prompt each agent runs with."""
        from vidgen.agents import checksum

        prompts = [(agent.name, self._agent_runner.prompt(agent)) for agent in self._agents.all()]
        return [dto.PromptDTO(agent=name, checksum=checksum(body), body=body) for name, body in prompts]

    def list_models(self, kind: str | None = None) -> list[dto.ModelDTO]:
        kinds = [MediaKind(kind)] if kind else [MediaKind.IMAGE, MediaKind.VIDEO]
        return [dto.ModelDTO(
            model_id=m.model_id, vendor=m.vendor, kind=m.kind.value, display_name=m.display_name,
            resolutions=list(m.resolutions), aspect_ratios=list(m.aspect_ratios),
            durations_s=[float(d) for d in m.durations_s], supports_end_frame=m.supports_end_frame,
            native_audio=m.native_audio, max_reference_images=m.max_reference_images,
            cost_per_second=m.cost_per_second, cost_per_image=m.cost_per_image, notes=m.notes,
        ) for k in kinds for m in self._registry.find_models(k, require_end_frame=False)]

    # ======================================================================== projects

    def create_project(self, actor: uuid.UUID, name: str, render_settings: RenderSettings | None = None,
                       style_guide: StyleGuide | None = None, auto_approve: bool = False) -> dto.ProjectDTO:
        if not name.strip():
            raise ValidationFailed("project name is required")
        rs = self._validate_render_settings(render_settings or RenderSettings())
        with session_scope(self._sf) as s:
            self._user(s, actor)
            project = Project(owner_user_id=actor, name=name.strip(), render_settings=rs.model_dump(),
                              style_guide=(style_guide or StyleGuide()).model_dump(), auto_approve=auto_approve)
            s.add(project)
            s.flush()
            return dto.ProjectDTO.model_validate(project)

    def update_project(self, actor: uuid.UUID, project_id: uuid.UUID, *, name: str | None = None,
                       render_settings: RenderSettings | None = None, style_guide: StyleGuide | None = None,
                       auto_approve: bool | None = None) -> dto.ProjectDTO:
        with session_scope(self._sf) as s:
            project = self._project(s, actor, project_id)
            if name is not None:
                project.name = name.strip() or project.name
            if render_settings is not None:
                project.render_settings = self._validate_render_settings(render_settings).model_dump()
            if style_guide is not None:
                project.style_guide = style_guide.model_dump()
            if auto_approve is not None:
                project.auto_approve = auto_approve
            s.flush()
            return dto.ProjectDTO.model_validate(project)

    def list_projects(self, actor: uuid.UUID) -> list[dto.ProjectDTO]:
        with session_scope(self._sf) as s:
            rows = s.scalars(select(Project).where(Project.owner_user_id == actor).order_by(Project.created_at.desc()))
            return [dto.ProjectDTO.model_validate(p) for p in rows]

    def get_project(self, actor: uuid.UUID, project_id: uuid.UUID) -> dto.ProjectDTO:
        with session_scope(self._sf) as s:
            return dto.ProjectDTO.model_validate(self._project(s, actor, project_id))

    # ======================================================================== videos

    def create_video(self, actor: uuid.UUID, project_id: uuid.UUID, title: str = "",
                     target_duration_s: float = 30.0) -> dto.VideoDTO:
        _check_duration(target_duration_s)
        with session_scope(self._sf) as s:
            self._project(s, actor, project_id)
            video = Video(project_id=project_id, title=title.strip() or "Untitled video",
                          target_duration_s=float(target_duration_s))
            s.add(video)
            s.flush()
            return self._video_dto(s, video)

    def list_videos(self, actor: uuid.UUID, project_id: uuid.UUID) -> list[dto.VideoDTO]:
        with session_scope(self._sf) as s:
            self._project(s, actor, project_id)
            rows = s.scalars(select(Video).where(Video.project_id == project_id).order_by(Video.created_at.desc()))
            return [self._video_dto(s, v) for v in rows]

    def get_video(self, actor: uuid.UUID, video_id: uuid.UUID) -> dto.VideoDTO:
        with session_scope(self._sf) as s:
            return self._video_dto(s, self._video(s, actor, video_id))

    # ======================================================================== requests

    def submit_brief(self, actor: uuid.UUID, video_id: uuid.UUID, text: str, *,
                     target_duration_s: float | None = None, client_ref: str | None = None) -> dto.RunDTO:
        """The first request: the Screenwriter writes screenplay version 1 from the user's words."""
        if not text or not text.strip():
            raise ValidationFailed("the description is empty")
        with session_scope(self._sf) as s:
            video = self._video(s, actor, video_id)
            if video.current_screenplay_id is not None:
                raise InvalidState("this video is finished; ask for a change instead (request_change)")
            if target_duration_s is not None:
                _check_duration(target_duration_s)
                video.target_duration_s = float(target_duration_s)
            project = s.get(Project, video.project_id)
            settings = RenderSettings.model_validate(project.render_settings)
            settings.image_model = settings.image_model or self._config.default_image_model
            settings.video_model = settings.video_model or self._config.default_video_model
            run = self._start(s, actor, video, text, parent=None, render_settings=settings.model_dump(),
                              client_ref=client_ref)
            return dto.RunDTO.model_validate(run)

    def request_change(self, actor: uuid.UUID, video_id: uuid.UUID, instruction: str, *,
                       client_ref: str | None = None) -> dto.RunDTO:
        """A change to a finished video: a new screenplay version, copied from the current one. The Screenplay
        Editor decides which shots, designs, frames and clips change; only those are regenerated."""
        if not instruction or not instruction.strip():
            raise ValidationFailed("say what should change")
        with session_scope(self._sf) as s:
            video = self._video(s, actor, video_id)
            if video.current_screenplay_id is None:
                raise InvalidState("this video has no finished version yet")
            parent = s.get(Screenplay, video.current_screenplay_id)
            run = self._start(s, actor, video, instruction, parent=parent,
                              render_settings=dict(parent.render_settings), client_ref=client_ref)
            return dto.RunDTO.model_validate(run)

    def _start(self, s: Session, actor: uuid.UUID, video: Video, text: str, *, parent: Screenplay | None,
               render_settings: dict, client_ref: str | None) -> PipelineRun:
        if s.scalar(select(PipelineRun).where(PipelineRun.video_id == video.id,
                                              PipelineRun.status.in_(ACTIVE_RUN_STATUSES))):
            raise InvalidState("this video is already in production; use its open review instead")
        brief = Brief(video_id=video.id, text=text.strip(), created_by_user_id=actor)
        s.add(brief)
        s.flush()
        last = s.scalar(select(func.max(Screenplay.version)).where(Screenplay.video_id == video.id)) or 0
        sp = Screenplay(video_id=video.id, version=last + 1, parent_id=parent.id if parent else None,
                        brief_id=brief.id, render_settings=render_settings)
        s.add(sp)
        s.flush()
        run = PipelineRun(project_id=video.project_id, video_id=video.id, screenplay_id=sp.id, client_ref=client_ref,
                          status=RunStatus.QUEUED, current_stage=Stage.SCREENPLAY, started_by_user_id=actor)
        s.add(run)
        s.flush()
        publish(s, EventTypes.RUN_STARTED, project_id=video.project_id, run=run,
                payload={"screenplay_id": sp.id, "version": sp.version, "change": parent is not None})
        return run

    # ======================================================================== reviews

    def approve(self, actor: uuid.UUID, screenplay_id: uuid.UUID, comment: str | None = None) -> dto.RunDTO:
        """Pass the review open on this screenplay version; production moves to the next stage."""
        with session_scope(self._sf) as s:
            sp = self._screenplay(s, actor, screenplay_id)
            run, review = self._open_review(s, sp, set(Review))
            reviews.approve(s, run, sp, review, comment)
            s.flush()
            return dto.RunDTO.model_validate(run)

    def request_changes(self, actor: uuid.UUID, screenplay_id: uuid.UUID, comment: str) -> dto.RunDTO:
        """Redo the reviewed stage with the comment as feedback (the final review re-animates the clips)."""
        if not comment or not comment.strip():
            raise ValidationFailed("say what should change")
        with session_scope(self._sf) as s:
            sp = self._screenplay(s, actor, screenplay_id)
            run, review = self._open_review(s, sp, set(Review))
            reviews.request_changes(s, run, sp, review, comment.strip())
            s.flush()
            return dto.RunDTO.model_validate(run)

    # ---------------------------------------------------------------- edits and redos during a review

    def edit_shot(self, actor: uuid.UUID, shot_id: uuid.UUID, *, description: str | None = None,
                  camera: str | None = None, lighting: str | None = None, duration_s: float | None = None,
                  label: str | None = None) -> dto.ShotDTO:
        """Screenplay review: edit a shot. Its frames and clip (if copied from an earlier version) are redone."""
        with session_scope(self._sf) as s:
            shot = self._get(s, Shot, shot_id, "shot")
            sp = self._screenplay(s, actor, shot.screenplay_id)
            run, _ = self._open_review(s, sp, {Review.SCREENPLAY})
            if duration_s is not None:
                allowed = self._registry.capabilities(RenderSettings.model_validate(sp.render_settings)
                                                      .video_model).durations_s
                if allowed and duration_s not in allowed:
                    raise ValidationFailed(f"duration must be one of {[float(a) for a in allowed]}")
                shot.duration_s = float(duration_s)
            for field, value in (("description", description), ("camera", camera), ("lighting", lighting),
                                 ("label", label)):
                if value is not None and value.strip():
                    setattr(shot, field, value.strip())
            clear_frame(s, sp, shot.position, replan=True)
            clear_frame(s, sp, shot.position + 1, replan=True)
            self._edited(s, run, sp, "shot", shot.id)
            return self._shot_dto(s, shot)

    def edit_character(self, actor: uuid.UUID, character_id: uuid.UUID, **changes: Any) -> dto.DesignDTO:
        return self._edit_design(actor, "character", character_id, **changes)

    def edit_prop(self, actor: uuid.UUID, prop_id: uuid.UUID, **changes: Any) -> dto.DesignDTO:
        return self._edit_design(actor, "prop", prop_id, **changes)

    def edit_location(self, actor: uuid.UUID, location_id: uuid.UUID, **changes: Any) -> dto.DesignDTO:
        return self._edit_design(actor, "location", location_id, **changes)

    def _edit_design(self, actor: uuid.UUID, kind: str, design_id: uuid.UUID, *, name: str | None = None,
                     description: str | None = None) -> dto.DesignDTO:
        """Screenplay or designs review: edit a character, prop or location. At the designs review its image
        is redrawn at once; frames showing it are redrawn later."""
        with session_scope(self._sf) as s:
            row = self._get(s, DESIGN_TABLES[kind], design_id, kind)
            sp = self._screenplay(s, actor, row.screenplay_id)
            run, review = self._open_review(s, sp, {Review.SCREENPLAY, Review.DESIGNS})
            if name is not None and name.strip():
                row.name = name.strip()
            if description is not None and description.strip():
                row.description = description.strip()
            clear_design(s, sp, row.key)
            if review == Review.DESIGNS:
                reviews.rerun(run, Stage.DESIGNS)
            self._edited(s, run, sp, kind, row.id)
            return self._design_dto(s, kind, row)

    def regenerate_design(self, actor: uuid.UUID, kind: str, design_id: uuid.UUID,
                          note: str | None = None) -> dto.RunDTO:
        """Designs review: draw this character's, prop's or location's image again (with an optional note)."""
        if kind not in DESIGN_TABLES:
            raise ValidationFailed(f"kind must be one of {list(DESIGN_TABLES)}")
        with session_scope(self._sf) as s:
            row = self._get(s, DESIGN_TABLES[kind], design_id, kind)
            sp = self._screenplay(s, actor, row.screenplay_id)
            run, _ = self._open_review(s, sp, {Review.DESIGNS})
            clear_design(s, sp, row.key)
            style = StyleGuide.model_validate(s.get(Project, run.project_id).style_guide or {})
            row.image_prompt = design_prompt(style, kind, row, note.strip() if note else None)
            reviews.rerun(run, Stage.DESIGNS)
            s.flush()
            return dto.RunDTO.model_validate(run)

    def regenerate_keyframe(self, actor: uuid.UUID, keyframe_id: uuid.UUID, note: str | None = None) -> dto.RunDTO:
        """Keyframes review: draw this frame again (with an optional note added to its prompt)."""
        with session_scope(self._sf) as s:
            kf = self._get(s, Keyframe, keyframe_id, "keyframe")
            sp = self._screenplay(s, actor, kf.screenplay_id)
            run, _ = self._open_review(s, sp, {Review.KEYFRAMES})
            clear_frame(s, sp, kf.position, replan=False, note=note.strip() if note else None)
            reviews.rerun(run, Stage.KEYFRAMES)
            s.flush()
            return dto.RunDTO.model_validate(run)

    def regenerate_clip(self, actor: uuid.UUID, shot_id: uuid.UUID, note: str | None = None) -> dto.RunDTO:
        """Final review: animate this shot again (with an optional motion note) and re-assemble."""
        with session_scope(self._sf) as s:
            shot = self._get(s, Shot, shot_id, "shot")
            sp = self._screenplay(s, actor, shot.screenplay_id)
            run, _ = self._open_review(s, sp, {Review.FINAL})
            prompt = shot.motion_prompt
            clear_clip(shot)
            if prompt:  # keep the motion prompt, plus the note; without one the Motion Director writes it
                shot.motion_prompt = f"{prompt} {note.strip()}" if note and note.strip() else prompt
            reviews.rerun(run, Stage.CLIPS)
            s.flush()
            return dto.RunDTO.model_validate(run)

    # ======================================================================== runs

    def cancel_run(self, actor: uuid.UUID, run_id: uuid.UUID) -> dto.RunDTO:
        """Stop a run that is queued, waiting for a review, or failed. The finished version stays current."""
        with session_scope(self._sf) as s:
            run = self._run(s, actor, run_id)
            if run.status == RunStatus.RUNNING:
                raise InvalidState("the run is working right now; cancel it when it reaches a review")
            if run.status not in (RunStatus.QUEUED, RunStatus.WAITING_FOR_HUMAN, RunStatus.FAILED):
                raise InvalidState(f"the run is already {run.status.value}")
            run.status, run.finished_at = RunStatus.CANCELLED, utcnow()
            s.get(Screenplay, run.screenplay_id).status = ScreenplayStatus.CANCELLED
            publish(s, EventTypes.RUN_CANCELLED, project_id=run.project_id, run=run,
                    payload={"screenplay_id": run.screenplay_id})
            s.flush()
            return dto.RunDTO.model_validate(run)

    def retry_run(self, actor: uuid.UUID, run_id: uuid.UUID) -> dto.RunDTO:
        """Resume a failed run from the stage it failed in (finished items are kept)."""
        with session_scope(self._sf) as s:
            run = self._run(s, actor, run_id)
            if run.status != RunStatus.FAILED:
                raise InvalidState("only failed runs can be retried")
            run.status, run.error, run.finished_at = RunStatus.QUEUED, None, None
            s.flush()
            return dto.RunDTO.model_validate(run)

    def get_run(self, actor: uuid.UUID, run_id: uuid.UUID) -> dto.RunDTO:
        with session_scope(self._sf) as s:
            return dto.RunDTO.model_validate(self._run(s, actor, run_id))

    def list_runs(self, actor: uuid.UUID, video_id: uuid.UUID) -> list[dto.RunDTO]:
        with session_scope(self._sf) as s:
            self._video(s, actor, video_id)
            rows = s.scalars(select(PipelineRun).where(PipelineRun.video_id == video_id)
                             .order_by(PipelineRun.created_at.desc()))
            return [dto.RunDTO.model_validate(r) for r in rows]

    def run_report(self, actor: uuid.UUID, run_id: uuid.UUID) -> dto.RunReport:
        """Everything the run did: agent calls and generations with cost and latency (also the eval data source)."""
        with session_scope(self._sf) as s:
            run = self._run(s, actor, run_id)
            agent_runs = [dto.AgentRunDTO.model_validate(a) for a in s.scalars(
                select(AgentRun).where(AgentRun.pipeline_run_id == run.id).order_by(AgentRun.created_at))]
            gens = [dto.GenerationDTO.model_validate(g) for g in s.scalars(
                select(Generation).where(Generation.pipeline_run_id == run.id).order_by(Generation.created_at))]
            llm_cost = sum(a.cost for a in agent_runs)
            gen_cost = sum(g.cost or 0.0 for g in gens)
            return dto.RunReport(run=dto.RunDTO.model_validate(run), agent_runs=agent_runs, generations=gens,
                                 llm_cost=round(llm_cost, 6), generation_cost=round(gen_cost, 6),
                                 total_cost=round(llm_cost + gen_cost, 6))

    # ======================================================================== screenplays

    def list_screenplays(self, actor: uuid.UUID, video_id: uuid.UUID) -> list[dto.ScreenplaySummary]:
        with session_scope(self._sf) as s:
            self._video(s, actor, video_id)
            rows = s.scalars(select(Screenplay).where(Screenplay.video_id == video_id)
                             .order_by(Screenplay.version.desc()))
            return [self._summary(s, sp) for sp in rows]

    def get_screenplay(self, actor: uuid.UUID, screenplay_id: uuid.UUID) -> dto.ScreenplayDTO:
        with session_scope(self._sf) as s:
            return self._screenplay_dto(s, self._screenplay(s, actor, screenplay_id))

    def diff_screenplays(self, actor: uuid.UUID, base_id: uuid.UUID, other_id: uuid.UUID) -> dto.ScreenplayDiff:
        """What changed between two versions of a video: shots by position, designs by key."""
        with session_scope(self._sf) as s:
            base, other = self._screenplay(s, actor, base_id), self._screenplay(s, actor, other_id)
            if base.video_id != other.video_id:
                raise ValidationFailed("both versions must belong to the same video")
            a, b = self._screenplay_dto(s, base), self._screenplay_dto(s, other)
            shots = [_shot_diff(i, x, y) for i, (x, y) in enumerate(_pairs(a.shots, b.shots))]
            designs = []
            for kind_a, kind_b in ((a.characters, b.characters), (a.props, b.props), (a.locations, b.locations)):
                before, after = {d.key: d for d in kind_a}, {d.key: d for d in kind_b}
                for key in sorted(before.keys() | after.keys()):
                    x, y = before.get(key), after.get(key)
                    if x and y and x.description == y.description and x.name == y.name:
                        continue
                    designs.append(dto.DesignDiff(
                        kind=(x or y).kind, key=key, name=(y or x).name,
                        change="added" if x is None else "removed" if y is None else "changed",
                        before_description=x.description if x else None,
                        after_description=y.description if y else None))
            changed = sum(1 for d in shots if d.change != "unchanged")
            return dto.ScreenplayDiff(base_id=base.id, other_id=other.id, base_version=base.version,
                                      other_version=other.version, shots=shots, designs=designs,
                                      reused_shots=len(shots) - changed, changed_shots=changed)

    # ======================================================================== events & media

    def events_since(self, actor: uuid.UUID, cursor: int = 0, *, video_id: uuid.UUID | None = None,
                     limit: int = 200) -> list[dto.EventDTO]:
        with session_scope(self._sf) as s:
            project_ids = list(s.scalars(select(Project.id).where(Project.owner_user_id == actor)))
            events = read_since(s, cursor, project_ids=project_ids, limit=limit)
            if video_id is not None:
                events = [e for e in events if e.video_id == video_id]
            return [dto.EventDTO.model_validate(e) for e in events]

    def latest_event_id(self) -> int:
        with session_scope(self._sf) as s:
            return s.scalar(select(DomainEvent.id).order_by(DomainEvent.id.desc()).limit(1)) or 0

    def media_file(self, actor: uuid.UUID, media_id: uuid.UUID) -> tuple[dto.MediaDTO, Path]:
        with session_scope(self._sf) as s:
            media = self._get(s, MediaFile, media_id, "media")
            self._project(s, actor, media.project_id)
            return dto.MediaDTO.model_validate(media), self._media.local_path(media)

    # ======================================================================== internals: access

    @staticmethod
    def _get(s: Session, table, row_id: uuid.UUID, what: str):
        row = s.get(table, row_id)
        if row is None:
            raise NotFound(f"{what} not found")
        return row

    def _user(self, s: Session, user_id: uuid.UUID) -> User:
        return self._get(s, User, user_id, "user")

    def _project(self, s: Session, actor: uuid.UUID, project_id: uuid.UUID) -> Project:
        project = self._get(s, Project, project_id, "project")
        if project.owner_user_id != actor:
            raise PermissionDenied("not your project")
        return project

    def _video(self, s: Session, actor: uuid.UUID, video_id: uuid.UUID) -> Video:
        video = self._get(s, Video, video_id, "video")
        self._project(s, actor, video.project_id)
        return video

    def _screenplay(self, s: Session, actor: uuid.UUID, screenplay_id: uuid.UUID) -> Screenplay:
        sp = self._get(s, Screenplay, screenplay_id, "screenplay")
        self._video(s, actor, sp.video_id)
        return sp

    def _run(self, s: Session, actor: uuid.UUID, run_id: uuid.UUID) -> PipelineRun:
        run = self._get(s, PipelineRun, run_id, "run")
        self._project(s, actor, run.project_id)
        return run

    def _open_review(self, s: Session, sp: Screenplay, allowed: set[Review]) -> tuple[PipelineRun, Review]:
        review = reviews.open_review(sp)
        run = s.scalar(select(PipelineRun).where(PipelineRun.screenplay_id == sp.id,
                                                 PipelineRun.status == RunStatus.WAITING_FOR_HUMAN))
        if run is None or review not in allowed:
            names = " or ".join(sorted(r.value for r in allowed))
            raise InvalidState(f"this is only possible while the {names} review is open")
        return run, review

    def _edited(self, s: Session, run: PipelineRun, sp: Screenplay, what: str, row_id: uuid.UUID) -> None:
        s.flush()
        run.est_cost = estimate_cost(s, sp, self._registry, self._config.default_image_model,
                                     self._config.default_video_model)
        publish(s, f"{what}.edited", project_id=run.project_id, run=run,
                payload={"screenplay_id": sp.id, "id": row_id})
        s.flush()

    def _validate_render_settings(self, rs: RenderSettings) -> RenderSettings:
        try:
            video = self._registry.capabilities(rs.video_model or self._config.default_video_model)
            image = self._registry.capabilities(rs.image_model or self._config.default_image_model)
        except CapabilityError as exc:
            raise ValidationFailed(str(exc)) from exc
        if video.kind != MediaKind.VIDEO or image.kind != MediaKind.IMAGE:
            raise ValidationFailed("video_model must be a video model and image_model an image model")
        if video.resolutions and rs.resolution not in video.resolutions:
            raise ValidationFailed(f"{video.display_name} supports resolutions {list(video.resolutions)}")
        if video.aspect_ratios and rs.aspect_ratio not in video.aspect_ratios:
            raise ValidationFailed(f"{video.display_name} supports aspect ratios {list(video.aspect_ratios)}")
        if rs.generate_audio and not video.native_audio:
            raise ValidationFailed(f"{video.display_name} cannot generate audio")
        if rs.generate_audio and not video.audio_with_end_frame:
            raise ValidationFailed(f"{video.display_name} cannot generate audio together with an end frame")
        if not 1 <= rs.fps <= 60:
            raise ValidationFailed("fps must be between 1 and 60")
        return rs

    # ======================================================================== internals: DTOs

    def _media_dto(self, s: Session, media_id: uuid.UUID | None) -> dto.MediaDTO | None:
        media = s.get(MediaFile, media_id) if media_id else None
        return dto.MediaDTO.model_validate(media) if media else None

    def _video_dto(self, s: Session, video: Video) -> dto.VideoDTO:
        latest = s.scalar(select(Screenplay).where(Screenplay.video_id == video.id)
                          .order_by(Screenplay.version.desc()).limit(1))
        return dto.VideoDTO(id=video.id, project_id=video.project_id, title=video.title,
                            target_duration_s=video.target_duration_s,
                            current_screenplay_id=video.current_screenplay_id,
                            latest=self._summary(s, latest) if latest else None, created_at=video.created_at)

    def _summary_fields(self, s: Session, sp: Screenplay) -> dict[str, Any]:
        run = s.scalar(select(PipelineRun).where(PipelineRun.screenplay_id == sp.id)
                       .order_by(PipelineRun.created_at.desc()).limit(1))
        review = reviews.open_review(sp)
        return dict(id=sp.id, video_id=sp.video_id, version=sp.version, parent_id=sp.parent_id,
                    request=s.get(Brief, sp.brief_id).text, status=sp.status.value,
                    review=review.value if review else None, title=sp.title, logline=sp.logline,
                    media_id=sp.final_media_id, created_at=sp.created_at,
                    run=dto.RunDTO.model_validate(run) if run else None)

    def _summary(self, s: Session, sp: Screenplay) -> dto.ScreenplaySummary:
        return dto.ScreenplaySummary(**self._summary_fields(s, sp))

    def _design_dto(self, s: Session, kind: str, row) -> dto.DesignDTO:
        return dto.DesignDTO(id=row.id, kind=kind, key=row.key, name=row.name, description=row.description,
                             attributes=dict(row.attributes or {}), image_prompt=row.image_prompt,
                             image=self._media_dto(s, row.image_media_id))

    def _shot_dto(self, s: Session, shot: Shot) -> dto.ShotDTO:
        chars, props, place = cast_of(s, shot)
        return dto.ShotDTO(
            id=shot.id, position=shot.position, label=shot.label, description=shot.description, camera=shot.camera,
            lighting=shot.lighting, duration_s=shot.duration_s, transition_out=shot.transition_out.value,
            location=dto.CastDTO(key=place.key, name=place.name) if place else None,
            characters=[dto.CastDTO(key=c.key, name=c.name, note=n) for c, n in chars],
            props=[dto.CastDTO(key=p.key, name=p.name, note=n) for p, n in props],
            motion_prompt=shot.motion_prompt, clip=self._media_dto(s, shot.clip_media_id))

    def _screenplay_dto(self, s: Session, sp: Screenplay) -> dto.ScreenplayDTO:
        shots = [self._shot_dto(s, shot) for shot in shots_of(s, sp.id)]
        return dto.ScreenplayDTO(
            **self._summary_fields(s, sp), synopsis=sp.synopsis,
            render_settings=RenderSettings.model_validate(sp.render_settings),
            total_duration_s=sum(x.duration_s for x in shots), change_plan=sp.change_plan,
            characters=[self._design_dto(s, "character", r) for r in designs_of(s, sp.id, "character")],
            props=[self._design_dto(s, "prop", r) for r in designs_of(s, sp.id, "prop")],
            locations=[self._design_dto(s, "location", r) for r in designs_of(s, sp.id, "location")],
            shots=shots,
            keyframes=[dto.KeyframeDTO(id=k.id, position=k.position, description=k.description, prompt=k.prompt,
                                       element_keys=list(k.element_keys or []),
                                       image=self._media_dto(s, k.image_media_id)) for k in keyframes_of(s, sp.id)],
            timeline=list(sp.timeline or []), media=self._media_dto(s, sp.final_media_id))


def _check_duration(seconds: float) -> None:
    if not 4 <= seconds <= 600:
        raise ValidationFailed("target duration must be between 4 and 600 seconds")


def _pairs(a: list, b: list) -> list[tuple]:
    n = max(len(a), len(b))
    return [(a[i] if i < len(a) else None, b[i] if i < len(b) else None) for i in range(n)]


def _shot_diff(position: int, x: dto.ShotDTO | None, y: dto.ShotDTO | None) -> dto.ShotDiff:
    if x is None or y is None:
        return dto.ShotDiff(position=position, change="added" if x is None else "removed", before=x, after=y)
    changed = []
    if (x.description, x.camera, x.lighting, x.label) != (y.description, y.camera, y.lighting, y.label):
        changed.append("text")
    if x.duration_s != y.duration_s:
        changed.append("duration")
    if (x.location, x.characters, x.props) != (y.location, y.characters, y.props):
        changed.append("cast")
    if (x.clip.id if x.clip else None) != (y.clip.id if y.clip else None):
        changed.append("clip")
    return dto.ShotDiff(position=position, change="changed" if changed else "unchanged", changed=changed,
                        before=x, after=y)
