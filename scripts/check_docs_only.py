"""MODULE_CONTRACT: scripts/check_docs_only.py
PURPOSE: prove that a branch changed only docstrings and comments in src/ — program behaviour is untouched
LINKS: tasks/T-001-contracts-rule-and-sample.md, tests/acceptance/test_contracts.py
KEYWORDS: docs only, ast compare, docstrings, comments, behaviour unchanged, acceptance

Usage: uv run python scripts/check_docs_only.py [base-ref]   (base-ref defaults to main)
Exit code 0 — only docstrings/comments differ; 1 — executable code differs (files are listed).
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def git(*args: str) -> str:
    """PURPOSE: stdout of a git command run in the repository root; raises on a non-zero exit."""
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, encoding="utf-8", check=True)
    return result.stdout


def code_shape(source: str) -> str:
    """PURPOSE: canonical dump of the code with every docstring removed.
    INVARIANTS: comments and formatting never affect the result (ast ignores them); two sources with
        the same result execute the same statements.
    """
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        first = node.body[0] if node.body else None
        is_doc = isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
        if is_doc and isinstance(first.value.value, str):  # type: ignore[union-attr]
            node.body = node.body[1:] or [ast.Pass()]
    return ast.dump(tree)


def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else "main"
    fork = git("merge-base", base, "HEAD").strip()
    changed = [p for p in git("diff", "--name-only", fork, "--", "src").splitlines() if p.endswith(".py")]
    bad: list[str] = []
    for rel in changed:
        path = ROOT / rel
        try:
            before = git("show", f"{fork}:{rel}")
        except subprocess.CalledProcessError:
            bad.append(f"{rel}: new file")
            continue
        if not path.exists():
            bad.append(f"{rel}: deleted")
        elif code_shape(before) != code_shape(path.read_text(encoding="utf-8")):
            bad.append(f"{rel}: executable code changed")
    if bad:
        print("FAIL: changes are not limited to docstrings and comments:")
        print("\n".join(f"  {line}" for line in bad))
        return 1
    print(f"OK: {len(changed)} changed file(s), docstrings and comments only")
    return 0


if __name__ == "__main__":
    sys.exit(main())
