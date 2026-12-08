"""MODULE_CONTRACT: processors/politics/analysis.py
PURPOSE: analysis of how one political post is framed (DESIGN §9.7).
    The model gives no verdict "true/false": it describes what is claimed, what it rests on, which
    techniques shape the impression, and what is missing. One standard for all sources: the channel's
    reputation is not sent to the model, only the text.
    Status: ready as a function (analyze_post); NOT connected to the politics stage, and the result is
    NOT saved to the database yet.
    The model's answer is checked by code (clean_techniques), because on live data the model got 9% of
    quotes wrong and repeated a technique for every number:
    1. a technique whose quote is not found in the post is dropped (see quote_in_text: case, the Cyrillic
       yo, quote marks and spacing are ignored, and ellipses inside a quote are allowed - it is not an
       exact match);
    2. a technique whose opinion or forecast is marked as such by the author (is_hedged: only for
       opinion_as_fact, forecast_as_fact and motive_attribution, by a regex over the quote) is dropped and
       is not counted in dropped_duplicates; it is counted in dropped_quotes only if its quote
       is also missing;
    3. one technique (id) occurs once - the longest quote stays;
    4. style techniques (config/politics.yaml) go into a separate list;
    5. at most max_techniques techniques are kept in each list, the first ones in the model's order
       (no ranking by significance).
    Interpreting the post "within the user's framing" (DESIGN §9.7, step 6) is a separate future task.
LINKS: DESIGN §9.7, config.PoliticsConfig, llm.client.LLMClient.structured, processors.politics.techniques
KEYWORDS: politics, framing, techniques, quote check, hedged opinion, style vs substantive, PostAnalysis
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from newsagg.config import PoliticsConfig, Settings
from newsagg.llm.client import LLMClient
from newsagg.llm.prompts import load_prompt
from newsagg.llm.schemas import (
    PoliticsAnalysisOut,
    PoliticsClaimOut,
    PoliticsSourcesOut,
    PoliticsTechniqueOut,
    politics_analysis_schema,
)
from newsagg.processors.politics.techniques import enabled_specs, is_style, render_catalog

STAGE = "politics"
PROMPT = "politics_analysis"
MIN_QUOTE_CHARS = 6  # shorter pieces do not count as a quote

# CALIBRATION RULE from the user's draft: "an opinion explicitly marked as an opinion is not passed off as a
# fact". In measurements the model broke it ("I think most European countries will show the same picture"
# was marked as a forecast without hedging), so code enforces it for all sources alike.
_HEDGE_RE = re.compile(
    r"\b(думаю|кажется|казалось бы|на мой взгляд|по-моему|по моему мнению|полагаю|предполагаю|"
    r"считаю|верю|подозреваю|скорее всего|вероятно|наверное|возможно)\b",
    re.IGNORECASE,
)
_HEDGE_SENSITIVE = frozenset({"opinion_as_fact", "forecast_as_fact", "motive_attribution"})
_ELLIPSIS_RE = re.compile(r"\.{2,}|…")
_QUOTES_RE = re.compile(r"[«»\"'“”„]")
_SPACES_RE = re.compile(r"\s+")


@dataclass
class PostAnalysis:
    """PURPOSE: result of analyze_post - claims, sources, substantive techniques, style techniques,
    missing facts,
    summary, and counters of what the code dropped.
    INVARIANTS: raw_technique_count is the number of techniques in the model answer before the checks.
    """

    claims: list[PoliticsClaimOut]
    sources: PoliticsSourcesOut
    techniques: list[PoliticsTechniqueOut]  # substantive, checked against the text
    style: list[PoliticsTechniqueOut]  # style, shown separately
    missing: list[str]
    summary: str
    dropped_quotes: int = 0  # how many techniques were dropped because their quote is not in the text
    dropped_duplicates: int = 0
    raw_technique_count: int = field(default=0)


def normalize_text(text: str) -> str:
    """PURPOSE: normalize text for comparing a quote with the post: case folded, the Cyrillic yo
    replaced by e,
    quote marks removed, spaces collapsed.
    """
    text = _QUOTES_RE.sub("", text.lower().replace("ё", "е"))
    return _SPACES_RE.sub(" ", text).strip()


def quote_in_text(quote: str, text: str) -> bool:
    """PURPOSE: the quote is found in the text (ellipses inside the quote are tolerated).
    INVARIANTS: the quote is split at ellipses; every piece of at least MIN_QUOTE_CHARS characters
        must occur in the normalized text (see normalize_text), and at least one such piece must exist;
        otherwise the result is False.
    """
    haystack = normalize_text(text)
    pieces = [normalize_text(p) for p in _ELLIPSIS_RE.split(quote)]
    pieces = [p for p in pieces if len(p) >= MIN_QUOTE_CHARS]
    return bool(pieces) and all(p in haystack for p in pieces)


def is_hedged(technique: PoliticsTechniqueOut) -> bool:
    """PURPOSE: the author marked the phrase itself as an opinion or a guess, so the "fact instead of opinion"
    technique does not apply.
    INVARIANTS: only for the ids opinion_as_fact, forecast_as_fact and motive_attribution; the check
        is a regex
        over the quote alone.
    """
    return technique.id in _HEDGE_SENSITIVE and bool(_HEDGE_RE.search(technique.quote))


def clean_techniques(
    raw: list[PoliticsTechniqueOut], text: str, cfg: PoliticsConfig
) -> tuple[list[PoliticsTechniqueOut], list[PoliticsTechniqueOut], int, int]:
    """PURPOSE: check the model's techniques - keep those whose quote is found in the text and that
    are not hedged,
    one per id (the longest quote wins; on a tie the first one stays), split into substantive and style,
    each list cut to max_techniques.
    Returns:
        (substantive techniques, style techniques, dropped for a quote missing from the text,
        dropped duplicates).
        Techniques removed as hedged (is_hedged) are not counted anywhere - they are simply not in the result.
    """
    verified = [t for t in raw if quote_in_text(t.quote, text) and not is_hedged(t)]
    dropped_quotes = len([t for t in raw if not quote_in_text(t.quote, text)])

    best: dict[str, PoliticsTechniqueOut] = {}
    for technique in verified:
        current = best.get(technique.id)
        if current is None or len(technique.quote) > len(current.quote):
            best[technique.id] = technique
    dropped_duplicates = len(verified) - len(best)
    unique = list(best.values())
    style = [t for t in unique if is_style(t.id, cfg)]
    substantive = [t for t in unique if not is_style(t.id, cfg)]
    return substantive[: cfg.max_techniques], style[: cfg.max_techniques], dropped_quotes, dropped_duplicates


async def analyze_post(llm: LLMClient, settings: Settings, text: str) -> PostAnalysis:
    """PURPOSE: analyse how one post is framed - one LLM call, then the code check of the answer
    (clean_techniques).
    INVARIANTS: only the first max_post_chars characters are sent and used for the quote check;
        the model gets the
        post text only; nothing is saved to the database. Not called from any stage; used by
        scripts/eval_politics_symmetry.py.
    Args:
        llm: model client.
        settings: settings (politics section: settings.politics).
        text: post text; only its start, up to max_post_chars, is analysed.
    Returns:
        PostAnalysis.
    Raises:
        LLMError: if the model did not return a valid answer.
    """
    cfg = settings.politics
    specs = enabled_specs(cfg)
    prompt = load_prompt(settings.prompts_dir, PROMPT)
    body = text[: cfg.max_post_chars]
    out: PoliticsAnalysisOut = await llm.structured(
        STAGE,
        system=prompt.render(catalog=render_catalog(specs), max_techniques=str(cfg.max_techniques)),
        user=f"Пост:\n\n{body}",
        schema=PoliticsAnalysisOut,
        prompt_version=prompt.version,
        json_schema=politics_analysis_schema([t.id for t in specs]),
    )
    techniques, style, dropped_quotes, dropped_duplicates = clean_techniques(out.techniques, body, cfg)
    return PostAnalysis(
        claims=out.claims,
        sources=out.sources,
        techniques=techniques,
        style=style,
        missing=out.missing,
        summary=out.summary,
        dropped_quotes=dropped_quotes,
        dropped_duplicates=dropped_duplicates,
        raw_technique_count=len(out.techniques),
    )
