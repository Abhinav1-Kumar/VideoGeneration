"""Web host + chat plugin, driven through HTTP. Background loops are off; the test advances the worker and
the chat projector by hand so every step is deterministic."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from vidgen_web.host import create_app


@pytest.fixture
def web(settings, core):
    app = create_app(settings, core, run_background=False)
    with TestClient(app) as client:
        chat = app.state.host.plugins["chat"].chat

        def step():
            """Run the pipeline until it waits or finishes, then project the new events into chat."""
            asyncio.run(core.run_pending())
            chat.project_events()

        yield client, step


def login(client, email="maya@example.com"):
    r = client.post("/auth/login", json={"email": email, "display_name": "Maya"})
    assert r.status_code == 200, r.text
    return r.json()


def new_project(client, **kw):
    r = client.post("/api/projects", json={"name": "Shorts", **kw})
    assert r.status_code == 201, r.text
    return r.json()


def new_conversation(client, project_id):
    r = client.post("/chat/api/conversations", json={"project_id": project_id})
    assert r.status_code == 201, r.text
    return r.json()


def say(client, conv_id, text):
    r = client.post(f"/chat/api/conversations/{conv_id}/messages", json={"content": text})
    assert r.status_code == 200, r.text
    return r.json()


def messages(client, conv_id, after=0):
    return client.get(f"/chat/api/conversations/{conv_id}/messages", params={"after": after}).json()


def review_card(client, conv_id):
    """The newest review card in the conversation: (review, screenplay)."""
    cards = [m for m in messages(client, conv_id) if any(r["type"] == "review" for r in m["refs"])]
    assert cards, "no review card"
    refs = {r["type"]: r["id"] for r in cards[-1]["refs"]}
    return refs["review"], client.get(f"/api/screenplays/{refs['screenplay']}").json()


def test_requires_login(web):
    client, _ = web
    assert client.get("/api/projects").status_code == 401
    assert client.get("/chat/api/conversations", params={"project_id": "00000000-0000-0000-0000-000000000000"}) \
        .status_code == 401
    assert client.get("/").status_code == 200  # the UI shell itself is public


def test_chat_drives_a_video_through_every_review(web):
    client, step = web
    login(client)
    project = new_project(client, render_settings={"aspect_ratio": "9:16"})
    conv = new_conversation(client, project["id"])

    out = say(client, conv["id"], "A paper boat sails down a rainy street and into a storm drain, 12 seconds.")
    assert [m["role"] for m in out] == ["user", "assistant"]
    assert any(r["type"] == "pipeline_run" for r in out[-1]["refs"])
    conv = client.get(f"/chat/api/conversations/{conv['id']}").json()
    assert conv["video_id"] and "paper boat" in conv["title"]

    step()
    review, sp = review_card(client, conv["id"])
    assert review == "screenplay" and sp["review"] == "screenplay"
    assert len(sp["shots"]) == 2  # 12 s at ~6 s a shot
    assert sp["characters"] and sp["props"] and sp["locations"]

    # Edit a shot by chat ("shot 1: …"), a shot and a character by REST, then approve by chat.
    say(client, conv["id"], "shot 1: The paper boat bobs on a puddle under a flickering streetlight.")
    sp = client.get(f"/api/screenplays/{sp['id']}").json()
    assert sp["shots"][0]["description"].startswith("The paper boat bobs")
    r = client.patch(f"/api/shots/{sp['shots'][1]['id']}", json={"description": "It slips into the drain."})
    assert r.status_code == 200, r.text
    r = client.patch(f"/api/characters/{sp['characters'][0]['id']}", json={"description": "A girl in a red coat."})
    assert r.status_code == 200 and r.json()["description"] == "A girl in a red coat."
    say(client, conv["id"], "looks good")

    step()
    review, sp = review_card(client, conv["id"])
    assert review == "designs" and all(d["image"] for d in sp["characters"] + sp["props"] + sp["locations"])
    r = client.post(f"/api/props/{sp['props'][0]['id']}/regenerate", json={"note": "make it blue"})
    assert r.status_code == 200, r.text
    step()
    assert review_card(client, conv["id"])[0] == "designs"
    say(client, conv["id"], "approve")

    step()
    review, sp = review_card(client, conv["id"])
    assert review == "keyframes" and sp["run"]["est_cost"] > 0
    assert len(sp["keyframes"]) == 3
    media = client.get(f"/api/media/{sp['keyframes'][0]['image']['id']}")
    assert media.status_code == 200 and media.headers["content-type"] == "image/png"

    # Approve through REST this time (the button in the UI).
    assert client.post(f"/api/screenplays/{sp['id']}/approve").status_code == 200
    step()
    assert review_card(client, conv["id"])[0] == "final"
    say(client, conv["id"], "ship it")
    step()

    texts = [m["content"] for m in messages(client, conv["id"])]
    assert texts[-1] == "All done! Your video is ready."
    video = client.get(f"/api/videos/{conv['video_id']}").json()
    assert video["latest"]["status"] == "ready" and video["current_screenplay_id"] == sp["id"]
    status = say(client, conv["id"], "status?")[-1]["content"]
    assert "ready" in status


def test_request_changes_and_regenerate_keyframe_by_chat(web):
    client, step = web
    login(client)
    conv = new_conversation(client, new_project(client)["id"])
    say(client, conv["id"], "A cat watches snow fall, 12 seconds")
    step()
    say(client, conv["id"], "Make the cat orange and the snow heavier.")
    step()
    review, sp = review_card(client, conv["id"])
    assert review == "screenplay" and "orange" in sp["shots"][0]["description"]
    cards = [m for m in messages(client, conv["id"]) if any(r["type"] == "review" for r in m["refs"])]
    assert len(cards) == 2  # the revised screenplay got a new card

    say(client, conv["id"], "yes")
    step()
    say(client, conv["id"], "ok")
    step()
    review, before = review_card(client, conv["id"])
    assert review == "keyframes"
    out = say(client, conv["id"], "frame 1: make it night")
    assert out[-1]["content"].startswith("Redrawing frame 1")
    step()
    review, after = review_card(client, conv["id"])
    assert review == "keyframes" and "night" in after["keyframes"][1]["prompt"]
    assert after["keyframes"][1]["image"]["id"] != before["keyframes"][1]["image"]["id"]


def test_auto_approve_project_streams_progress(web):
    client, step = web
    login(client)
    conv = new_conversation(client, new_project(client, auto_approve=True)["id"])
    say(client, conv["id"], "Sunrise over a mountain lake, 8 seconds")
    step()
    events = [m["content"] for m in messages(client, conv["id"]) if m["role"] == "event"]
    assert events[0] == "Writing the screenplay: the shots, characters, props and locations…"
    assert "Animating the shots (this is the slow part)…" in events
    assert events[-1] == "All done! Your video is ready."
    assert not any("review" in e for e in events)


def test_users_cannot_see_each_others_data(web):
    client, step = web
    login(client, "a@example.com")
    project = new_project(client)
    conv = new_conversation(client, project["id"])
    login(client, "b@example.com")
    assert client.get(f"/api/projects/{project['id']}").status_code == 403
    assert client.get(f"/chat/api/conversations/{conv['id']}/messages").status_code == 404
    assert client.post("/chat/api/conversations", json={"project_id": project["id"]}).status_code == 403
    assert client.post(f"/chat/api/conversations/{conv['id']}/messages", json={"content": "hi"}).status_code == 404


def test_change_a_finished_video_by_chat(web):
    client, step = web
    login(client)
    project = new_project(client, auto_approve=True)
    conv = new_conversation(client, project["id"])
    say(client, conv["id"], "A robot waters a tiny garden on the moon, 24 seconds")
    step()
    assert messages(client, conv["id"])[-1]["content"] == "All done! Your video is ready."
    video_id = client.get(f"/chat/api/conversations/{conv['id']}").json()["video_id"]
    v1 = client.get(f"/api/videos/{video_id}").json()["current_screenplay_id"]
    client.patch(f"/api/projects/{project['id']}", json={"auto_approve": False})

    out = say(client, conv["id"], "at 0:13 the robot drops its watering can")
    assert "redo only those parts" in out[-1]["content"]
    step()
    assert any(m["content"].startswith("Plan: Rewrite shot 3") for m in messages(client, conv["id"]))  # 12-18 s
    review, sp = review_card(client, conv["id"])
    assert review == "screenplay" and sp["parent_id"] == v1 and sp["version"] == 2
    assert sp["change_plan"]["plan"]["shot_edits"][0]["shot_number"] == 3 and sp["run"]["est_cost"] > 0

    say(client, conv["id"], "yes")
    step()
    assert review_card(client, conv["id"])[0] == "keyframes"  # no new designs: that review is skipped
    say(client, conv["id"], "ok")
    step()
    say(client, conv["id"], "ship it")
    step()
    assert messages(client, conv["id"])[-1]["content"] == "All done! Your video is ready."
    diff = client.get(f"/api/screenplays/{sp['id']}/diff", params={"against": v1}).json()
    assert (diff["changed_shots"], diff["reused_shots"]) == (3, 1)

    # A second change, cancelled at its screenplay review.
    say(client, conv["id"], "shot 1: add fireflies")
    step()
    _, card = review_card(client, conv["id"])
    assert client.post(f"/api/runs/{card['run']['id']}/cancel").status_code == 200
    step()
    assert messages(client, conv["id"])[-1]["content"] == "Cancelled. The video stays as it was."
    assert client.get(f"/api/videos/{video_id}").json()["current_screenplay_id"] == sp["id"]
    assert say(client, conv["id"], "status")[-1]["role"] == "assistant"
