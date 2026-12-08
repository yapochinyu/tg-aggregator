"""MODULE_CONTRACT: llm/prompts.py
PURPOSE: load stage prompts from `prompts/<name>.md` - a YAML front matter with `version`, then the template.
INVARIANTS: a file without front matter, or without `version`, gets version "0"; placeholders are `$name`
    (string.Template), and `$$` is a literal dollar sign; any change of the text must bump `version`,
    because the version is stored with each result (`post_labels.prompt_version`, `pages.prompt_version`,
    `llm_calls`). Invalid YAML in the front matter raises `yaml.YAMLError` (not caught here). A stray `$`
    in the template raises ValueError only in `Prompt.render`; callers that use `template` as is
    (for example processors.labeling) never see it.
KEYWORDS: prompts, front matter, version, string.Template, placeholders, prompt_version
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from string import Template

import yaml

_FRONT_MATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)


@dataclass(frozen=True)
class Prompt:
    """PURPOSE: a loaded prompt - its name, version and template text."""

    name: str
    version: str
    template: str

    def render(self, **values: str) -> str:
        """PURPOSE: fill the `$name` placeholders with values.
        INVARIANTS: a missing value raises KeyError (a developer error); extra values are ignored.
        """
        return Template(self.template).substitute(values)


def load_prompt(prompts_dir: Path, name: str) -> Prompt:
    """PURPOSE: read the prompt file `prompts_dir/name.md` into a Prompt.
    INVARIANTS: a missing file raises FileNotFoundError; the version is stored as a string.
    """
    raw = (prompts_dir / f"{name}.md").read_text(encoding="utf-8")
    match = _FRONT_MATTER_RE.match(raw)
    meta = yaml.safe_load(match.group(1)) if match else {}
    body = raw[match.end() :] if match else raw
    return Prompt(name=name, version=str((meta or {}).get("version", "0")), template=body.strip())
