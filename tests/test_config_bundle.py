import json
import shutil
from pathlib import Path

import pytest

import config_bundle
from observe import Observer

AGENT_DIR = Path(__file__).resolve().parents[1] / "src" / "expense-review-agent"


@pytest.fixture
def local_configs(tmp_path, monkeypatch):
    target = tmp_path / ".agent_configs"
    shutil.copytree(AGENT_DIR / ".agent_configs", target)
    for name in ("OPTIMIZATION_CONFIG", "OPTIMIZATION_CANDIDATE_ID", "OPTIMIZATION_RESOLVE_ENDPOINT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPTIMIZATION_LOCAL_DIR", str(target))
    return target


def test_baseline_loads_skills_from_directory(local_configs):
    bundle = config_bundle.load_bundle(Observer())
    assert bundle.source.startswith("local:") and bundle.source.endswith("baseline")
    assert bundle.skills_origin == "skills_dir"
    assert sorted(bundle.skills) == ["foreign-currency", "per-person-check"]
    assert "## Available Skills" in bundle.composed_instructions
    assert [t["name"] for t in bundle.responses_tools][-1] == "load_skill"
    # No temperature: azd rewrites metadata.yaml without it, matching the configs the optimizer serves.
    assert bundle.model == "gpt-4.1-mini" and bundle.temperature is None


def test_inline_candidate_overrides_baseline_and_changes_fingerprint(local_configs, monkeypatch):
    baseline = config_bundle.load_bundle(Observer())
    tools = json.loads((local_configs / "baseline" / "tools.json").read_text(encoding="utf-8"))
    tools[0]["function"]["description"] = "申請を取得する。審査の最初に必ず呼ぶ。"
    candidate = {"instructions": "新しい指示", "model": "gpt-4.1-mini", "temperature": 0, "tools": tools,
                 "skills": [{"name": "per-person-check", "description": "d", "body": "税抜で割る"}]}
    monkeypatch.setenv("OPTIMIZATION_CONFIG", json.dumps(candidate, ensure_ascii=False))
    inline = config_bundle.load_bundle(Observer())

    assert inline.source == "env:OPTIMIZATION_CONFIG"
    assert inline.skills_origin == "config"
    assert inline.fingerprints["instructions"] != baseline.fingerprints["instructions"]
    assert inline.fingerprints["tools"] != baseline.fingerprints["tools"]
    assert inline.fingerprints["tools_schema"] == baseline.fingerprints["tools_schema"]


def test_missing_candidate_folder_falls_back_to_baseline(local_configs, monkeypatch):
    monkeypatch.setenv("OPTIMIZATION_CANDIDATE_ID", "cand_does_not_exist")
    bundle = config_bundle.load_bundle(Observer())
    assert bundle.source.endswith("baseline")
    assert bundle.candidate_id == "cand_does_not_exist"
