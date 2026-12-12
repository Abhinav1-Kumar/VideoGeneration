"""`vg`: command-line interface to the core.

The CLI is an interface plugin: it only uses vidgen.app (CoreService + DTOs) and drives the
pipeline inline, printing core events as progress.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from vidgen.app import Core, CoreError, build_core, dto
from vidgen.config import Settings
from vidgen.logs import configure_logging

from . import session as cli_session

app = typer.Typer(help="Agent-based video generation (CLI).", no_args_is_help=True)
project_app = typer.Typer(help="Projects.", no_args_is_help=True)
video_app = typer.Typer(help="Videos.", no_args_is_help=True)
app.add_typer(project_app, name="project")
app.add_typer(video_app, name="video")
console = Console()

REVIEW_HELP = {
    "screenplay": "Read the screenplay (`vg show`). `vg edit-shot` / `vg edit-design` to tweak it.",
    "designs": "Look at the character, prop and location images. `vg regen-design` to redraw one.",
    "keyframes": "Look at the storyboard frames. `vg regen-keyframe` to redraw one.",
    "final": "Watch the result (`vg show` prints the file). `vg regen-clip` to re-animate one shot.",
}


# ----------------------------------------------------------------------------- plumbing


def _core() -> Core:
    settings = Settings()
    configure_logging(settings, console_level="WARNING")  # the console shows progress; details go to the log file
    return build_core(settings)


def _actor(core: Core) -> uuid.UUID:
    user_id = cli_session.load(core.settings.database_url)
    if user_id is None:
        console.print("[red]Not logged in.[/red] Run `vg login you@example.com` first.")
        raise typer.Exit(1)
    return user_id


def _fail(exc: CoreError) -> None:
    console.print(f"[red]{type(exc).__name__}:[/red] {exc}")
    raise typer.Exit(1)


async def _drive(core: Core, actor: uuid.UUID, cursor: int) -> None:
    """Run queued work inline while printing the events it produces."""
    task = asyncio.create_task(core.run_pending())
    while True:
        for event in core.service.events_since(actor, cursor):
            cursor = event.id
            _print_event(event)
        if task.done():
            break
        await asyncio.sleep(0.2)
    for event in core.service.events_since(actor, cursor):
        _print_event(event)
    task.result()


def _print_event(e: dto.EventDTO) -> None:
    p = e.payload
    if e.type == "stage.started":
        console.print(f"  [cyan]▸[/cyan] {p['stage'].replace('_', ' ')}…")
    elif e.type == "artifact.ready":
        console.print(f"    [dim]✓ {p['artifact'].replace('_', ' ')} ready[/dim]")
    elif e.type == "review.requested":
        cost = f" (estimated cost of what is left ${p['estimated_cost']:.2f})" if p.get("estimated_cost") else ""
        console.print(f"  [yellow]⏸ waiting for your {p['review']} review{cost}[/yellow]")
        console.print(f"    {REVIEW_HELP.get(p['review'], '')}")
        console.print(f"    Approve: [bold]vg approve {e.video_id}[/bold]   "
                      f"Ask for changes: [bold]vg changes {e.video_id} \"…\"[/bold]")
    elif e.type == "review.decided" and p.get("comment") == "auto-approved":
        console.print(f"    [dim]auto-approved {p['review']}[/dim]")
    elif e.type == "video.ready":
        console.print(f"  [green]✔ video ready[/green]  `vg show {e.video_id}`")
    elif e.type == "stage.progress" and p.get("summary"):
        console.print(f"    plan: {p['summary']}")
    elif e.type == "run.failed":
        console.print(f"  [red]✘ failed in {p.get('stage')}: {p.get('error')}[/red]  retry: vg retry {e.pipeline_run_id}")


def _run(coro) -> None:
    asyncio.run(coro)


# ----------------------------------------------------------------------------- identity


@app.command()
def login(email: str, name: Annotated[str, typer.Option(help="Display name")] = "") -> None:
    """Sign in as EMAIL (created on first use)."""
    core = _core()
    try:
        user = core.service.login("cli", email.lower(), email.lower(), name)
    except CoreError as exc:
        _fail(exc)
    cli_session.save(core.settings.database_url, user.id)
    console.print(f"Logged in as [bold]{user.email}[/bold]")


@app.command()
def logout() -> None:
    core = _core()
    cli_session.save(core.settings.database_url, None)
    console.print("Logged out.")


@app.command()
def whoami() -> None:
    core = _core()
    user = core.service.get_user(_actor(core))
    console.print(f"{user.display_name} <{user.email}>  [dim]{user.id}[/dim]")


@app.command()
def models(kind: Annotated[str | None, typer.Option(help="image or video")] = None) -> None:
    """List available image/video models and their capabilities."""
    table = Table("model", "kind", "resolutions", "durations (s)", "end frame", "audio", "refs", "cost")
    for m in _core().service.list_models(kind):
        cost = f"${m.cost_per_second}/s" if m.cost_per_second else (f"${m.cost_per_image}/img" if m.cost_per_image else "?")
        durations = ", ".join(f"{d:g}" for d in m.durations_s[:6]) + ("…" if len(m.durations_s) > 6 else "")
        table.add_row(m.model_id, m.kind, ", ".join(m.resolutions), durations, "✓" if m.supports_end_frame else "",
                      "✓" if m.native_audio else "", str(m.max_reference_images), cost)
    console.print(table)


# ----------------------------------------------------------------------------- projects


@project_app.command("create")
def project_create(
    name: str,
    aspect: str = "16:9",
    resolution: str = "720p",
    fps: int = 24,
    audio: Annotated[bool, typer.Option("--audio/--no-audio")] = False,
    video_model: str | None = None,
    image_model: str | None = None,
    style: Annotated[str | None, typer.Option(help="Visual style, e.g. 'hand-drawn watercolor'")] = None,
    auto_approve: bool = False,
) -> None:
    core = _core()
    try:
        project = core.service.create_project(
            _actor(core), name,
            render_settings=dto.RenderSettings(aspect_ratio=aspect, resolution=resolution, fps=fps,
                                               generate_audio=audio, video_model=video_model, image_model=image_model),
            style_guide=dto.StyleGuide(visual_style=style) if style else None, auto_approve=auto_approve)
    except CoreError as exc:
        _fail(exc)
    console.print(f"Created project [bold]{project.name}[/bold]  {project.id}")


@project_app.command("list")
def project_list() -> None:
    core = _core()
    table = Table("id", "name", "settings", "auto-approve")
    for p in core.service.list_projects(_actor(core)):
        rs = p.render_settings
        table.add_row(str(p.id), p.name, f"{rs.aspect_ratio} {rs.resolution} {rs.fps}fps"
                      f"{' +audio' if rs.generate_audio else ''} {rs.video_model or 'default'}",
                      "yes" if p.auto_approve else "")
    console.print(table)


# ----------------------------------------------------------------------------- videos


@video_app.command("create")
def video_create(project_id: uuid.UUID, title: str = "",
                 duration: Annotated[float, typer.Option(help="Target length in seconds")] = 30.0) -> None:
    core = _core()
    try:
        video = core.service.create_video(_actor(core), project_id, title, duration)
    except CoreError as exc:
        _fail(exc)
    console.print(f"Created video {video.id}. Describe it with: vg brief {video.id} \"…\"")


@video_app.command("list")
def video_list(project_id: uuid.UUID) -> None:
    core = _core()
    table = Table("id", "title", "target", "latest version", "status")
    for v in core.service.list_videos(_actor(core), project_id):
        lv = v.latest
        table.add_row(str(v.id), v.title, f"{v.target_duration_s:g}s", f"v{lv.version}" if lv else "-",
                      lv.status if lv else "no brief yet")
    console.print(table)


@app.command()
def brief(video_id: uuid.UUID, text: str,
          duration: Annotated[float | None, typer.Option(help="Target length in seconds")] = None) -> None:
    """Describe VIDEO_ID and start production (the Screenwriter writes the screenplay)."""
    core = _core()
    actor = _actor(core)
    cursor = core.service.latest_event_id()
    try:
        core.service.submit_brief(actor, video_id, text, target_duration_s=duration, client_ref="cli")
    except CoreError as exc:
        _fail(exc)
    _run(_drive(core, actor, cursor))


@app.command()
def new(
    text: str,
    duration: Annotated[float, typer.Option(help="Target length in seconds")] = 30.0,
    project: Annotated[uuid.UUID | None, typer.Option(help="Existing project id")] = None,
    auto_approve: bool = False,
) -> None:
    """One step: (project) + video + brief, then run. `vg new "…" --auto-approve` runs to the end."""
    core = _core()
    actor = _actor(core)
    try:
        if project is None:
            project = core.service.create_project(actor, "Quick videos", auto_approve=auto_approve).id
        elif auto_approve:
            core.service.update_project(actor, project, auto_approve=True)
        video = core.service.create_video(actor, project, "", duration)
        cursor = core.service.latest_event_id()
        core.service.submit_brief(actor, video.id, text, client_ref="cli")
    except CoreError as exc:
        _fail(exc)
    console.print(f"Video {video.id}")
    _run(_drive(core, actor, cursor))


# ----------------------------------------------------------------------------- reviews


def _in_review(core: Core, actor: uuid.UUID, video_id: uuid.UUID) -> dto.ScreenplaySummary:
    latest = core.service.get_video(actor, video_id).latest
    if latest is None or latest.review is None:
        console.print("Nothing is waiting for review on this video.")
        raise typer.Exit(1)
    return latest


def _act(core: Core, actor: uuid.UUID, command) -> None:
    """Run a core command, then drive the work it queued."""
    cursor = core.service.latest_event_id()
    try:
        command()
    except CoreError as exc:
        _fail(exc)
    _run(_drive(core, actor, cursor))


@app.command()
def approve(video_id: uuid.UUID, comment: str | None = None) -> None:
    """Approve the review open on VIDEO_ID and continue."""
    core = _core()
    actor = _actor(core)
    sp = _in_review(core, actor, video_id)
    console.print(f"Approved the {sp.review} review.")
    _act(core, actor, lambda: core.service.approve(actor, sp.id, comment))


@app.command()
def changes(video_id: uuid.UUID, comment: str) -> None:
    """Ask for changes at the open review; the stage is redone with your comment."""
    core = _core()
    actor = _actor(core)
    sp = _in_review(core, actor, video_id)
    _act(core, actor, lambda: core.service.request_changes(actor, sp.id, comment))


@app.command("edit-shot")
def edit_shot(shot_id: uuid.UUID, description: str | None = None, camera: str | None = None,
              lighting: str | None = None, duration: float | None = None, label: str | None = None) -> None:
    """Edit a shot (screenplay review)."""
    core = _core()
    try:
        shot = core.service.edit_shot(_actor(core), shot_id, description=description, camera=camera,
                                      lighting=lighting, duration_s=duration, label=label)
    except CoreError as exc:
        _fail(exc)
    console.print(f"Shot {shot.position + 1} updated.")


@app.command("edit-design")
def edit_design(kind: Annotated[str, typer.Argument(help="character, prop or location")], design_id: uuid.UUID,
                description: str | None = None, name: str | None = None) -> None:
    """Edit a character, prop or location (screenplay or designs review)."""
    core = _core()
    actor = _actor(core)
    edit = {"character": core.service.edit_character, "prop": core.service.edit_prop,
            "location": core.service.edit_location}.get(kind)
    if edit is None:
        console.print("[red]kind must be character, prop or location[/red]")
        raise typer.Exit(1)
    _act(core, actor, lambda: console.print(f"{edit(actor, design_id, description=description, name=name).name} "
                                            "updated."))


@app.command("regen-design")
def regen_design(kind: Annotated[str, typer.Argument(help="character, prop or location")], design_id: uuid.UUID,
                 note: str | None = None) -> None:
    """Redraw a character's, prop's or location's image (designs review)."""
    core = _core()
    actor = _actor(core)
    _act(core, actor, lambda: core.service.regenerate_design(actor, kind, design_id, note))


