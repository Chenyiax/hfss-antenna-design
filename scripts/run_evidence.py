"""Exclusive local AEDT runs and verifiable identities for generated artifacts."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess

from specification import SpecError


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def managed_processes(workspace):
    """Read process command lines; do not attach to or terminate any session."""
    if os.name != "nt":
        return []
    command = ("Get-CimInstance Win32_Process -Filter \"Name = 'ansysedt.exe'\" | "
               "Select-Object ProcessId,ParentProcessId,CreationDate,CommandLine | "
               "ConvertTo-Json -Compress")
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True, text=True, timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise SpecError("Cannot verify AEDT process ownership: " + result.stderr.strip())
    rows = json.loads(result.stdout.strip() or "[]")
    if isinstance(rows, dict):
        rows = [rows]
    prefix = str(Path(workspace).resolve()).replace("\\", "/").lower().rstrip("/") + "/"
    return [r for r in rows if "-runscriptandexit" in (r.get("CommandLine") or "").lower()
            and prefix in (r.get("CommandLine") or "").replace("\\", "/").lower()]


class RunGuard:
    """Hold an OS lock and reject an orphaned managed Desktop before launching."""
    def __init__(self, workspace):
        self.workspace = Path(workspace).resolve()
        self.stream = None

    def __enter__(self):
        output = self.workspace / "outputs"
        output.mkdir(exist_ok=True)
        self.stream = (output / ".aedt_execution.lock").open("a+b")
        self.stream.seek(0, 2)
        if not self.stream.tell():
            self.stream.write(b"\0")
            self.stream.flush()
        self.stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.stream.close()
            self.stream = None
            raise SpecError("Another managed AEDT run holds the execution lock")
        try:
            active = managed_processes(self.workspace)
            if active:
                raise SpecError("A managed AEDT process is still running; preserve it and inspect ownership: "
                                + json.dumps(active, ensure_ascii=True))
        except Exception:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *args):
        if self.stream:
            self.stream.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream.fileno(), fcntl.LOCK_UN)
            self.stream.close()
            self.stream = None


def require_run_identity(run_id, pid):
    if not isinstance(run_id, str) or not run_id.strip():
        raise SpecError("Native run identity requires a nonempty run_id")
    if type(pid) is not int or pid <= 0:
        raise SpecError("Native run identity requires a positive integer PID")


def seal(output, manifest, state):
    """Seal raw outputs after AEDT exit, before acceptance is calculated."""
    output = Path(output).resolve()
    require_run_identity(manifest.get("run_id"), manifest.get("pid"))
    require_run_identity(state.get("run_id"), state.get("native_pid"))
    identity = {
        "run_id": manifest.get("run_id") == state.get("run_id"),
        "process_id": manifest.get("pid") == state.get("native_pid"),
        "project_path": str(Path(state.get("project", "")).resolve()).lower()
                        == str(Path(manifest["project"]).resolve()).lower(),
        "design_name": state.get("actual_design") == state.get("design"),
        "project_name": state.get("actual_project") == Path(manifest["project"]).stem,
        "normal_exit": manifest.get("aedt_return_code") == 0,
        "completed": state.get("status") == "completed",
    }
    records = {}
    excluded = {"metrics.json", "manifest.json", "summary.md", "evidence_manifest.json"}
    for path in sorted(output.iterdir()):
        if path.is_file() and path.name not in excluded and path.suffix.lower() in (
                ".csv", ".txt", ".aedt", ".json", ".py"):
            st = path.stat()
            records[path.name] = dict(sha256=sha256(path), bytes=st.st_size,
                                      modified_utc=datetime.datetime.fromtimestamp(
                                          st.st_mtime, datetime.timezone.utc).isoformat())
    record = dict(schema_version=1, run_id=manifest.get("run_id"),
                  native_pid=manifest.get("pid"),
                  started_utc=manifest.get("started_utc"), finished_utc=manifest.get("finished_utc"),
                  sealed_utc=utc_now(), identity_checks=identity,
                  identity_verified=all(identity.values()), artifacts=records)
    (output / "evidence_manifest.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return record


def check_evidence(output):
    """Reject quarantine, mismatched identity, and any modified sealed raw file."""
    output = Path(output)
    if (output / "result_quarantine.json").exists():
        raise ValueError("Candidate is quarantined; use an independently rebuilt run")
    path = output / "evidence_manifest.json"
    if not path.exists():
        return {"status": "legacy_unsealed", "identity_verified": False}
    record = json.loads(path.read_text(encoding="utf-8-sig"))
    if record.get("identity_verified") is not True:
        raise ValueError("Native run identity is not verified")
    required = {"design_spec.json", "aedt_status.json", "build_in_aedt.py"}
    required.update(p.name for p in output.glob("*.csv"))
    required.update(name for name in ("convergence.txt", "dielectric_loss.json")
                    if (output/name).exists())
    missing = required - set(record.get("artifacts", {}))
    if missing:
        raise ValueError("Consumed raw evidence was not sealed: " + ", ".join(sorted(missing)))
    manifest = json.loads((output/"manifest.json").read_text(encoding="utf-8-sig"))
    state = json.loads((output/"aedt_status.json").read_text(encoding="utf-8-sig"))
    require_run_identity(record.get("run_id"), record.get("native_pid"))
    require_run_identity(manifest.get("run_id"), manifest.get("pid"))
    require_run_identity(state.get("run_id"), state.get("native_pid"))
    recorded_pid = record["native_pid"]
    if (manifest.get("run_id") != record["run_id"] or state.get("run_id") != record["run_id"]
            or manifest.get("pid") != recorded_pid or state.get("native_pid") != recorded_pid
            or manifest.get("aedt_return_code") != 0 or state.get("status") != "completed"):
        raise ValueError("Current manifest or native state does not match the sealed run")
    for key,name in (("spec_sha256","design_spec.json"),("script_sha256","build_in_aedt.py")):
        if key in manifest and manifest[key] != record["artifacts"][name]["sha256"]:
            raise ValueError("Manifest input hash disagrees with sealed artifact: " + name)
    for name, item in record["artifacts"].items():
        artifact = output / name
        if artifact.parent.resolve() != output.resolve() or not artifact.is_file():
            raise ValueError("Missing or invalid sealed artifact: " + name)
        if sha256(artifact) != item["sha256"]:
            raise ValueError("Raw evidence changed since AEDT completed: " + name)
    return {"status": "sealed", "identity_verified": True, "run_id": record["run_id"]}
