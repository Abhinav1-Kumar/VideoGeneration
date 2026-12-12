"""End-to-end pipeline tests on the mock LLM and mock providers: the first request and the four reviews."""

import json

import pytest

from vidgen.app import InvalidState, PermissionDenied, ValidationFailed, dto

BRIEF = ("A lighthouse keeper finds a glowing bottle on the shore. She opens it and a tiny storm escapes. "
         "The storm grows over the sea. She calms it with a song and the night turns clear.")


def _project(core, user, **kw):
    return core.service.create_project(user.id, "Shorts", render_settings=dto.RenderSettings(
        aspect_ratio="16:9", resolution="720p", video_model="veo-3.1"), **kw)


async def _start(core, user, project, duration=24.0):
    video = core.service.create_video(user.id, project.id, target_duration_s=duration)
    run = core.service.submit_brief(user.id, video.id, BRIEF, client_ref="msg-1")
    await core.run_pending()
    return video, run


def _latest(core, user, video):
    return core.service.get_video(user.id, video.id).latest


async def _approve_until(core, user, video, review):
    while (sp := _latest(core, user, video)).review != review:
        core.service.approve(user.id, sp.id)
        await core.run_pending()
    return core.service.get_screenplay(user.id, sp.id)


async def test_auto_approve_produces_a_finished_video(core, user):
    project = _project(core, user, auto_approve=True)
    video, run = await _start(core, user, project)

    run = core.service.get_run(user.id, run.id)
    assert run.status == "succeeded", run.error
    sp = core.service.get_screenplay(user.id, run.screenplay_id)
    assert sp.status == "ready" and sp.version == 1 and sp.parent_id is None and sp.request == BRIEF
    n = len(sp.shots)
    assert n == 4  # mock screenwriter: 24s target / 6s shots (Veo allows 4, 6, 8)
    assert all(s.duration_s in (4.0, 6.0, 8.0) for s in sp.shots)
    # the three design tables, each with its image
    assert [d.key for d in sp.characters] == ["hero"] and [d.key for d in sp.props] == ["key_prop"]
    assert [d.key for d in sp.locations] == ["main_location"]
    assert all(d.image for d in (*sp.characters, *sp.props, *sp.locations))
    # every shot has its sections: location, characters (with notes), props, camera, lighting
    first = sp.shots[0]
    assert first.location.key == "main_location" and first.characters[0].note and first.props[0].key == "key_prop"
    assert first.camera and first.lighting
    # N shots -> N+1 keyframes; shot i runs from frame i to frame i+1; each shot becomes a clip
    assert [k.position for k in sp.keyframes] == list(range(n + 1))
    assert all(k.image and k.element_keys for k in sp.keyframes)
    assert all(s.clip and s.motion_prompt for s in sp.shots)

    # final media is the offline manifest (no ffmpeg in tests) with a timeline that maps time -> shot
    _, path = core.service.media_file(user.id, sp.media.id)
    assert json.loads(path.read_text())["mock"] and len(sp.timeline) == n
    assert sp.timeline[1]["start_s_in_video"] == sp.shots[0].duration_s

    assert core.service.get_video(user.id, video.id).current_screenplay_id == sp.id
    report = core.service.run_report(user.id, run.id)
    assert {a.agent for a in report.agent_runs} == {"screenwriter", "keyframe_director", "motion_director"}
    assert all(len(a.prompt_checksum) == 64 for a in report.agent_runs)
    gens = report.generations
    assert sorted({g.subject_type for g in gens}) == ["character", "keyframe", "location", "prop", "shot"]
    assert len(gens) == 3 + (n + 1) + n  # one generation per item: designs, frames, clips
    assert report.generation_cost > 0  # mock reports catalog prices

    events = core.service.events_since(user.id, 0)
    assert events[0].type == "run.started" and events[-1].type == "run.succeeded"
    assert all(e.client_ref == "msg-1" for e in events if e.pipeline_run_id)


async def test_the_four_reviews_wait_for_a_human(core, user):
    project = _project(core, user)
    video, run = await _start(core, user, project)

    for review in ["screenplay", "designs", "keyframes", "final"]:
        sp = _latest(core, user, video)
        assert sp.review == review and sp.status.endswith("review")
        assert core.service.get_run(user.id, run.id).status == "waiting_for_human"
        if review == "keyframes":
            assert sp.run.est_cost and sp.run.est_cost > 0
        core.service.approve(user.id, sp.id)
        await core.run_pending()

    assert core.service.get_run(user.id, run.id).status == "succeeded"
    with pytest.raises(InvalidState):
        core.service.approve(user.id, sp.id)


async def test_request_changes_reruns_the_stage_with_feedback(core, user):
    project = _project(core, user)
    video, _ = await _start(core, user, project)
    sp = _latest(core, user, video)

    core.service.request_changes(user.id, sp.id, "make it set at dawn")
    await core.run_pending()

    after = core.service.get_screenplay(user.id, sp.id)
    assert after.review == "screenplay"
    assert all("dawn" in s.description for s in after.shots)


