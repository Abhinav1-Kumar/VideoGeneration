import pytest

from vidgen.app import build_core
from vidgen.config import Settings


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        media_root=tmp_path / "media",
        llm_backend="mock",
        provider_backend="mock",
        session_secret="test-secret",
        web_plugins=["vidgen_chat.web:plugin"],
        _env_file=None,
    )


@pytest.fixture
def core(settings):
    c = build_core(settings)
    yield c
    c.close()


@pytest.fixture
def user(core):
    return core.service.login("test", "user-1", "maya@example.com", "Maya")
