"""Shared pytest fixtures."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.agents.llm import DisabledNarrator
from app.core.config import Settings
from app.db.memory import InMemoryRepository
from app.main import create_app
from app.services.components import VisionComponents
from app.services.container import build_container
from tests.fakes import FakeCardDetector, FakeOcr, fake_toolkit, id_card_lines


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        database_backend="memory",
        storage_dir=tmp_path / "storage",
        models_dir=tmp_path / "models",
        rate_limit_per_minute=1000,
        api_keys="acme-bank:test-key-123",
        velocity_max_per_hour=50,
    )


@pytest.fixture
def ocr() -> FakeOcr:
    return FakeOcr(id_card_lines())


@pytest.fixture
def repository() -> InMemoryRepository:
    return InMemoryRepository()


@pytest.fixture
def container(settings, ocr, repository):
    components = VisionComponents(card_detector=FakeCardDetector(), ocr=ocr, faces=fake_toolkit())
    return build_container(settings, repository=repository, components=components, narrator=DisabledNarrator())


@pytest.fixture
def client(container):
    app = create_app(container=container)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def admin_headers(client) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}