@app.command("regen-keyframe")
def regen_keyframe(keyframe_id: uuid.UUID, note: str | None = None) -> None:
    """Redraw one storyboard frame (keyframes review). Both shots that share it use the new frame."""
    core = _core()
    actor = _actor(core)
    _act(core, actor, lambda: core.service.regenerate_keyframe(actor, keyframe_id, note))


@app.command("regen-clip")
def regen_clip(shot_id: uuid.UUID, note: str | None = None) -> None:
    """Re-animate one shot (final review), e.g. --note "slower, the camera pushes in"."""
    core = _core()
    actor = _actor(core)
    _act(core, actor, lambda: core.service.regenerate_clip(actor, shot_id, note))


# ----------------------------------------------------------------------------- changes to finished videos


@app.command()
def change(video_id: uuid.UUID, instruction: str) -> None:
    """Change a finished video, e.g. "make shot 2 happen at night" or "at 0:12 the key should glow red".
    A new screenplay version is made; only what the change touches is regenerated."""
    core = _core()
    actor = _actor(core)
    _act(core, actor, lambda: core.service.request_change(actor, video_id, instruction, client_ref="cli"))


@app.command()
def versions(video_id: uuid.UUID) -> None:
    """Screenplay versions of a video."""
    core = _core()
    actor = _actor(core)
    current = core.service.get_video(actor, video_id).current_screenplay_id
    table = Table("version", "status", "request", "cost", "id")
    for v in core.service.list_screenplays(actor, video_id):
        table.add_row(f"v{v.version}{' (current)' if v.id == current else ''}", v.status, v.request[:50],
                      f"${v.run.actual_cost:.2f}" if v.run else "", str(v.id))
    console.print(table)


