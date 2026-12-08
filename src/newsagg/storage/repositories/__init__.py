"""MODULE_CONTRACT: storage/repositories/__init__.py
PURPOSE: repositories - explicit DB queries for pipeline stages and services; re-exports all of them
INVARIANTS: each repository takes an open Session and never commits; the caller owns the transaction
    (`with db.session() as s:`), and no session is held across an `await`. Exception: DbCallLogger
    (llm_calls.py) takes a Database and opens its own session per call, so it commits itself.
"""

from newsagg.storage.repositories.channels import ChannelRepository
from newsagg.storage.repositories.marks import MarkRepository
from newsagg.storage.repositories.pages import PageRepository
from newsagg.storage.repositories.posts import PostRepository
from newsagg.storage.repositories.runs import DayStageRepository, RunRepository
from newsagg.storage.repositories.taxonomy import TaxonomyRepository
from newsagg.storage.repositories.vacancies import VacancyRepository

__all__ = [
    "ChannelRepository",
    "DayStageRepository",
    "MarkRepository",
    "PageRepository",
    "PostRepository",
    "RunRepository",
    "TaxonomyRepository",
    "VacancyRepository",
]
