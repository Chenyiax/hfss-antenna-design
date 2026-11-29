#!/usr/bin/env python
"""Fit a bounded local antenna-load step from actual two-port perturbations."""
import argparse
import json
import math
from pathlib import Path
from specification import normalize, SpecError
from results import analyze
from tune_cp import linear_solve


def load(directory):
    root = Path(directory).resolve()
    s = normalize(json.loads((root/"design_spec.json").read_text(encoding="utf-8-sig")))
    state = json.loads((root/"aedt_status.json").read_text(encoding="utf-8-sig"))
    m = analyze(s, root)
    if (not s.get("diagnostic_two_port") or state.get("status") != "completed"
            or not state.get("solved") or not state.get("port2_geometry_verified")
            or not state.get("physical_geometry_verified") or not state.get("validation_passed")
            or state.get("external_port_count") != 2
            or not m.get("provenance", {}).get("identity_verified") or m.get("convergence") != "converged"):
        raise SpecError("Completed and physically verified converged two-port evidence required")
    return root, s, m


def vector(metrics):
    sm = {k: complex(v["real"], v["imag"]) for k,v in metrics["two_port"].items()}
    reflection = (sm["s11"]+sm["s22"])/2
    coupling = (sm["s12"]+sm["s21"])/2
    # Minimizes reflected plus coupled power; not a claim about final AR or gain.
    return [reflection.real, reflection.imag, coupling.real, coupling.imag]


def proposal(base, probes, trust=1):
    root, s, m = load(base)
    r = vector(m)
    columns, parameters = [], []
    for directory in probes:
        proot, ps, pm = load(directory)
        for key in ("layers", "metal", "simulation", "targets", "mirror_x", "feed_network",
                    "back_supports", "aperture_layout", "frequency_ghz", "band_ghz", "impedance_ohm",
                    "stub_termination", "branch_transformer"):
            if ps[key] != s[key]:
                raise SpecError("Diagnostic sensitivities must hold "+key+" fixed")
        changed = [k for k,v in s["dimensions_mm"].items() if ps["dimensions_mm"][k] != v]
        if len(changed) != 1:
            raise SpecError("Each probe must change one physical dimension")
        key = changed[0]
        if key in [p["dimension"] for p in parameters]:
            raise SpecError("Use distinct perturbation dimensions")
        parameters.append(dict(dimension=key, step_mm=ps["dimensions_mm"][key]-s["dimensions_mm"][key],
                               evidence=str(proot)))
        columns.append([y-x for x,y in zip(r,vector(pm))])
    n=len(columns)
    a=[[sum(x*y for x,y in zip(columns[i],columns[j]))+(.00001 if i==j else 0)
        for j in range(n)] for i in range(n)]
    dx=linear_solve(a,[-sum(x*y for x,y in zip(col,r)) for col in columns])
    bound=max(1,max(abs(x) for x in dx)/trust)
    dx=[x/bound for x in dx]
    for factor in (1,.5,.25,.125):
        candidate=json.loads(json.dumps(s))
        for p,x in zip(parameters,dx):
            candidate["dimensions_mm"][p["dimension"]]+=factor*x*p["step_mm"]
        try:
            candidate=normalize(candidate)
            break
        except SpecError:
            continue
    else:
        raise SpecError("No physically valid candidate within bounded step")
    pred=[r[i]+factor*sum(columns[j][i]*dx[j] for j in range(n)) for i in range(len(r))]
    return dict(status="proposal_only", base=str(root), parameters=parameters,
                scaled_steps=[factor*x for x in dx], base_objective=sum(x*x for x in r),
                predicted_objective=sum(x*x for x in pred), candidate_spec=candidate,
                warning="Two-port load characterization and local prediction only; single-port system must be solved separately.")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("base")
    p.add_argument("probes",nargs="+")
    p.add_argument("--trust",type=float,default=1)
    p.add_argument("--output",required=True)
    args=p.parse_args()
    try:
        if not math.isfinite(args.trust) or not 0<args.trust<=2:
            raise SpecError("trust must be in (0,2]")
        target=Path(args.output)
        if target.exists():
            raise SpecError("Proposal output exists")
        result=proposal(args.base,args.probes,args.trust)
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        target.with_name(target.stem+"_spec.json").write_text(
            json.dumps(result["candidate_spec"],ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        print(str(target))
    except (OSError,ValueError,KeyError) as exc:
        p.exit(2,str(exc)+"\n")


if __name__=="__main__":
    main()