@app.command()
def diff(video_id: uuid.UUID,
         base: Annotated[int | None, typer.Option("--from", help="Version number (default: the parent)")] = None,
         other: Annotated[int | None, typer.Option("--to", help="Version number (default: the latest)")] = None) -> None:
    """What changed between two screenplay versions, shot by shot."""
    core = _core()
    actor = _actor(core)
    all_versions = {v.version: v for v in core.service.list_screenplays(actor, video_id)}
    if not all_versions:
        console.print("No versions yet.")
        raise typer.Exit(1)
    to = all_versions[other] if other else all_versions[max(all_versions)]
    frm = all_versions.get(base) if base else next((v for v in all_versions.values() if v.id == to.parent_id), None)
    if frm is None:
        console.print("Nothing to compare with: give --from.")
        raise typer.Exit(1)
    d = core.service.diff_screenplays(actor, frm.id, to.id)
    console.print(f"v{d.base_version} → v{d.other_version}: {d.changed_shots} shot(s) changed, "
                  f"{d.reused_shots} reused")
    for s in d.shots:
        mark = {"unchanged": "[dim]=[/dim]", "changed": "[yellow]~[/yellow]", "added": "[green]+[/green]",
                "removed": "[red]-[/red]"}[s.change]
        text = (s.after or s.before).description
        console.print(f"  {mark} shot {s.position + 1}{' (' + ', '.join(s.changed) + ')' if s.changed else ''}: {text}")
    for e in d.designs:
        console.print(f"  [yellow]~[/yellow] {e.kind} {e.name} ({e.change}): {e.after_description or ''}")


