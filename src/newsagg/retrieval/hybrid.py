"""MODULE_CONTRACT: retrieval/hybrid.py
PURPOSE: find candidate pages for matching and links - vectors, full-text search, RRF fusion and a
    recency bonus (DESIGN §9.4).
LINKS: DESIGN §9.4, DESIGN §9.10, storage.vectors.knn, storage.repositories.pages.PageRepository.search_ids,
    processors.matching, services.feed (build_fts_query)
INVARIANTS: read-only; a page dated after the given day is never returned; full-text query terms are
    prefixes, because FTS5 has no Russian stemmer.
ALGORITHM of `PageRetriever.candidates`:
1. KNN over `vec_pages` by cosine similarity - catches semantic closeness;
2. FTS5 over `fts_pages` - catches names, titles and numbers (for example "20-th batch", "Jina v5");
3. Reciprocal Rank Fusion of both rankings;
4. filters: page not later than the day; `lookback_days` window (None - whole history); similarity not
   below `link_min_similarity`, except the top full-text hits;
5. recency bonus: score *= 1 + RECENCY_BONUS * recency_weight(age, recency_half_life_days).
KEYWORDS: hybrid search, RRF, reciprocal rank fusion, knn, cosine, FTS5, prefix query, recency, lookback,
    link_min_similarity
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from newsagg.config import PagesConfig
from newsagg.logging_setup import log_event
from newsagg.storage.models import Page
from newsagg.storage.repositories.pages import PageRepository
from newsagg.storage.vectors import knn

RRF_K = 60
RECENCY_BONUS = 0.5
FTS_KEEP_TOP = 3  # this many top full-text hits pass without the similarity threshold
FTS_MAX_TERMS = 12

_TOKEN_RE = re.compile(r"[\w-]+", re.UNICODE)
_STOPWORDS = frozenset(
    [
        "это", "этот", "эта", "эти", "того", "тому", "также", "такой", "такие",
        "который", "которая", "которые", "когда", "если", "чтобы", "после", "перед",
        "между", "более", "менее", "очень", "может", "могут", "будет", "было", "были",
        "есть", "нет", "только", "уже", "ещё", "еще", "свой", "своя", "свои",
        "всех", "всего", "весь", "вся", "пост", "канал", "сегодня", "вчера",
    ]
)  # fmt: skip


@dataclass(frozen=True)
class PageCandidate:
    """PURPOSE: one candidate page with its scores.
    INVARIANTS: `similarity` is the cosine similarity, 0.0 if the page was found only by full text;
        `via_fts` is True only for the top FTS_KEEP_TOP full-text hits, not for every full-text hit;
        `score` is the RRF score times the recency multiplier.
    """

    page: Page
    similarity: float  # cosine similarity; 0.0 if found only by full text
    score: float
    via_fts: bool


def reciprocal_rank_fusion(rankings: Sequence[Sequence[int]], k: int = RRF_K) -> dict[int, float]:
    """PURPOSE: Reciprocal Rank Fusion of several rankings of ids.
    INVARIANTS: each ranking adds 1 / (k + rank) for an id, rank counted from 1; an id absent from a
        ranking gets nothing from it; returns a dict id -> fused score in insertion order (not sorted).
    """
    scores: dict[int, float] = defaultdict(float)
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] += 1.0 / (k + rank)
    return dict(scores)


def recency_weight(age_days: int, half_life_days: float) -> float:
    """PURPOSE: freshness weight of a page - 1.0 for age 0, halved every `half_life_days` days.
    INVARIANTS: a negative age counts as 0; returns 0.0 when `half_life_days` is not positive, which turns
        the recency bonus off.
    """
    if half_life_days <= 0:
        return 0.0
    return float(0.5 ** (max(age_days, 0) / half_life_days))


def build_fts_query(text: str, *, max_terms: int = FTS_MAX_TERMS) -> str | None:
    """PURPOSE: build an FTS5 MATCH query from free text - significant words joined with OR.
    INVARIANTS: tokens are lowercased and stop words are dropped; a token containing a digit is an exact
        quoted term; a word of 4 or more letters becomes a prefix term (`"stem" *`), with 1 letter cut
        for 5-6 letters and 2 letters cut for 7 or more; shorter words are dropped; duplicates are
        dropped and at most `max_terms` terms are kept; returns None when no term remains.
    RATIONALE: FTS5 has no Russian stemmer, so long words are cut and matched as prefixes - different
        word forms of one stem then still match.

    Args:
        text: free text, for example a post.
        max_terms: upper limit of query terms.

    Returns:
        The query string, or None.
    """
    terms: list[str] = []
    for token in _TOKEN_RE.findall(text.lower()):
        token = token.strip("-_").replace('"', "")
        if not token or token in _STOPWORDS:
            continue
        if any(ch.isdigit() for ch in token):
            term = f'"{token}"'
        elif len(token) >= 4:
            if len(token) >= 7:
                token = token[:-2]
            elif len(token) >= 5:
                token = token[:-1]
            term = f'"{token}" *'
        else:
            continue
        if term not in terms:
            terms.append(term)
        if len(terms) >= max_terms:
            break
    return " OR ".join(terms) if terms else None


class PageRetriever:
    """PURPOSE: candidate-page search for one post, using the session it is given.
    INVARIANTS: read-only - it only queries and never writes.
    """

    def __init__(self, session: Session, cfg: PagesConfig) -> None:
        self.s = session
        self.cfg = cfg

    def candidates(
        self,
        *,
        vector: Sequence[float] | None,
        text: str,
        day: date,
        exclude_ids: Collection[int] = (),
    ) -> list[PageCandidate]:
        """PURPOSE: up to `top_k` candidate pages for a post, best first.
        INVARIANTS: KNN and full-text search each fetch `top_k * 4` hits; KNN is skipped when `vector` is None
            or empty; a page is dropped if it is in `exclude_ids`, its local_date is after `day`, it is older
            than `lookback_days` (when set), or its similarity is below `link_min_similarity` and it is not
            among the top FTS_KEEP_TOP full-text hits; pages missing from the DB are skipped; a full-text
            query error (OperationalError) is logged and gives no full-text hits, while KNN errors propagate.

        Args:
            vector: embedding of the post; None - full-text search only.
            text: post text for the full-text query.
            day: the day of the post; pages from later days are never returned.
            exclude_ids: page ids to skip.

        Returns:
            At most `top_k` PageCandidate objects, highest score first; empty if nothing matches.
        """
        # START_BLOCK: collect_hits
        pool = self.cfg.top_k * 4
        vec_hits = knn(self.s, "vec_pages", vector, pool) if vector else []
        fts_ids = self._fts(text, pool)

        similarities = dict(vec_hits)
        fused = reciprocal_rank_fusion([[pid for pid, _ in vec_hits], fts_ids])
        pages = PageRepository(self.s).by_ids(list(fused))
        fts_top = set(fts_ids[:FTS_KEEP_TOP])

        # END_BLOCK: collect_hits

        # START_BLOCK: filter_and_score
        result: list[PageCandidate] = []
        for page_id, rrf_score in fused.items():
            page = pages.get(page_id)
            if page is None or page_id in exclude_ids or page.local_date > day:
                continue
            age = (day - page.local_date).days
            if self.cfg.lookback_days is not None and age > self.cfg.lookback_days:
                continue
            similarity = similarities.get(page_id, 0.0)
            if similarity < self.cfg.link_min_similarity and page_id not in fts_top:
                continue
            score = rrf_score * (1 + RECENCY_BONUS * recency_weight(age, self.cfg.recency_half_life_days))
            result.append(PageCandidate(page, similarity, score, page_id in fts_top))

        # END_BLOCK: filter_and_score
        result.sort(key=lambda c: c.score, reverse=True)
        return result[: self.cfg.top_k]

    def _fts(self, text: str, limit: int) -> list[int]:
        query = build_fts_query(text)
        if query is None:
            return []
        # START_BLOCK: fts_search
        try:
            return PageRepository(self.s).search_ids(query, limit=limit)
        except OperationalError as exc:
            # RATIONALE: the query is built from post text and the SQL error text repeats it as a parameter,
            # so the event carries only the term count and the exception type
            log_event(
                "fts_query_invalid",
                fn="_fts",
                block="fts_search",
                level="WARNING",
                terms=query.count(" OR ") + 1,
                exc_type=type(exc).__name__,
            )
            return []
        # END_BLOCK: fts_search
