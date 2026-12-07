"""Export observation events from the dedicated Application Insights (Log Analytics) workspace.

Payload chunks are stitched back onto their parent event, so each output line is
one complete event as the agent emitted it.

Usage:
  uv run python -m scripts.collect_obs --run run-a --since 2026-12-10T00:00:00Z [--until ...]
Environment:
  OBS_LOG_ANALYTICS_WORKSPACE_ID  workspace behind the observation Application Insights
"""

from __future__ import annotations

import argparse
import json
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from azure.identity import DefaultAzureCredential
from azure.monitor.query import LogsQueryClient, LogsQueryStatus

from scripts.redact import redact

ROOT = Path(__file__).resolve().parents[1]
RECORD_FIELD = "record"  # must match observe.RECORD_FIELD

QUERY = """
AppTraces
| where TimeGenerated between (datetime({since}) .. datetime({until}))
| where tostring(Properties.run_tag) == '{run_tag}'
| project TimeGenerated, Message, Properties
| order by TimeGenerated asc
"""


def _parse(value):
    if isinstance(value, str) and value[:1] in "[{":
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def fetch(run_tag: str, since: datetime, until: datetime) -> list[dict]:
    client = LogsQueryClient(DefaultAzureCredential())
    query = QUERY.format(since=since.isoformat(), until=until.isoformat(), run_tag=run_tag.replace("'", ""))
    result = client.query_workspace(os.environ["OBS_LOG_ANALYTICS_WORKSPACE_ID"], query, timespan=None)
    if result.status != LogsQueryStatus.SUCCESS:
        raise SystemExit(f"query failed: {result.partial_error}")
    table = result.tables[0]
    rows = []
    for row in table.rows:
        record = dict(zip(table.columns, row))
        properties = record["Properties"]
        if isinstance(properties, str):
            properties = json.loads(properties)
        rows.append({"message": record["Message"], **properties})
    return rows


def stitch(rows: list[dict]) -> list[dict]:
    """Rebuild payloads from their chunks, then parse JSON-looking values.

    Chunk text stays a raw string until all chunks are joined: parsing a chunk
    on its own would turn a one-chunk JSON payload into a Python object too early.
    """
    chunks: dict[tuple[str, str], list[dict]] = defaultdict(list)
    events = []
    for row in rows:
        if row.get("message") == "payload_chunk":
            chunks[(row["payload_id"], row["field"])].append(row)
        else:
            events.append({key: _parse(value) for key, value in row.items()})
    for event in events:
        payload_id = event.get("payload_id")
        if not payload_id:
            continue
        for field in str(event.get("payload_fields", "")).split(","):
            parts = sorted(chunks.get((payload_id, field), []), key=lambda c: int(c["chunk_index"]))
            if parts:
                event[f"payload_{field}"] = _parse("".join(str(p["text"]) for p in parts))
                event[f"payload_{field}_complete"] = len(parts) == int(parts[0]["chunk_count"])
    return sorted((_typed(event) for event in events),
                  key=lambda e: (str(e.get("ts")), str(e.get("process_id")), int(e.get("seq", 0))))


def _typed(event: dict) -> dict:
    """Prefer the typed record the agent shipped over the stringified custom dimensions."""
    record = event.get(f"payload_{RECORD_FIELD}")
    if not isinstance(record, dict):
        return event
    payloads = {k: v for k, v in event.items()
                if k.startswith("payload_") and not k.startswith(f"payload_{RECORD_FIELD}")
                and k not in ("payload_id", "payload_fields")}
    return {**record, **payloads}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True, help="run tag and folder name under data/raw")
    parser.add_argument("--since", required=True)
    parser.add_argument("--until")
    args = parser.parse_args()
    since = datetime.fromisoformat(args.since.replace("Z", "+00:00"))
    until = datetime.fromisoformat(args.until.replace("Z", "+00:00")) if args.until else (
        datetime.now(timezone.utc) + timedelta(minutes=5))
    events = stitch(fetch(args.run, since, until))
    out = ROOT / "data" / "raw" / args.run / "agent_events.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as handle:
        for event in events:
            handle.write(json.dumps(redact(event), ensure_ascii=False) + "\n")
    print(f"{len(events)} events -> {out}")


if __name__ == "__main__":
    main()
