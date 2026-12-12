import re

import pytest
from typer.testing import CliRunner

from vidgen_cli.main import app

UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv("VIDGEN_DATABASE_URL", f"sqlite:///{tmp_path / 'cli.db'}")
    monkeypatch.setenv("VIDGEN_MEDIA_ROOT", str(tmp_path / "media"))
    monkeypatch.setenv("VIDGEN_CLI_SESSION", str(tmp_path / "session.json"))
    monkeypatch.setenv("VIDGEN_LLM_BACKEND", "mock")
    monkeypatch.setenv("VIDGEN_PROVIDER_BACKEND", "mock")
    monkeypatch.setenv("VIDGEN_LOG_FILE", str(tmp_path / "vidgen.log"))
    monkeypatch.setenv("COLUMNS", "200")  # rich tables must not wrap the text the tests look for
    runner = CliRunner()

    def invoke(*args):
        result = runner.invoke(app, list(args), catch_exceptions=False)
        assert result.exit_code == 0, result.output
        return result.output

    return invoke


def test_auto_approved_video_end_to_end(cli):
    cli("login", "maya@example.com")
    out = cli("new", "A paper boat sails down a rainy street.", "--duration", "12", "--auto-approve")
    assert "video ready" in out
    video_id = re.search(rf"Video ({UUID})", out).group(1)
    shown = cli("show", video_id)
    assert "ready" in shown and "Final:" in shown and "Storyboard" in shown


def test_reviewed_flow(cli):
    cli("login", "maya@example.com")
    project_id = re.search(UUID, cli("project", "create", "Ads", "--aspect", "9:16")).group(0)
    video_id = re.search(UUID, cli("video", "create", project_id, "--duration", "12")).group(0)
    out = cli("brief", video_id, "A barista draws a fox in latte foam.")
    assert "waiting for your screenplay review" in out
    out = cli("changes", video_id, "make the fox a cat")
    assert "waiting for your screenplay review" in out
    shown = cli("show", video_id)
    assert "cat" in shown and "Characters" in shown and "in shot:" in shown
    for review in ("designs", "keyframes", "final"):
        out = cli("approve", video_id)
        assert f"waiting for your {review} review" in out
    assert "video ready" in cli("approve", video_id)


def test_change_a_finished_video(cli):
    cli("login", "maya@example.com")
    out = cli("new", "A barista pours milk. A fox appears in the foam.", "--duration", "12", "--auto-approve")
    assert "video ready" in out
    video_id = re.search(rf"Video ({UUID})", out).group(1)

    out = cli("change", video_id, "shot 2: the fox winks")
    assert "plan: Rewrite shot 2" in out and "video ready" in out  # the project auto-approves
    versions = cli("versions", video_id)
    assert "v2 (current)" in versions and "the fox winks" in versions
    diff = cli("diff", video_id)
    assert "v1 → v2: 2 shot(s) changed, 0 reused" in diff and "(text, clip)" in diff
    shown = cli("show", video_id)
    assert "Change Rewrite shot 2" in shown and "request: shot 2: the fox winks" in shown
