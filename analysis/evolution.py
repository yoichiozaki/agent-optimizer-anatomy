"""How run A's configuration changed round by round, for the article's scroll animation.

For each round, this finds the component the reflector rewrote by comparing the
attempt's files with its parent's, and keeps the new text exactly as the agent
received it. It also records the screening rows and results, and which values in
the new text came from those rows: report IDs and receipt numbers in the queries,
and foreign-currency amounts in the reports. A value counts only when one of the
round's three rows contains it.
The blog keeps a copy of the output as src/data/agent-optimizer-anatomy-evolution.json.

Usage:
  uv run python -m analysis.evolution --out data/derived/evolution.json
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DERIVED = ROOT / "data" / "derived"
DATASETS = ROOT / "datasets"
REPORTS = ROOT / "src" / "expense-review-agent" / "data" / "reports.json"

COMPONENTS = {
    "instructions": "instructions.md",
    "skill:foreign-currency": "skills/foreign-currency/SKILL.md",
    "skill:per-person-check": "skills/per-person-check/SKILL.md",
    "tools": "tools.json",
}
REPORT_ID = re.compile(r"EXP-\d{4}-\d{4}")
RECEIPT = re.compile(r"R-2\d{5}")
FOREIGN = re.compile(r"(\d+\.\d{2}) ?(USD|EUR)|(USD|EUR) ?(\d+\.\d{2})")


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_files(folder: Path) -> dict[str, str]:
    return {key: (folder / name).read_text(encoding="utf-8") for key, name in COMPONENTS.items()}


def tools_view(raw: str) -> list[dict]:
    """Each tool's name, description, and parameter descriptions, as served."""
    view = []
    for tool in json.loads(raw):
        function = tool.get("function") or tool
        properties = (function.get("parameters") or {}).get("properties") or {}
        view.append({
            "name": function["name"],
            "description": function.get("description") or "",
            "parameters": [{"name": name, "description": prop.get("description") or ""}
                           for name, prop in properties.items()],
        })
    return view


def doc(key: str, raw: str) -> dict:
    return {"tools": tools_view(raw)} if key == "tools" else {"text": raw}


def doc_text(document: dict) -> str:
    """Every string the viewer shows for a document, joined for searching."""
    if "text" in document:
        return document["text"]
    return "\n".join(part for tool in document["tools"]
                     for part in (tool["name"], tool["description"], *(p["description"] for p in tool["parameters"])))


def chars(sizes: dict, key: str) -> int:
    if key == "instructions":
        return sizes["instructions_chars"]
    if key == "tools":
        return sizes["tool_text_chars"]
    return sizes["skill_body_chars"][key.removeprefix("skill:")]


def row_values(rows: list[str], queries: dict[str, str], reports: dict[str, dict]) -> dict[str, list[str]]:
    """Value -> the rows whose query or report contains it."""
    values: dict[str, list[str]] = {}

    def add(value: str, row: str) -> None:
        if row not in values.setdefault(value, []):
            values[value].append(row)

    for row in rows:
        query = queries[row]
        for pattern in (REPORT_ID, RECEIPT):
            for match in pattern.findall(query):
                add(match, row)
        for report_id in REPORT_ID.findall(query):
            for line in reports[report_id]["lines"]:
                if line["currency"] != "JPY":
                    add(f"{line['amount']:.2f} {line['currency']}", row)
    return values


def highlights(text: str, values: dict[str, list[str]]) -> tuple[list[dict], list[str]]:
    """Values in `text` that came from the round's rows, and pattern matches that did not."""
    found: dict[str, dict] = {}
    other: list[str] = []
    candidates = [(m.group(0), "report_id", m.group(0)) for m in REPORT_ID.finditer(text)]
    candidates += [(m.group(0), "receipt", m.group(0)) for m in RECEIPT.finditer(text)]
    for m in FOREIGN.finditer(text):
        amount, currency = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        candidates.append((m.group(0), "amount", f"{float(amount):.2f} {currency}"))
    for shown, kind, value in candidates:
        if value in values:
            found.setdefault(shown, {"text": shown, "kind": kind, "rows": values[value]})
        elif shown not in other:
            other.append(shown)
    return list(found.values()), other


