#!/usr/bin/env python
"""Read geometry, integrated dielectric loss and native report images from a saved HFSS project."""
import argparse
import json
from pathlib import Path
import subprocess

from antenna import locate_aedt
from specification import SpecError


NATIVE = r'''
import json, os, traceback
import ScriptEnv
ScriptEnv.Initialize("Ansoft.ElectronicsDesktop")
project = oDesktop.OpenProject(CONFIG["project"])
try:
    design = project.SetActiveDesign(CONFIG["design"])
    editor = design.SetActiveEditor("3D Modeler")
    state = {"project": CONFIG["project"], "frequency_ghz": CONFIG["frequency_ghz"],
             "geometry_vertices_mm": {}, "dielectric_loss_w": {}, "warnings": []}
    for name in ("FeedSubstrate", "RadiatorSubstrate", "PortSheet", "Ground", "Patch", "FeedLine"):
        state["geometry_vertices_mm"][name] = [
            list(editor.GetVertexPosition(int(v))) for v in editor.GetVertexIDsFromObject(name)]
    calculator = design.GetModule("FieldsReporter")
    intrinsics = ["Freq:=", "%.12gGHz" % CONFIG["frequency_ghz"], "Phase:=", "0deg"]
    for name in ("FeedSubstrate", "RadiatorSubstrate"):
        try:
            calculator.CalcStack("clear")
            calculator.EnterQty("VolumeLossDensity")
            calculator.EnterVol(name)
            calculator.CalcOp("Integrate")
            calculator.ClcEval("Setup1 : LastAdaptive", intrinsics)
            raw = list(calculator.GetTopEntryValue("Setup1 : LastAdaptive", intrinsics))
            values = [float(value) for value in raw]
            if not values or any(abs(value - values[0]) > 1e-9 for value in values):
                raise ValueError("Inconsistent integrated loss values")
            state["dielectric_loss_w"][name] = {
                "value_w": values[0], "hfss_repeated_value_count": len(values)}
        except Exception as exc:
            state["warnings"].append(name + ": " + str(exc))
    state["report_images"] = {}
    state["images_requested"] = CONFIG["export_images"]
    # Persist physical evidence before invoking the native renderer, which can
    # terminate Desktop without raising a Python exception on some graphics setups.
    with open(os.path.join(CONFIG["output"], "field_audit.json"), "w") as handle:
        json.dump(state, handle, indent=2)
    if CONFIG["export_images"]:
        try:
            editor.FitAll()
            editor.ExportModelImageToFile(os.path.join(CONFIG["output"], "geometry.png"), 1400, 1000,
                ["NAME:SaveImageParams", "ShowAxis:=", True, "ShowGrid:=", False, "ShowRuler:=", False])
        except Exception as exc:
            state["warnings"].append("Model image: " + str(exc))
        report = design.GetModule("ReportSetup")
        report_names = list(report.GetAllReportNames())
        for name in ("S11", "VSWR_dB", "InputImpedance", "RealizedGain_3D",
                     "E_Plane_Phi90", "H_Plane_Phi0"):
            if name not in report_names:
                continue
            try:
                image_path = os.path.join(CONFIG["output"], name + ".png")
                report.ExportImageToFile(name, image_path, 1400, 900)
                if os.path.isfile(image_path) and os.path.getsize(image_path) > 100:
                    state["report_images"][name] = image_path
                else:
                    state["warnings"].append("Missing report image: " + name)
            except Exception as exc:
                state["warnings"].append(name + " image: " + str(exc))
    with open(os.path.join(CONFIG["output"], "field_audit.json"), "w") as handle:
        json.dump(state, handle, indent=2)
finally:
    oDesktop.CloseProject(project.GetName())
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", help="Completed aperture_patch run directory")
    parser.add_argument("--output", required=True, help="Empty audit directory")
    parser.add_argument("--aedt-exe")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--skip-images", action="store_true",
                        help="Read physical evidence without invoking the native graphics renderer")
    args = parser.parse_args()
    try:
        source = Path(args.run).resolve()
        spec = json.loads((source / "design_spec.json").read_text(encoding="utf-8-sig"))
        state = json.loads((source / "aedt_status.json").read_text(encoding="utf-8-sig"))
        project = source / (spec["name"] + ".aedt")
        if spec["topology"] != "aperture_patch" or not state.get("solved"):
            raise SpecError("Audit requires a solved aperture_patch project")
        if project.with_suffix(".aedt.lock").exists():
            raise SpecError("Project is in use; wait for its owner to close it")
        output = Path(args.output).resolve()
        if output.exists() and any(output.iterdir()):
            raise SpecError("Audit output must be empty")
        executable = locate_aedt(args.aedt_exe)
        output.mkdir(parents=True, exist_ok=True)
        config = {"project": str(project), "design": spec["name"],
                  "frequency_ghz": spec["frequency_ghz"], "output": str(output),
                  "export_images": not args.skip_images}
        script = output / "audit_in_aedt.py"
        script.write_text("import json\nCONFIG=json.loads(" +
                          repr(json.dumps(config, ensure_ascii=True)) + ")\n" + NATIVE, encoding="utf-8")
        with (output / "aedt_process.log").open("wb") as log:
            process = subprocess.Popen(
                [str(executable), "-ng", "-RunScriptAndExit", str(script)], cwd=str(output),
                stdout=log, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            print("Audit PID: %d" % process.pid, flush=True)
            try:
                code = process.wait(timeout=args.timeout)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=15)
                raise SpecError("Audit timed out")
        result = output / "field_audit.json"
        if code != 0 or not result.is_file():
            raise SpecError("Native field audit failed (exit=%s); inspect audit logs" % code)
        print(result.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        parser.exit(2, str(exc) + "\n")


if __name__ == "__main__":
    main()
