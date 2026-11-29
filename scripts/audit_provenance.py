#!/usr/bin/env python
"""Inventory legacy candidates without changing their engineering results."""
import argparse
import csv
import datetime
import json
import math
from pathlib import Path
import re

from run_evidence import sha256, utc_now, managed_processes


def read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def inventory(root):
    manifest = read(root / "manifest.json")
    spec = read(root / "design_spec.json")
    state = read(root / "aedt_status.json")
    project = root / (spec.get("name", "missing") + ".aedt")
    paths = [root / n for n in (
        "manifest.json", "design_spec.json", "aedt_status.json", "build_in_aedt.py",
        "build_in_aedt.log", "metrics.json", "efficiency.csv", "two_port.csv",
        "matching_target.csv", "convergence.txt")] + [project]
    files = {p.name: dict(sha256=sha256(p), bytes=p.stat().st_size,
                         modified_utc=datetime.datetime.fromtimestamp(
                             p.stat().st_mtime, datetime.timezone.utc).isoformat())
             for p in paths if p.is_file()}
    log = root / "build_in_aedt.log"
    text = log.read_text(encoding="utf-8-sig", errors="replace") if log.exists() else ""
    lines = [line.strip() for line in text.splitlines() if re.search(
        "Batch Script:|Starting Batch|Stopping Batch|Normal completion|error|validation", line, re.I)]
    checks = {
        "manifest_path_matches": manifest.get("output_dir", "").lower() == str(root.resolve()).lower(),
        "state_design_matches": state.get("design") == spec.get("name"),
        "state_project_matches": state.get("project", "").lower() == str(project.resolve()).lower(),
        "log_script_matches": str((root/"build_in_aedt.py").resolve()).replace("\\", "/").lower()
                              in text.replace("\\", "/").lower(),
        "normal_exit": manifest.get("aedt_return_code") == 0,
        "validation_passed": state.get("validation_passed") is True,
        "solved": state.get("solved") is True,
        "log_completion": "Normal completion of simulation" in text,
        "single_port": state.get("external_port_count") == 1 and not spec.get("diagnostic_two_port", False)}
    efficiency = None
    if (root/"efficiency.csv").is_file():
        with (root/"efficiency.csv").open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        if len(rows) == 1:
            efficiency = {k: float(v) for k, v in rows[0].items()}
            value = efficiency.get("PeakRealizedGain []")
            if value and value > 0:
                efficiency["PeakRealizedGain_dBi_converted"] = 10*math.log10(value)
    return dict(directory=str(root.resolve()), project=str(project.resolve()), pid=manifest.get("pid"),
                workflow=manifest.get("status"), diagnostic_two_port=spec.get("diagnostic_two_port", False),
                screening_only=spec.get("simulation", {}).get("screening_only", False),
                checks=checks, files=files, native_log_events=lines, efficiency_raw=efficiency,
                provenance="legacy: no sealed run token; path/log consistency only",
                eligible_for_final_acceptance=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", default=str(Path(__file__).resolve().parents[2]))
    parser.add_argument("--output", required=True)
    parser.add_argument("--quarantine", nargs="*", default=[])
    args = parser.parse_args()
    workspace = Path(args.workspace).resolve()
    output = Path(args.output).resolve()
    if output.exists():
        parser.error("Use a new report file; preserve prior audit records")
    records = [inventory(p) for p in sorted((workspace/"outputs").glob("stacked_cp*"))
               if p.is_dir() and (p/"manifest.json").is_file()]
    active = managed_processes(workspace)
    for name in args.quarantine:
        path = (workspace/"outputs"/name).resolve()
        if path.parent != (workspace/"outputs").resolve() or not path.is_dir():
            parser.error("Quarantine must name an existing direct output directory")
        if any(str(path).replace("\\", "/").lower() in
               (p.get("CommandLine") or "").replace("\\", "/").lower() for p in active):
            parser.error("Do not quarantine an active run")
        marker = path/"result_quarantine.json"
        if not marker.exists():
            marker.write_text(json.dumps(dict(
                status="quarantined", recorded_utc=utc_now(),
                reason="Legacy diagnostic, validation-failed, or interrupted candidate; "
                       "excluded from performance acceptance and optimization until independently rebuilt.",
                audit_report=str(output)), ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(dict(recorded_utc=utc_now(), active_managed_processes=active,
                                     candidates=records), ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(str(output))


if __name__ == "__main__":
    main()
