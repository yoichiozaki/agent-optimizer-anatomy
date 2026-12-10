import json
from pathlib import Path

from analysis.baseline_files import FILES, ROOT, build, skill_body

DERIVED = ROOT / "data" / "derived"


def test_skill_body_drops_the_frontmatter():
    assert skill_body("---\nname: a\ndescription: b\n---\n\n# A\n\nbody\n") == "# A\n\nbody"
    assert skill_body("no frontmatter\n") == "no frontmatter"


def test_baseline_files_are_the_files_as_written():
    report = build()
    files = {item["path"]: item for item in report["files"]}
    assert list(files) == list(FILES)
    assert "temperature: 0" in files["metadata.yaml"]["content"]
    working_tree = ROOT / "src" / "expense-review-agent" / ".agent_configs" / "baseline"
    assert "temperature" not in (working_tree / "metadata.yaml").read_text(encoding="utf-8")
    for path in FILES[1:]:
        assert files[path]["content"] == (working_tree / path).read_text(encoding="utf-8")


def test_counts_match_the_configuration_the_service_served():
    files = {item["path"]: item for item in build()["files"]}
    served = next(a for a in json.loads((DERIVED / "run-a" / "attempts.json").read_text(encoding="utf-8"))
                  if a["is_baseline"])["sizes"]
    assert files["instructions.md"]["chars"] == served["instructions_chars"] == 262
    assert files["skills/foreign-currency/SKILL.md"]["body_chars"] == served["skill_body_chars"]["foreign-currency"]
    assert files["skills/per-person-check/SKILL.md"]["body_chars"] == served["skill_body_chars"]["per-person-check"]
    # The service appended "\n(no parameters)" (16 characters) to the parameterless tool.
    assert files["tools.json"]["description_chars"] == served["tool_text_chars"] - 16 == 128
    assert files["tools.json"]["tools"] == 5
