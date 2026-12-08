"""MODULE_CONTRACT: pipeline/registry.py
PURPOSE: order of the day stages (DESIGN §7); a new stage is added to build_day_stages
LINKS: DESIGN §7, pipeline.stages.Stage, pipeline.runner.PipelineRunner
KEYWORDS: stage order, registry, build_day_stages, day pipeline
"""

from __future__ import annotations

from newsagg.pipeline.stages import Stage
from newsagg.processors.close_day import CloseDayStage
from newsagg.processors.embeddings import EmbedPostsStage
from newsagg.processors.events import EventsStage
from newsagg.processors.labeling import LabelPostsStage
from newsagg.processors.matching import MatchPostsStage
from newsagg.processors.pages import GeneratePagesStage
from newsagg.processors.politics.stage import PoliticsStage
from newsagg.processors.tags import NormalizeTagsStage
from newsagg.processors.vacancies import VacanciesStage


def build_day_stages() -> list[Stage]:
    """PURPOSE: run extraction stages before story matching and day closure."""
    return [
        EmbedPostsStage(),
        LabelPostsStage(),
        NormalizeTagsStage(),
        VacanciesStage(),
        EventsStage(),
        MatchPostsStage(),
        GeneratePagesStage(),
        PoliticsStage(),
        CloseDayStage(),
    ]
