#!/usr/bin/env python
"""Read a closed project's native quantity catalog and optional loss integrals."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
from antenna import locate_aedt
from specification import SpecError
from run_evidence import RunGuard, utc_now, sha256

NATIVE = r'''
import ScriptEnv
import json
import traceback
import os
import math
ScriptEnv.Initialize("Ansoft.ElectronicsDesktop")
result = {"status":"started","warnings":[], "native_pid": os.getpid(),
          "project": CONFIG["project"], "design": CONFIG["design"]}
project = None
try:
    project = oDesktop.OpenProject(CONFIG["project"])
    design = project.SetActiveDesign(CONFIG["design"])
    result["actual_project"] = project.GetName()
    result["actual_design"] = design.GetName()
    report = design.GetModule("ReportSetup")
    catalog = {}
    for kind in ("Modal Solution Data","Antenna Parameters","Far Fields"):
        context = "3D" if kind != "Modal Solution Data" else ""
        try:
            categories = list(report.GetAllCategories(kind,"Rectangular Plot","Setup1 : LastAdaptive",context))
            catalog[kind] = {category:list(report.GetAllQuantities(
                kind,"Rectangular Plot","Setup1 : LastAdaptive",context,category))
                for category in categories}
        except Exception as exc:
            result["warnings"].append(kind+": "+str(exc))
    result["catalog"] = catalog
    if CONFIG["loss"]:
        calc=design.GetModule("FieldsReporter")
        losses={}
        editor=design.SetActiveEditor("3D Modeler")
        sheets=set(editor.GetObjectsInGroup("Sheets"))
        solids=set(editor.GetObjectsInGroup("Solids"))
        surfaces=[n for n in ("TerminationResistor","FeedLine","Ground","Patch","UpperPatch",
                             "TerminationVia","Reflector","TerminationPad") if n in sheets or n in solids]
        volumes=[n for n in solids if n in ("FeedSubstrate","LowerSubstrate","UpperSubstrate")
                 or n.startswith("Support_")]
        for name in sorted(surfaces+volumes):
            try:
                calc.CalcStack("clear")
                volume=name in volumes
                calc.EnterQty("VolumeLossDensity" if volume else "SurfaceLossDensity")
                if volume:
                    calc.EnterVol(name)
                else:
                    calc.EnterSurf(name)
                calc.CalcOp("Integrate")
                intrinsics=["Freq:=",CONFIG["frequency"],"Phase:=","0deg"]
                register=os.path.join(CONFIG["output"],name+"_loss.reg")
                calc.CalculatorWrite(register,["Solution:=","Setup1 : LastAdaptive"],intrinsics)
                calc.ClcEval("Setup1 : LastAdaptive",intrinsics)
                raw=list(calc.GetTopEntryValue("Setup1 : LastAdaptive",intrinsics))
                values=[float(v) for v in raw]
                if (not values or any(math.isnan(v) or math.isinf(v) for v in values)
                        or max(values)-min(values)>max(1e-10,abs(values[0])*1e-8)):
                    raise RuntimeError("Integral did not return a constant scalar")
                losses[name]={"value_w":values[0],"evaluation_count":len(values),
                              "evaluation_min_w":min(values),"evaluation_max_w":max(values),
                              "register":register,"kind":"volume" if volume else "surface",
                              "note":"Repeated values are a single integrated scalar; never sum them."}
            except Exception as exc:
                result["warnings"].append(name+" loss integral: "+str(exc))
        result["loss_integrals_w"]=losses
        result["loss_sum_w"]=sum(v["value_w"] for v in losses.values())
        report.CreateReport("Audit_Powers","Antenna Parameters","Rectangular Plot",
                            "Setup1 : LastAdaptive",["Context:=","3D"],
                            ["Freq:=",[CONFIG["frequency"]]],
                            ["X Component:=","Freq","Y Component:=",[
                                "RadiationEfficiency","TotalEfficiency","IncidentPower",
                                "AcceptedPower","RadiatedPower"]])
        report.ExportToFile("Audit_Powers",os.path.join(CONFIG["output"],"powers.csv"),False)
    result["status"]="completed"
except Exception:
    result["status"]="failed"
    result["error"]=traceback.format_exc()
finally:
    with open(CONFIG["result"],"w") as handle:
        json.dump(result,handle,indent=2)
    if project:
        oDesktop.CloseProject(project.GetName())
'''


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("run")
    p.add_argument("--output",required=True)
    p.add_argument("--aedt-exe")
    p.add_argument("--loss",action="store_true")
    args=p.parse_args()
    try:
        root=Path(args.run).resolve()
        spec=json.loads((root/"design_spec.json").read_text(encoding="utf-8-sig"))
        project=root/(spec["name"]+".aedt")
        if project.with_suffix(".aedt.lock").exists():
            raise SpecError("Project is locked; do not inspect an open project")
        target=Path(args.output).resolve()
        if target.exists():
            raise SpecError("Use a new audit output directory")
        target.mkdir(parents=True)
        before=hashlib.sha256(project.read_bytes()).hexdigest()
        config=dict(project=str(project),design=spec["name"],frequency=str(spec["frequency_ghz"])+"GHz",
                    result=str(target/"quantities.json"),loss=args.loss,output=str(target))
        script=target/"read_in_aedt.py"
        script.write_text("import json\nCONFIG=json.loads("+repr(json.dumps(config,ensure_ascii=True))+")\n"+NATIVE,
                          encoding="utf-8")
        started=utc_now()
        with RunGuard(Path(__file__).resolve().parents[2]), (target/"process.log").open("wb") as log:
            rc=subprocess.run([str(locate_aedt(args.aedt_exe)),"-ng","-RunScriptAndExit",str(script)],
                              stdout=log,stderr=subprocess.STDOUT,cwd=str(target),timeout=300,
                              creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)).returncode
        after=hashlib.sha256(project.read_bytes()).hexdigest()
        native=json.loads((target/"quantities.json").read_text(encoding="utf-8-sig")) if (
            target/"quantities.json").is_file() else {}
        state=dict(aedt_return_code=rc,source_project_sha256_before=before,
                   source_project_sha256_after=after,source_unchanged=before==after,
                   started_utc=started,finished_utc=utc_now(),script_sha256=sha256(script),
                   native_status=native.get("status"),actual_project=native.get("actual_project"),
                   actual_design=native.get("actual_design"))
        (target/"audit_status.json").write_text(json.dumps(state,indent=2),encoding="utf-8")
        if (rc or before!=after or native.get("status")!="completed"
                or native.get("actual_project")!=spec["name"]
                or native.get("actual_design")!=spec["name"]):
            raise SpecError("Read-only audit did not complete successfully")
        print(str(target/"quantities.json"))
    except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
        p.exit(2,str(exc)+"\n")


if __name__=="__main__":
    main()
