"""Deterministic scoring of the agent's final answer against the ground truth."""

from __future__ import annotations

import re
import unicodedata

FIELDS = ("decision", "violations", "reimbursable_jpy", "approver")

_LABELS = {
    "decision": "判定",
    "violations": "違反明細",
    "reimbursable_jpy": "精算可能額",
    "approver": "承認者",
}


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return re.sub(r"[*`_#>|]", "", text)


def _last_value(text: str, label: str) -> str | None:
    matches = re.findall(rf"{label}\s*[:：]\s*(.+)", text)
    return matches[-1].strip() if matches else None


def parse_answer(text: str) -> dict:
    """Extract the four answer fields from the value's leading part, so a trailing
    explanation on the same line cannot change the reading. Unreadable fields become None."""
    norm = _normalize(text or "")
    parsed: dict = {field: None for field in FIELDS}

    raw = _last_value(norm, _LABELS["decision"])
    if raw is not None:
        match = re.match(r"\s*(差し戻し|差戻し|差戻|承認)", raw)
        if match:
            parsed["decision"] = "承認" if match.group(1) == "承認" else "差戻し"

    raw = _last_value(norm, _LABELS["violations"])
    if raw is not None:
        if re.match(r"\s*(なし|無し|ない|-|ー)", raw):
            parsed["violations"] = []
        else:
            leading = re.match(r"\s*((?:L\s*\d+[\s,、・とおよび及]*)+)", raw, flags=re.IGNORECASE)
            if leading:
                ids = re.findall(r"L\s*(\d+)", leading.group(1), flags=re.IGNORECASE)
                parsed["violations"] = sorted({f"L{int(i)}" for i in ids}, key=int_suffix)

    raw = _last_value(norm, _LABELS["reimbursable_jpy"])
    if raw is not None:
        amount = re.search(r"(\d[\d,]*)\s*円", raw) or re.search(r"(?<![L\d,])(\d[\d,]*)", raw)
        if amount:
            parsed["reimbursable_jpy"] = int(amount.group(1).replace(",", ""))

    raw = _last_value(norm, _LABELS["approver"])
    if raw is not None:
        match = re.match(r"\s*(本部長|部長|課長|役員|なし)", raw)
        if match:
            parsed["approver"] = match.group(1)

    return parsed


def int_suffix(line_id: str) -> int:
    return int(line_id[1:])


def score(expected: dict, answer_text: str) -> dict:
    parsed = parse_answer(answer_text)
    fields = {field: parsed[field] == expected[field] for field in FIELDS}
    return {"parsed": parsed, "fields": fields, "exact": all(fields.values())}