@app.command()
def cancel(run_id: uuid.UUID) -> None:
    """Cancel a run that is waiting for review (or failed). A cancelled change leaves the video as it was."""
    core = _core()
    try:
        run = core.service.cancel_run(_actor(core), run_id)
    except CoreError as exc:
        _fail(exc)
    console.print(f"Run {run.id} cancelled.")


# ----------------------------------------------------------------------------- inspection


@app.command()
def show(video_id: uuid.UUID,
         version: Annotated[int | None, typer.Option(help="Version number (default: the latest)")] = None) -> None:
    """Print a screenplay version: its characters, props, locations, shots, storyboard and files."""
    core = _core()
    actor = _actor(core)
    try:
        summaries = {v.version: v for v in core.service.list_screenplays(actor, video_id)}
        if not summaries:
            console.print("No brief yet.")
            return
        sp = core.service.get_screenplay(actor, summaries[version or max(summaries)].id)
    except CoreError as exc:
        _fail(exc)

    def path(media) -> str:
        return str(core.service.media_file(actor, media.id)[1]) if media else "-"

    console.print(f"[bold]{sp.title or 'Untitled'}[/bold]  v{sp.version}  [cyan]{sp.status}[/cyan]  "
                  f"{sp.total_duration_s:g}s  {sp.render_settings.aspect_ratio} {sp.render_settings.resolution}")
    console.print(f"[dim]request:[/dim] {sp.request}")
    if sp.logline:
        console.print(f"[italic]{sp.logline}[/italic]")
    if sp.review:
        console.print(f"[yellow]Waiting for your {sp.review} review.[/yellow]")
    if sp.change_plan:
        work = sp.change_plan.get("work", {})
        console.print(f"\n[bold]Change[/bold] {sp.change_plan['plan']['summary']}")
        console.print(f"  regenerates {work.get('designs', 0)} design image(s), {work.get('keyframes', 0)} frame(s), "
                      f"{work.get('clips', 0)} clip(s)")

    for title, items in (("Characters", sp.characters), ("Props", sp.props), ("Locations", sp.locations)):
        if items:
            console.print(f"\n[bold]{title}[/bold]")
        for d in items:
            console.print(f"  {d.name} [dim]({d.key}) {d.id}[/dim]\n    {d.description}")
            if d.image:
                console.print(f"    image: {path(d.image)}")

    console.print("\n[bold]Shots[/bold]")
    for s in sp.shots:
        console.print(f"  {s.position + 1}. {s.label}  {s.duration_s:g}s  [dim]{s.id}[/dim]")
        console.print(f"     {s.description}")
        console.print(f"     camera: {s.camera} · lighting: {s.lighting}")
        cast = [f"@{s.location.key}"] if s.location else []
        cast += [c.key + (f" ({c.note})" if c.note else "") for c in s.characters + s.props]
        if cast:
            console.print(f"     in shot: {', '.join(cast)}")
        if s.clip:
            console.print(f"     clip: {path(s.clip)}")

    if sp.keyframes:
        console.print("\n[bold]Storyboard[/bold] (frame i ends shot i and starts shot i+1)")
        for k in sp.keyframes:
            console.print(f"  [{k.position}] {k.description[:70]}  {path(k.image)}  [dim]{k.id}[/dim]")
    if sp.run and sp.run.est_cost is not None and sp.review:
        console.print(f"\nEstimated cost of what is left: ${sp.run.est_cost:.2f}")
    if sp.media:
        console.print(f"\n[green]Final:[/green] {path(sp.media)}")


