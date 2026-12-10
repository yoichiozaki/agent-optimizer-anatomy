"""The five baseline files as I wrote them, for the article's file viewer (section 2.3).

On the first submission azd rewrote metadata.yaml and dropped `temperature: 0`
(commit 014b09d), so the files are read from the experiment's first commit, not
from the working tree. The other four files never changed. The character counts
quoted in the article are computed here and checked against attempts.json.
The blog keeps a copy of the output as src/data/agent-optimizer-anatomy-baseline-files.json.

Usage:
  uv run python -m analysis.baseline_files --out data/derived/baseline-files.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

from analysis.attempts import _description_chars

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "src/expense-review-agent/.agent_configs/baseline"
# The experiment's first commit: the baseline exactly as written, before azd rewrote metadata.yaml.
AS_WRITTEN = "2cc7792"
FILES = (
    "metadata.yaml",
    "instructions.md",
    "tools.json",
    "skills/foreign-currency/SKILL.md",
    "skills/per-person-check/SKILL.md",
)


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout


def skill_body(text: str) -> str:
    """The body of a SKILL.md, after its YAML frontmatter."""
    if text.startswith("---"):
        text = text.split("---", 2)[2]
    return text.strip()


def summary(path: str, content: str) -> dict:
    if path == "instructions.md":
        return {"chars": len(content.strip())}
    if path == "tools.json":
        tools = [tool.get("function") or tool for tool in json.loads(content)]
        return {"tools": len(tools), "description_chars": sum(_description_chars(tool) for tool in tools)}
    if path.endswith("SKILL.md"):
        return {"body_chars": len(skill_body(content))}
    return {}


def build(revision: str = AS_WRITTEN) -> dict:
    files = []
    for path in FILES:
        content = git("show", f"{revision}:{BASELINE}/{path}")
        files.append({"path": path, "content": content, **summary(path, content)})
    return {
        "generated_by": "agent-optimizer-anatomy: uv run python -m analysis.baseline_files",
        "revision": git("rev-parse", revision).strip(),
        "files": files,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = build()
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    for item in report["files"]:
        extra = {k: v for k, v in item.items() if k not in ("path", "content")}
        print(f"{item['path']:<36} {len(item['content']):>5} chars  {extra}")


if __name__ == "__main__":
    main()
