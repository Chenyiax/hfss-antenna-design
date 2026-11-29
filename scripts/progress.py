#!/usr/bin/env python
"""Read native AEDT solve progress without opening or modifying the project."""
import argparse
import json
import re
import time
from pathlib import Path


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def snapshot(directory):
    root = Path(directory).resolve()
    if not root.is_dir():
        raise ValueError("Run directory does not exist: "+str(root))
    state = read_json(root/"aedt_status.json")
    manifest = read_json(root/"manifest.json")
    files = [p for results in root.glob("*.aedtresults") for p in results.rglob("*")
             if p.is_file() and p.suffix in (".profile", ".EMConvData", ".sd", ".txt")]
    latest = max(files, key=lambda p: p.stat().st_mtime, default=None)
    profile = max((p for p in files if p.suffix == ".profile"),
                  key=lambda p: p.stat().st_mtime, default=None)
    convergence = max((p for p in files if p.suffix == ".EMConvData"),
                      key=lambda p: p.stat().st_mtime, default=None)
    result = {
        "run": str(root), "launcher_status": manifest.get("status"),
        "native_status": state.get("status"), "native_stage": state.get("stage"),
        "solved": state.get("solved"), "run_id": state.get("run_id"),
        "native_pid": state.get("native_pid"), "exported_csv_files": len(list(root.glob("*.csv"))),
        "note": "Read-only progress, not acceptance. AnalyzeAll may leave native_stage=solving until all sweeps finish.",
    }
    if latest:
        result.update(latest_native_file=str(latest.relative_to(root)),
                      seconds_since_native_file_update=round(max(0, time.time()-latest.stat().st_mtime), 1))
    if profile:
        frequencies = re.findall(r"Name='Frequency - ([^']+)'",
                                 profile.read_text(encoding="utf-8", errors="replace"))
        if frequencies:
            result["last_profile_frequency"] = frequencies[-1]
    if convergence:
        text = convergence.read_text(encoding="utf-8", errors="replace")
        passes = re.findall(r"PassNo=(\d+)", text)
        deltas = re.findall(r"MaxMagDeltaS\(([^,]+),", text)
        if passes:
            result["last_recorded_adaptive_pass"] = int(passes[-1])
        if deltas:
            result["last_recorded_delta_s"] = float(deltas[-1])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--interval", type=int, default=20)
    args = parser.parse_args()
    if not 5 <= args.interval <= 60:
        parser.error("--interval must be between 5 and 60 seconds")
    try:
        while True:
            result = snapshot(args.run)
            print(json.dumps(result, ensure_ascii=False), flush=True)
            if (not args.watch or result["launcher_status"] in ("completed", "failed")
                    or result["native_status"] == "failed"):
                break
            time.sleep(args.interval)
    except (OSError, ValueError) as exc:
        parser.exit(2, str(exc)+"\n")


if __name__ == "__main__":
    main()
