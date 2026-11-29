#!/usr/bin/env python
"""Natural-language/JSON -> native AEDT script -> verified .aedt artifact."""
import argparse
import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

from specification import SpecError, from_prompt, normalize
from results import analyze
from run_evidence import RunGuard, utc_now, seal, sha256

HERE = Path(__file__).resolve().parent


def dump(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def locate_aedt(explicit=None):
    candidates = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    elif os.environ.get("AEDT_EXE"):
        candidates.append(Path(os.environ["AEDT_EXE"]))
    else:
        for key in sorted(os.environ, reverse=True):
            if key.startswith(("ANSYSEM_ROOT", "ANSYSEDT_ROOT")):
                candidates.append(Path(os.environ[key]) / "ansysedt.exe")
    for path in candidates:
        if path.is_file() and path.name.lower() == "ansysedt.exe":
            return path.resolve()
    raise SpecError("AEDT executable not found. Set AEDT_EXE or use --aedt-exe with the full ansysedt.exe path")


def doctor(args):
    try:
        exe = str(locate_aedt(args.aedt_exe))
    except SpecError as exc:
        exe = None
        error = str(exc)
    report = {"python": sys.version.split()[0], "python_executable": sys.executable,
              "aedt_executable": exe, "aedt_found": bool(exe),
              "backend": "native AEDT IronPython", "third_party_python_packages_required": False,
              "license": "not_checked (a real build checks availability)",
              "skill_directory": str(HERE.parent)}
    if not exe:
        report["error"] = error
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0 if exe else 2


def make_summary(output, spec, status, metrics):
    lines = ["# HFSS antenna delivery", "",
             "- Design: `%s` / `%s`" % (spec["name"], spec["topology"]),
             "- Target frequency: %.9g GHz" % spec["frequency_ghz"],
             "- Project: `%s.aedt`" % spec["name"],
             "- Workflow status: `%s`" % status.get("status", "unknown"),
             "- HFSS model validation: `%s`" % status.get("validation_passed", False),
             "- Solve finished: `%s`" % status.get("solved", False),
             "- Adaptive convergence: `%s`" % metrics.get("convergence", "unverified"),
             "- Engineering acceptance: `%s`" % metrics.get("acceptance", "unverified"), "",
             "## Dimensions (mm)", ""]
    if metrics.get("vswr_linear_at_target") is not None:
        lines[10:10] = ["- Target S11: %.6g dB" % metrics["s11_at_target_db"],
                        "- Target VSWR (linear): %.6g" % metrics["vswr_linear_at_target"],
                        "- Target dB(VSWR): %.6g dB" % metrics["vswr_db_at_target"],
                        "- Target evidence: `%s`" % metrics.get("target_evidence", "unknown")]
    lines.extend("- %s: %.9g" % item for item in sorted(spec["dimensions_mm"].items()))
    lines.extend(["", "## Assumptions", ""])
    lines.extend("- " + text for text in spec["assumptions"])
    if metrics.get("evidence") == "exported_csv":
        lines.extend(["", "## Measured exports", "", "```json",
                      json.dumps(metrics, ensure_ascii=False, indent=2), "```"])
    if status.get("error"):
        lines.extend(["", "## Failure details", "", "```text", status["error"], "```"])
    (output / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def build(args):
    if args.dry_run:
        return build_exclusive(args)
    with RunGuard(HERE.parent.parent):
        return build_exclusive(args)


def build_exclusive(args):
    if args.spec:
        raw = json.loads(Path(args.spec).read_text(encoding="utf-8-sig"))
        spec = normalize(raw)
    else:
        spec = from_prompt(args.prompt)
    if args.require_targets and (not args.solve or args.dry_run or spec["simulation"].get("screening_only")):
        raise SpecError("--require-targets requires --solve and a final, non-screening specification")
    # Resolve the environment before creating an output folder for actual builds.
    executable = None if args.dry_run else locate_aedt(args.aedt_exe)
    if args.output:
        output = Path(args.output).expanduser().resolve()
    else:
        tag = datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
        output = (HERE.parent.parent / "outputs" / (spec["name"] + "_" + tag)).resolve()
    if output.exists() and any(output.iterdir()):
        raise SpecError("Output directory must be empty; existing project files are never overwritten")
    output.mkdir(parents=True, exist_ok=True)
    project = output / (spec["name"] + ".aedt")
    run_id = uuid.uuid4().hex
    config = {"spec": spec, "run_id": run_id, "project": str(project), "status": str(output / "aedt_status.json"),
              "output_dir": str(output), "solve": args.solve}
    dump(output / "design_spec.json", spec)
    native = HERE / "aedt_runtime.py"
    # The generated script is standalone and carries an ASCII literal for Python 2.7.
    script = output / "build_in_aedt.py"
    # Use JSON with ensure_ascii so CPython 3 literals also work in IronPython 2.7.
    serialized = json.dumps(config, ensure_ascii=True)
    code = "# -*- coding: utf-8 -*-\nimport json\nCONFIG = json.loads(" + repr(serialized) + ")\n"
    if spec["topology"] == "stacked_cp":
        helpers = (HERE / "stacked_cp_runtime.py").read_text(encoding="utf-8")
    elif spec["topology"] == "patch_array":
        helpers = ((HERE / "patch_array.py").read_text(encoding="utf-8") + "\n"
                   + (HERE / "patch_array_runtime.py").read_text(encoding="utf-8"))
    else:
        helpers = ""
    script.write_text(code + helpers + "\n" + native.read_text(encoding="utf-8"), encoding="utf-8")
    manifest = {"schema_version": 2, "run_id": run_id, "started_utc": utc_now(),
                "launcher_pid": os.getpid(), "spec": str(output / "design_spec.json"),
                "project": str(project), "native_script": str(script), "backend": "native",
                "aedt_executable": str(executable) if executable else None,
                "solve_requested": args.solve, "status": "script_generated", "output_dir": str(output)}
    dump(output / "manifest.json", manifest)
    status = {"status": "script_generated", "solved": False, "validation_passed": False}
    metrics = {"evidence": "not_solved", "convergence": "unverified", "acceptance": "unverified"}
    if args.dry_run:
        dump(output / "metrics.json", metrics)
        make_summary(output, spec, status, metrics)
        print("DRY RUN: generated script only; no .aedt project exists.")
        print(str(output))
        return 0
    command = [str(executable), "-ng", "-RunScriptAndExit", str(script)]
    manifest["command"] = command
    manifest["status"] = "running"
    manifest["script_sha256"] = sha256(script)
    manifest["spec_sha256"] = sha256(output / "design_spec.json")
    dump(output / "manifest.json", manifest)
    print("Building %s with %s" % (spec["topology"], executable), flush=True)
    print("Output: %s" % output, flush=True)
    returncode = None
    try:
        # Keep the new process hidden; never attach to or close the user's Desktop.
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        with open(str(output / "aedt_process.log"), "wb") as log:
            proc = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                    cwd=str(output), creationflags=flags)
            manifest["pid"] = proc.pid
            dump(output / "manifest.json", manifest)
            try:
                returncode = proc.wait(timeout=args.timeout)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=15)
                raise RuntimeError("AEDT timed out; only the process started by this run was terminated")
        if (output / "aedt_status.json").exists():
            status = json.loads((output / "aedt_status.json").read_text(encoding="utf-8-sig"))
        if spec["topology"] == "cpw_slot" and status.get("status") == "completed":
            native_log = output / "build_in_aedt.log"
            log_text = native_log.read_text(encoding="utf-8", errors="replace") if native_log.exists() else ""
            lower_log = log_text.lower()
            port_warning = any(text in lower_log for text in (
                "conductors touch lumped port", "too many conductors",
                "too few conductors", "terminal assignment failed",
                "wave port has no", "unable to identify terminal",
                "additional propagating", "slowly decaying mode"))
            status["port_warning_detected"] = port_warning
            status["port_qualification_passed"] = (
                status.get("cpw_port_contacts_verified") is True
                and status.get("cpw_wave_port_face_verified") is True
                and status.get("port_geometry_verified") is True
                and status.get("cpw_terminals_verified") is True
                and not port_warning)
            if port_warning:
                status.setdefault("warnings", []).append(
                    "HFSS reported a CPW terminal/wave-port qualification warning")
            dump(output / "aedt_status.json", status)
        if returncode != 0 or status.get("status") != "completed":
            raise RuntimeError("AEDT failed (exit=%s, stage=%s): %s" %
                               (returncode, status.get("stage", "not_started"), status.get("error", "See aedt_process.log")))
        if not status.get("validation_passed") or not project.is_file() or project.stat().st_size < 1024:
            raise RuntimeError("AEDT did not produce a nonempty, validated native project")
        if args.solve and (not status.get("solved") or not (output / "s11.csv").is_file()):
            raise RuntimeError("Solve requested but no solved S11 evidence was exported")
        manifest["aedt_return_code"] = returncode
        manifest["finished_utc"] = utc_now()
        manifest["status"] = "processing_results"
        dump(output / "manifest.json", manifest)
        evidence = seal(output, manifest, status)
        if not evidence["identity_verified"]:
            raise RuntimeError("AEDT result identity could not be verified: " + str(evidence["identity_checks"]))
        metrics = analyze(spec, output)
        if spec["topology"] == "cpw_slot":
            metrics["port_qualification"] = {
                "passed": status.get("port_qualification_passed") is True,
                "native_warning_detected": status.get("port_warning_detected"),
                "geometry_contacts_verified": status.get("cpw_port_contacts_verified") is True,
                "contact_evidence": status.get("cpw_port_contact_evidence"),
            }
            if status.get("port_qualification_passed") is not True:
                metrics["acceptance"] = "unverified"
                metrics["sampled_targets"] = "unverified"
                metrics.setdefault("notes", []).append(
                    "CPW port qualification failed or remains unresolved; do not use this run for tuning or acceptance.")
        manifest["status"] = "completed"
    except (OSError, RuntimeError, ValueError) as exc:
        manifest["status"] = "failed"
        manifest["error"] = str(exc)
        status["status"] = "failed"
        status.setdefault("error", str(exc))
    manifest["aedt_return_code"] = returncode
    manifest.setdefault("finished_utc", utc_now())
    dump(output / "manifest.json", manifest)
    dump(output / "metrics.json", metrics)
    make_summary(output, spec, status, metrics)
    if manifest["status"] != "completed":
        print("FAILED: %s" % manifest["error"], file=sys.stderr)
        print("Diagnostics: %s" % output, file=sys.stderr)
        return 1
    print("CREATED: %s" % project)
    print("HFSS validation passed. Solved: %s. Convergence: %s." %
          (status["solved"], metrics.get("convergence", "unverified")))
    print("Engineering acceptance: %s." % metrics.get("acceptance", "unverified"))
    if args.require_targets and metrics.get("acceptance") != "passed_sampled_model":
        print("Target acceptance failed or remains unverified; preserve this candidate for diagnosis.", file=sys.stderr)
        return 3
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    d = sub.add_parser("doctor", help="Check local Python and AEDT discovery without using a license")
    d.add_argument("--aedt-exe")
    b = sub.add_parser("build", help="Generate a native AEDT project (runs AEDT unless --dry-run)")
    src = b.add_mutually_exclusive_group(required=True)
    src.add_argument("--prompt", help="Offline shorthand; use the skill for unrestricted natural language")
    src.add_argument("--spec", help="UTF-8 JSON design specification")
    b.add_argument("--output", help="Empty output directory; defaults to a unique outputs/ directory")
    b.add_argument("--aedt-exe")
    b.add_argument("--dry-run", action="store_true", help="Generate script/spec only; does not produce .aedt")
    b.add_argument("--solve", action="store_true", help="Run adaptive solution, sweep, and export evidence")
    b.add_argument("--require-targets", action="store_true",
                   help="Return exit 3 unless all sampled targets and convergence pass; does not replace numerical verification")
    b.add_argument("--timeout", type=int, default=900, help="AEDT timeout in seconds (default 900; increase for solves)")
    r = sub.add_parser("inspect", help="Recompute metrics from exported HFSS CSV files")
    r.add_argument("output")
    args = parser.parse_args()
    try:
        if args.action == "doctor":
            return doctor(args)
        if args.action == "build":
            if args.timeout < 10:
                raise SpecError("--timeout must be at least 10 seconds")
            return build(args)
        output = Path(args.output).resolve()
        spec = None
        try:
            spec = normalize(json.loads((output / "design_spec.json").read_text(encoding="utf-8-sig")))
            metrics = analyze(spec, output)
        except (OSError, ValueError) as exc:
            # Revoke any earlier passing metrics when the current exports/spec are invalid.
            if output.is_dir():
                invalid = {"evidence": "invalid_exports", "convergence": "unverified",
                           "acceptance": "unverified", "error": str(exc)}
                dump(output / "metrics.json", invalid)
                if spec is not None:
                    make_summary(output, spec, {"status": "invalid_exports", "error": str(exc)}, invalid)
                else:
                    (output / "summary.md").write_text(
                        "# Invalid result evidence\n\nAcceptance: unverified\n\n" + str(exc) + "\n", encoding="utf-8")
            raise
        dump(output / "metrics.json", metrics)
        state_path = output / "aedt_status.json"
        status = json.loads(state_path.read_text(encoding="utf-8-sig")) if state_path.exists() else {"status": "unknown"}
        make_summary(output, spec, status, metrics)
        print(json.dumps(metrics, ensure_ascii=True, indent=2))
        return 0
    except (SpecError, OSError, ValueError) as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
