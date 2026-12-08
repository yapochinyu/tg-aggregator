"""MODULE_CONTRACT: processors/politics/graph.py
PURPOSE: LangGraph graph of the political analysis of a page (DESIGN §9.7). SKELETON: the graph
    structure is fixed, the nodes are NOT implemented; the content of the steps is still being worked out
    with the user (open question, DESIGN §14). Each node is an async function `state -> partial update`.
    Flow:
        extract_claims -> map_sources -> find_similar_cases -> check_framing
        -> compare_channels -> interpret -> assemble -(no citations)-> interpret
                                                    -(done)----------> END
    Rules for implementing the nodes:
    - model calls only through `deps.llm.structured(...)` with schemas from llm/schemas.py;
    - refer to posts by labels [P1], to cases by [K1]; the check is llm.citations;
    - the find_similar_cases step searches ONLY the media_cases registry (vec_cases), not the model's memory;
    - prompts are prompts/politics/<node>.md, with versions.
LINKS: DESIGN §9.7, DESIGN §14, ADR-0005, llm.client.LLMClient.structured, llm.citations, storage.db.Database
KEYWORDS: LangGraph, StateGraph, politics analysis, skeleton, nodes, citation retry, media_cases
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from newsagg.config import Settings
from newsagg.llm.client import LLMClient
from newsagg.storage.db import Database

MAX_ASSEMBLE_RETRIES = 2


class PoliticsState(TypedDict, total=False):
    """PURPOSE: state of the politics graph; each node returns only the keys it changes
    (total=False: keys may be
    missing).
    """

    page_id: int
    posts: list[dict[str, Any]]  # {label, channel, posted_at, text}
    related_pages: list[dict[str, Any]]  # related pages of past days
    claims: list[dict[str, Any]]  # who claims what, and whom they cite
    source_map: list[dict[str, Any]]  # original source, retelling chain, anonymous sources
    similar_cases: list[dict[str, Any]]  # from the cases registry
    framing_issues: list[dict[str, Any]]  # manipulation checklist
    discrepancies: list[dict[str, Any]]  # differences between channels, omissions
    interpretation: str  # within the instruction of the politics area (config/instructions/)
    analysis: str  # final text with citations
    missing_citations: int
    iterations: int


@dataclass
class PoliticsDeps:
    """PURPOSE: dependencies of the graph nodes: the model client, the database and the settings."""

    llm: LLMClient
    db: Database
    settings: Settings


class PoliticsNodes:
    """PURPOSE: the seven graph nodes. All of them are stubs: they change no state, except interpret
    (it counts
    iterations) and assemble (it sets missing_citations to 0).
    """

    def __init__(self, deps: PoliticsDeps) -> None:
        self.deps = deps

    async def extract_claims(self, state: PoliticsState) -> dict[str, Any]:
        """PURPOSE: step 1 - claims: who claims what and whom they cite. Stub, returns no changes.
        TODO (DESIGN §9.7): implement step 1.
        """
        return {}

    async def map_sources(self, state: PoliticsState) -> dict[str, Any]:
        """PURPOSE: step 2 - source map: original source, retellings, anonymous sources, position of Russia.
        Stub, returns no changes. TODO (DESIGN §9.7): implement step 2.
        """
        return {}

    async def find_similar_cases(self, state: PoliticsState) -> dict[str, Any]:
        """PURPOSE: step 3 - similar cases from the registry (vec_cases + FTS). Stub, returns no changes.
        TODO (DESIGN §9.7): implement step 3.
        """
        return {}

    async def check_framing(self, state: PoliticsState) -> dict[str, Any]:
        """PURPOSE: step 4 - review of the framing by the manipulation checklist (DESIGN §9.7). Stub,
        returns no changes.
        TODO (DESIGN §9.7): implement step 4.
        """
        return {}

    async def compare_channels(self, state: PoliticsState) -> dict[str, Any]:
        """PURPOSE: step 5 - differences between channels and omissions. Stub, returns no changes.
        TODO (DESIGN §9.7): implement step 5.
        """
        return {}

    async def interpret(self, state: PoliticsState) -> dict[str, Any]:
        """PURPOSE: step 6 - interpretation within the user's framing (the politics area instruction in
        config/instructions/<politics area file>). Stub: only increments iterations.
        TODO (DESIGN §9.7): implement step 6.
        """
        return {"iterations": state.get("iterations", 0) + 1}

    async def assemble(self, state: PoliticsState) -> dict[str, Any]:
        """PURPOSE: step 7 - final page analysis, plus a check that the claims have citations. Stub: sets
        missing_citations to 0.
        TODO (DESIGN §9.7): implement step 7.
        """
        return {"missing_citations": 0}

    def route_after_assemble(self, state: PoliticsState) -> str:
        """PURPOSE: 'retry' while citations are missing and iterations are below
        MAX_ASSEMBLE_RETRIES, else 'done'.
        INVARIANTS: with the stub assemble, missing_citations is always 0, so 'retry' is never chosen yet.
        """
        if state.get("missing_citations", 0) and state.get("iterations", 0) < MAX_ASSEMBLE_RETRIES:
            return "retry"
        return "done"


NODE_ORDER = [
    "extract_claims",
    "map_sources",
    "find_similar_cases",
    "check_framing",
    "compare_channels",
    "interpret",
    "assemble",
]


def build_politics_graph(deps: PoliticsDeps) -> Any:
    """PURPOSE: build and compile the graph: the seven nodes in NODE_ORDER, plus the assemble ->
    interpret retry edge.
    INVARIANTS: not used by PoliticsStage yet (GRAPH_READY is False in stage.py).
    """
    nodes = PoliticsNodes(deps)
    graph = StateGraph(PoliticsState)
    for name in NODE_ORDER:
        graph.add_node(name, getattr(nodes, name))
    graph.add_edge(START, NODE_ORDER[0])
    for current, following in pairwise(NODE_ORDER):
        graph.add_edge(current, following)
    graph.add_conditional_edges("assemble", nodes.route_after_assemble, {"retry": "interpret", "done": END})
    return graph.compile()