async def test_final_review_changes_reanimate_the_clips(core, user):
    project = _project(core, user)
    video, _ = await _start(core, user, project)
    before = await _approve_until(core, user, video, "final")

    core.service.request_changes(user.id, before.id, "slower camera moves")
    await core.run_pending()
    after = core.service.get_screenplay(user.id, before.id)
    assert after.review == "final"
    assert all(a.clip.id != b.clip.id for a, b in zip(after.shots, before.shots, strict=True))
    assert [k.image.id for k in after.keyframes] == [k.image.id for k in before.keyframes]


async def test_edit_shot_at_the_screenplay_review(core, user):
    project = _project(core, user)
    video, _ = await _start(core, user, project)
    sp = core.service.get_screenplay(user.id, _latest(core, user, video).id)
    shot = sp.shots[1]

    edited = core.service.edit_shot(user.id, shot.id, description="A wide shot of the stormy sea.", duration_s=4)
    assert edited.duration_s == 4.0 and edited.description == "A wide shot of the stormy sea."
    with pytest.raises(ValidationFailed):
        core.service.edit_shot(user.id, shot.id, duration_s=5)
    hero = sp.characters[0]
    assert core.service.edit_character(user.id, hero.id, description="An old keeper in a yellow coat.").description \
        == "An old keeper in a yellow coat."

    core.service.approve(user.id, sp.id)
    await core.run_pending()
    with pytest.raises(InvalidState):  # the screenplay review is closed now
        core.service.edit_shot(user.id, shot.id, description="too late")


async def test_regenerate_design_redraws_only_that_image(core, user):
    project = _project(core, user)
    video, _ = await _start(core, user, project)
    sp = await _approve_until(core, user, video, "designs")
    prop = sp.props[0]

    core.service.regenerate_design(user.id, "prop", prop.id, note="Make it silver.")
    await core.run_pending()
    after = core.service.get_screenplay(user.id, sp.id)
    assert after.review == "designs"
    assert after.props[0].image.id != prop.image.id and "silver" in after.props[0].image_prompt
    assert after.characters[0].image.id == sp.characters[0].image.id


async def test_regenerate_shared_keyframe(core, user):
    project = _project(core, user)
    video, _ = await _start(core, user, project)
    sp = await _approve_until(core, user, video, "keyframes")
    shared = sp.keyframes[1]  # ends shot 1, starts shot 2

    core.service.regenerate_keyframe(user.id, shared.id, note="Moonlight instead of lamplight.")
    await core.run_pending()

    after = core.service.get_screenplay(user.id, sp.id)
    assert after.review == "keyframes"
    assert after.keyframes[1].image.id != shared.image.id and "Moonlight" in after.keyframes[1].prompt
    assert after.keyframes[0].image.id == sp.keyframes[0].image.id


async def test_regenerate_clip_at_the_final_review(core, user):
    project = _project(core, user)
    video, _ = await _start(core, user, project)
    sp = await _approve_until(core, user, video, "final")
    shot = sp.shots[2]

    core.service.regenerate_clip(user.id, shot.id, note="slower")
    await core.run_pending()
    after = core.service.get_screenplay(user.id, sp.id)
    assert after.review == "final"
    assert after.shots[2].clip.id != shot.clip.id and after.shots[2].motion_prompt.endswith("slower")
    assert after.shots[1].clip.id == sp.shots[1].clip.id
    assert after.media.id != sp.media.id  # re-assembled


async def test_failed_generation_fails_the_run_and_retry_resumes(core, user, settings):
    from vidgen.app import CoreOverrides, build_core
    from vidgen.providers import MockProvider

    flaky = MockProvider(settings.media_root / "_flaky", failure_rate=1.0)
    broken = build_core(settings, CoreOverrides(providers=[flaky]))
    try:
        project = _project(broken, user, auto_approve=True)
        _, run = await _start(broken, user, project)
        failed = broken.service.get_run(user.id, run.id)
        assert failed.status == "failed" and failed.current_stage == "designs"
        assert "simulated provider failure" in failed.error

        flaky.failure_rate = 0.0
        broken.service.retry_run(user.id, run.id)
        await broken.run_pending()
        assert broken.service.get_run(user.id, run.id).status == "succeeded"
    finally:
        broken.close()


async def test_ownership_and_validation(core, user):
    other = core.service.login("test", "user-2", "sam@example.com")
    project = _project(core, user)
    with pytest.raises(PermissionDenied):
        core.service.get_project(other.id, project.id)
    with pytest.raises(ValidationFailed):  # Veo has no 4:3
        core.service.create_project(user.id, "x", render_settings=dto.RenderSettings(aspect_ratio="4:3",
                                                                                     video_model="veo-3.1"))
    with pytest.raises(ValidationFailed):  # Kling 2.6 can't do audio with an end frame
        core.service.create_project(user.id, "x", render_settings=dto.RenderSettings(
            resolution="1080p", video_model="kling-2.6-pro", generate_audio=True))
    video = core.service.create_video(user.id, project.id, target_duration_s=10)
    core.service.submit_brief(user.id, video.id, "A cat naps.")
    with pytest.raises(InvalidState):
        core.service.submit_brief(user.id, video.id, "again")
    with pytest.raises(InvalidState):  # not finished yet
        core.service.request_change(user.id, video.id, "make it night")
