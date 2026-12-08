"""MODULE_CONTRACT: paths.py
PURPOSE: base project paths; root from the package location (src/newsagg -> root) or NEWSAGG_HOME.
LINKS: config.Settings.resolve
KEYWORDS: project root, NEWSAGG_HOME, config dir, prompts dir
"""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(os.environ.get("NEWSAGG_HOME") or Path(__file__).resolve().parents[2])
CONFIG_DIR = PROJECT_ROOT / "config"
PROMPTS_DIR = PROJECT_ROOT / "prompts"
