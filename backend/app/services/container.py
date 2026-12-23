"""Composition root - wires settings, infrastructure, agents and services.

Tests build a container with fakes (in-memory repository, stub vision
components) and pass it to :func:`app.main.create_app`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from app.agents.decision_agent import DecisionAgent
from app.agents.decision_policy import DecisionPolicy
from app.agents.document_agent import DocumentAgent
from app.agents.face_match_agent import FaceMatchAgent
from app.agents.fraud_agent import FraudAgent
from app.agents.graph import AgentSet, build_check_graph, build_verification_graph
from app.agents.liveness_agent import LivenessAgent
from app.agents.screening_agent import ScreeningAgent
from app.core.config import Settings
from app.core.rate_limit import SlidingWindowRateLimiter
from app.db.memory import InMemoryRepository
from app.db.repository import VerificationRepository
from app.screening import ScreeningProvider, build_screening_provider
from app.services.components import VisionComponents, build_components
from app.services.verification_service import OptionalCheck, VerificationService
from app.storage.files import LocalFileStorage

logger = logging.getLogger(__name__)


@dataclass
class Container:
    settings: Settings
    repository: VerificationRepository
    storage: LocalFileStorage
    components: VisionComponents
    screening: ScreeningProvider | None
    graph: Any
    verifications: VerificationService
    rate_limiter: SlidingWindowRateLimiter


def build_repository(settings: Settings) -> VerificationRepository:
    if settings.database_backend == "mongo":
        from app.db.mongo import MongoRepository

        return MongoRepository(settings.mongo_uri, settings.mongo_db)
    logger.warning("Using the in-memory repository - data is lost on restart")
    return InMemoryRepository()


def build_container(
    settings: Settings,
    *,
    repository: VerificationRepository | None = None,
    components: VisionComponents | None = None,
    screening: ScreeningProvider | None = None,
) -> Container:
    repository = repository or build_repository(settings)
    components = components or build_components(settings)
    screening = screening or build_screening_provider(settings)
    storage = LocalFileStorage(settings.storage_dir)
    policy = DecisionPolicy(verify_threshold=settings.verify_threshold, reject_threshold=settings.reject_threshold)

    agents = AgentSet(
        document=DocumentAgent(components.card_detector, components.ocr, components.faces.detector, settings),
        face_match=FaceMatchAgent(components.faces),
        liveness=LivenessAgent(components.liveness, components.faces, settings.liveness_threshold),
        screening=ScreeningAgent(screening),
        fraud=FraudAgent(repository, components.faces, settings),
        decision=DecisionAgent(policy),
    )
    graph = build_verification_graph(agents)
    checks = {
        "face_match": OptionalCheck(
            graph=build_check_graph("face_match_agent", agents.face_match, agents),
            available=lambda: bool(
                components.faces and components.faces.embedder and components.faces.detector.available
            ),
            unavailable_reason="No face recognition model is installed (run scripts/download_models.py)",
        ),
        "liveness": OptionalCheck(
            graph=build_check_graph("liveness_agent", agents.liveness, agents),
            available=lambda: bool(components.liveness and components.liveness.available),
            unavailable_reason="No liveness model is installed (run scripts/download_models.py)",
        ),
        "screening": OptionalCheck(
            graph=build_check_graph("screening_agent", agents.screening, agents),
            available=lambda: bool(screening and screening.available),
            unavailable_reason="Sanctions screening is not configured (run scripts/download_watchlists.py)",
        ),
    }
    verifications = VerificationService(repository, storage, graph, settings, checks)
    return Container(
        settings=settings,
        repository=repository,
        storage=storage,
        components=components,
        screening=screening,
        graph=graph,
        verifications=verifications,
        rate_limiter=SlidingWindowRateLimiter(settings.rate_limit_per_minute),
    )
