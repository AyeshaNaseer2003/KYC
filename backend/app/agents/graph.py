"""LangGraph multi-agent workflows.

The verification graph runs on every submission::

        START
          |
    document_agent        OCR, field extraction, document validation, ID portrait
          |
    face_match_agent      ID portrait vs selfie (1:1 face verification)
          |
      fraud_agent         cross-submission checks, risk score
          |
    decision_agent        verified / rejected / manual_review
          |
         END

Two optional checks run later, on request, each as its own small graph that
re-evaluates the case with the new evidence::

    START -> liveness_agent  -> fraud_agent -> decision_agent -> END
    START -> screening_agent -> fraud_agent -> decision_agent -> END

They never re-run OCR or the face match: those results are read from the
stored record, so an optional check cannot change them.
"""

from __future__ import annotations

from dataclasses import dataclass

from langgraph.graph import END, START, StateGraph

from app.agents.decision_agent import DecisionAgent
from app.agents.document_agent import DocumentAgent
from app.agents.face_match_agent import FaceMatchAgent
from app.agents.fraud_agent import FraudAgent
from app.agents.liveness_agent import LivenessAgent
from app.agents.screening_agent import ScreeningAgent
from app.agents.state import VerificationState


@dataclass
class AgentSet:
    document: DocumentAgent
    face_match: FaceMatchAgent
    liveness: LivenessAgent
    screening: ScreeningAgent
    fraud: FraudAgent
    decision: DecisionAgent


def build_verification_graph(agents: AgentSet):
    graph = StateGraph(VerificationState)
    graph.add_node("document_agent", agents.document)
    graph.add_node("face_match_agent", agents.face_match)
    graph.add_node("fraud_agent", agents.fraud)
    graph.add_node("decision_agent", agents.decision)

    graph.add_edge(START, "document_agent")
    graph.add_edge("document_agent", "face_match_agent")
    graph.add_edge("face_match_agent", "fraud_agent")
    graph.add_edge("fraud_agent", "decision_agent")
    graph.add_edge("decision_agent", END)
    return graph.compile()


def build_check_graph(check_name: str, check_agent, agents: AgentSet):
    """An optional check followed by a re-evaluation of the risk and the decision."""
    graph = StateGraph(VerificationState)
    graph.add_node(check_name, check_agent)
    graph.add_node("fraud_agent", agents.fraud)
    graph.add_node("decision_agent", agents.decision)

    graph.add_edge(START, check_name)
    graph.add_edge(check_name, "fraud_agent")
    graph.add_edge("fraud_agent", "decision_agent")
    graph.add_edge("decision_agent", END)
    return graph.compile()
