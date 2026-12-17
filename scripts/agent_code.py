"""Record the code each deployed agent version runs.

A version's definition names its code only by `code_configuration.content_hash`, the SHA-256
of the zip azd uploaded; nothing in it points to a git commit. This downloads each version's
zip with `azd ai agent code download` and records the path, size and SHA-256 of every entry,
so that analysis.versioning can match versions to commits. The zips themselves are not kept:
azd builds them from the working folder, so they also carry the gitignored obs.local.json
with the observation workspace's connection string.

Usage:
  uv run python -m scripts.agent_code --agent expense-review-agent --versions 1 2 3 4 --out data/raw/agent-code.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ATTEMPTS = 3


def download(agent: str, version: str, dest: Path) -> str:
    """Download one version's zip and return the SHA-256 that azd printed."""
    command = ["azd", "ai", "agent", "code", "download", agent, "--version", version,
               "--zip", "--dest", str(dest), "--no-prompt"]
    output = ""
    for _ in range(ATTEMPTS):  # the first token request of a session sometimes fails
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                                errors="replace")
        output = result.stdout + result.stderr
        if result.returncode == 0 and dest.is_file():
            for line in output.splitlines():
                if line.startswith("SHA-256:"):
                    return line.split(":", 1)[1].strip()
            return ""
    raise RuntimeError(f"azd ai agent code download failed for version {version}:\n{output[-800:]}")


def describe(zip_path: Path) -> dict:
    data = zip_path.read_bytes()
    entries, times = [], set()
    with zipfile.ZipFile(zip_path) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            times.add("%04d-%02d-%02dT%02d:%02d:%02d" % info.date_time)
            entries.append({"path": info.filename, "bytes": info.file_size,
                            "sha256": hashlib.sha256(archive.read(info)).hexdigest()})
    return {"zip_bytes": len(data), "zip_sha256": hashlib.sha256(data).hexdigest(),
            "entry_times": sorted(times), "entries": sorted(entries, key=lambda e: e["path"])}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--agent", required=True)
    parser.add_argument("--versions", nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    versions = []
    with tempfile.TemporaryDirectory() as tmp:
        for version in args.versions:
            zip_path = Path(tmp) / f"v{version}.zip"
            printed = download(args.agent, version, zip_path)
            record = {"version": version, "azd_printed_sha256": printed, **describe(zip_path)}
            versions.append(record)
            print(f"version {version}: {len(record['entries'])} files, zip sha256 {record['zip_sha256'][:12]}")
    report = {
        "generated_by": "agent-optimizer-anatomy: uv run python -m scripts.agent_code",
        "downloaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "agent": args.agent,
        "versions": versions,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