def build() -> dict:
    run = DERIVED / "run-a"
    attempts = sorted(_load(run / "attempts.json"), key=lambda a: a["first_seen"] or "")
    manifest = _load(run / "configs" / "manifest.json")
    folder_of = {entry["agent_version"]: name for name, entry in manifest.items()}
    figures = _load(DERIVED / "figures.json")
    verdicts = {v["round"]: v for v in figures["run_a"]["screening_verdicts"]}
    candidates = {c["name"]: c for c in _load(run / "candidates.json")}
    queries = {}
    for split in ("train", "validation"):
        for line in (DATASETS / f"{split}.jsonl").read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                queries[row["name"]] = row["query"]
    reports = _load(REPORTS)

    baseline = next(a for a in attempts if a["is_baseline"])
    files = {baseline["config_fp"]: read_files(run / "configs" / folder_of[baseline["agent_version"]])}
    origins = {baseline["config_fp"]: {key: 0 for key in COMPONENTS}}
    names = {baseline["config_fp"]: "baseline"}
    accepted = 0
    rounds = []
    for number, attempt in enumerate((a for a in attempts if not a["is_baseline"]), start=1):
        parent_fp = attempt["screening"]["parent_config_fp"]
        parent_files = files[parent_fp]
        own = read_files(run / "configs" / folder_of[attempt["agent_version"]])
        changed = [key for key in COMPONENTS if own[key] != parent_files[key]]
        if len(changed) != 1:
            raise ValueError(f"round {number} changed {changed} against its parent")
        component = changed[0]
        verdict = verdicts[number]
        candidate = None
        if verdict["accepted"]:
            accepted += 1
            candidate = accepted
        parent = next(a for a in attempts if a["config_fp"] == parent_fp)
        document = doc(component, own[component])
        values = row_values(attempt["screening"]["rows"], queries, reports)
        found, other = highlights(doc_text(document), values)
        rounds.append({
            "round": number,
            "attempt": folder_of[attempt["agent_version"]],
            "agent_version": attempt["agent_version"],
            "parent": names[parent_fp],
            "rows": attempt["screening"]["rows"],
            "component": component,
            "chars": {"before": chars(parent["sizes"], component), "after": chars(attempt["sizes"], component)},
            "sizes": {key: chars(attempt["sizes"], key) for key in COMPONENTS},
            "origins": {**origins[parent_fp], component: number},
            "doc": document,
            "highlights": found,
            "other_matches": other,
            "exact": verdict["exact"],
            "task_adherence": verdict["task_adherence"],
            "accepted": verdict["accepted"],
            "candidate": candidate,
            "score": round(candidates[f"candidate_{candidate}"]["score"], 3) if candidate else None,
        })
        files[attempt["config_fp"]] = own
        origins[attempt["config_fp"]] = rounds[-1]["origins"]
        names[attempt["config_fp"]] = f"candidate_{candidate}" if candidate else f"round_{number}"

    base_files = files[baseline["config_fp"]]
    return {
        "generated_by": "agent-optimizer-anatomy: uv run python -m analysis.evolution",
        "components": list(COMPONENTS),
        "files": COMPONENTS,
        "baseline": {
            "attempt": folder_of[baseline["agent_version"]],
            "sizes": {key: chars(baseline["sizes"], key) for key in COMPONENTS},
            "docs": {key: doc(key, base_files[key]) for key in COMPONENTS},
            "score": round(candidates["baseline"]["score"], 3),
        },
        "rounds": rounds,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = build()
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    for r in report["rounds"]:
        print(f"round {r['round']}  {r['component']:<24} parent={r['parent']:<12} "
              f"{r['chars']['before']} -> {r['chars']['after']}  candidate={r['candidate']}  "
              f"highlights={[h['text'] for h in r['highlights']]}  other={r['other_matches']}")


if __name__ == "__main__":
    main()