@app.command()
def runs(video_id: uuid.UUID) -> None:
    core = _core()
    table = Table("run", "status", "stage", "est. cost", "actual cost", "error")
    for r in core.service.list_runs(_actor(core), video_id):
        table.add_row(str(r.id), r.status, r.current_stage, f"{r.est_cost or 0:.2f}", f"{r.actual_cost:.4f}",
                      (r.error or "")[:60])
    console.print(table)


@app.command()
def report(run_id: uuid.UUID) -> None:
    """Agent calls and generations of a run, with tokens, latency and cost."""
    core = _core()
    try:
        rep = core.service.run_report(_actor(core), run_id)
    except CoreError as exc:
        _fail(exc)
    agents = Table("agent", "model", "prompt", "tokens in/out", "ms", "cost", "error")
    for a in rep.agent_runs:
        agents.add_row(a.agent, a.model, a.prompt_checksum[:8], f"{a.input_tokens}/{a.output_tokens}",
                       str(a.latency_ms), f"{a.cost:.4f}", (a.error or "")[:40])
    gens = Table("subject", "kind", "model", "status", "attempts", "ms", "cost")
    for g in rep.generations:
        gens.add_row(g.subject_type, g.kind, g.model_id, g.status, str(g.attempts), str(g.latency_ms),
                     f"{g.cost or 0:.3f}")
    console.print(agents, gens)
    console.print(f"LLM ${rep.llm_cost:.4f} + generation ${rep.generation_cost:.2f} = [bold]${rep.total_cost:.2f}[/bold]")


@app.command()
def retry(run_id: uuid.UUID) -> None:
    """Resume a failed run from the stage that failed."""
    core = _core()
    actor = _actor(core)
    _act(core, actor, lambda: core.service.retry_run(actor, run_id))


if __name__ == "__main__":  # pragma: no cover
    app()
