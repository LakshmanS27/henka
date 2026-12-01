"""Public deterministic analysis API. This package never imports an AI framework."""

from henka_analysis.engine import analyze
from henka_analysis.evidence.verification import verify_report
from henka_analysis.parsing.cache import ParseCache
from henka_analysis.reports.markdown import render_markdown
from henka_analysis.retrieval.tools import RepositoryTools
from henka_analysis.snapshots.git import AnalysisError
from henka_analysis.snapshots.working_tree import (
    capture_working_tree,
    preview_working_tree,
    validate_working_capture,
)

__all__ = [
    "AnalysisError",
    "ParseCache",
    "RepositoryTools",
    "analyze",
    "render_markdown",
    "verify_report",
    "capture_working_tree",
    "preview_working_tree",
    "validate_working_capture",
]
