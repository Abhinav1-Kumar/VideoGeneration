"""Changes to a finished video: a new screenplay version copied from the current one; the Screenplay Editor
decides what changes and only that is regenerated."""

from vidgen.app import dto

BRIEF = ("A lighthouse keeper finds a glowing bottle on the shore. She opens it and a tiny storm escapes. "
         "The storm grows over the sea. She calms it with a song and the night turns clear.")


async def _finished(core, user):
    project = core.service.create_project(user.id, "Shorts", auto_approve=True, render_settings=dto.RenderSettings(
        video_model="veo-3.1"))
    video = core.service.create_video(user.id, project.id, target_duration_s=24)
    run = core.service.submit_brief(user.id, video.id, BRIEF)
    await core.run_pending()
    return video, core.service.get_screenplay(user.id, core.service.get_run(user.id, run.id).screenplay_id)


async def _change(core, user, video, instruction):
    run = core.service.request_change(user.id, video.id, instruction)
    await core.run_pending()
    run = core.service.get_run(user.id, run.id)
    assert run.status == "succeeded", run.error
    return core.service.get_screenplay(user.id, run.screenplay_id)


def _ids(items, attr):
    return [getattr(getattr(i, attr), "id", None) for i in items]


async def test_shot_change_redoes_its_frames_and_the_clips_that_use_them(core, user):
    video, v1 = await _finished(core, user)
    v2 = await _change(core, user, video, "Shot 2 happens at night")

    assert v2.version == 2 and v2.parent_id == v1.id and v2.request == "Shot 2 happens at night"
    assert "night" in v2.shots[1].description and v2.change_plan["plan"]["shot_edits"][0]["shot_number"] == 2
    # shot 2 runs from frame 1 to frame 2: those frames are redrawn; shots 1-3 use them, shot 4 is reused
    frames1, frames2 = _ids(v1.keyframes, "image"), _ids(v2.keyframes, "image")
    assert [a == b for a, b in zip(frames1, frames2, strict=True)] == [True, False, False, True, True]
    clips1, clips2 = _ids(v1.shots, "clip"), _ids(v2.shots, "clip")
    assert [a == b for a, b in zip(clips1, clips2, strict=True)] == [False, False, False, True]
    assert _ids(v2.characters, "image") == _ids(v1.characters, "image")  # designs untouched

    assert core.service.get_video(user.id, video.id).current_screenplay_id == v2.id
    v1_again = core.service.get_screenplay(user.id, v1.id)  # the old version is kept as it was
    assert _ids(v1_again.shots, "clip") == clips1 and "night" not in v1_again.shots[1].description

    diff = core.service.diff_screenplays(user.id, v1.id, v2.id)
    assert [s.change for s in diff.shots] == ["changed", "changed", "changed", "unchanged"]
    assert "text" in diff.shots[1].changed and diff.reused_shots == 1


async def test_design_change_redraws_it_and_every_frame_showing_it(core, user):
    video, v1 = await _finished(core, user)
    v2 = await _change(core, user, video, "The key object should be made of glass")

    assert "glass" in v2.props[0].description
    assert v2.props[0].image.id != v1.props[0].image.id
    assert v2.characters[0].image.id == v1.characters[0].image.id
    in_shots = [s.position for s in v1.shots if "key_prop" in [p.key for p in s.props]]
    showing = {f for p in in_shots for f in (p, p + 1)}  # both frames of every shot it is in
    assert showing == {0, 1}  # the mock puts the prop in shot 1 only
    for a, b in zip(v1.keyframes, v2.keyframes, strict=True):
        assert (a.image.id != b.image.id) == (a.position in showing)
    assert [d.key for d in core.service.diff_screenplays(user.id, v1.id, v2.id).designs] == ["key_prop"]


async def test_motion_change_reanimates_one_clip_only(core, user):
    video, v1 = await _finished(core, user)
    v2 = await _change(core, user, video, "At 0:13 the camera should move slower")

    assert v2.change_plan["plan"]["clip_redos"][0]["shot_number"] == 3  # 0:13 falls in shot 3 (12-18s)
    assert _ids(v2.keyframes, "image") == _ids(v1.keyframes, "image")
    assert [a == b for a, b in zip(_ids(v1.shots, "clip"), _ids(v2.shots, "clip"), strict=True)] == \
        [True, True, False, True]
    report = core.service.run_report(user.id, v2.run.id)
    assert [g.subject_type for g in report.generations] == ["shot"]
    assert {a.agent for a in report.agent_runs} == {"screenplay_editor", "motion_director"}


async def test_change_reviews_skip_stages_with_nothing_new(core, user):
    video, v1 = await _finished(core, user)
    core.service.update_project(user.id, core.service.get_video(user.id, video.id).project_id, auto_approve=False)
    core.service.request_change(user.id, video.id, "At 0:13 the camera should move slower")
    await core.run_pending()
    seen = []
    while (sp := core.service.get_video(user.id, video.id).latest).review:
        seen.append(sp.review)
        if sp.review == "screenplay":
            assert sp.run.est_cost is not None and sp.run.est_cost > 0
        core.service.approve(user.id, sp.id)
        await core.run_pending()
    assert seen == ["screenplay", "final"]  # no new designs or frames: those reviews are skipped


async def test_cancelled_change_leaves_the_video_as_it_was(core, user):
    video, v1 = await _finished(core, user)
    core.service.update_project(user.id, core.service.get_video(user.id, video.id).project_id, auto_approve=False)
    run = core.service.request_change(user.id, video.id, "Shot 2 happens at night")
    await core.run_pending()
    core.service.cancel_run(user.id, run.id)

    video_now = core.service.get_video(user.id, video.id)
    assert video_now.current_screenplay_id == v1.id and video_now.latest.status == "cancelled"
    core.service.update_project(user.id, video_now.project_id, auto_approve=True)
    v3 = await _change(core, user, video, "Shot 4 happens at night")  # a new change starts from v1 again
    assert v3.parent_id == v1.id and v3.version == 3
