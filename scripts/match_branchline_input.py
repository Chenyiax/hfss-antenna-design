#!/usr/bin/env python
"""Propose a physical microstrip input match from a verified complex HFSS load."""
import argparse
import cmath
import json
import math
from pathlib import Path

from specification import normalize, microstrip_width, SpecError
from tune_cp import evidence


def line(width, er, h, f):
    u = width/h
    ee = (er+1)/2+(er-1)/2/math.sqrt(1+12/u)
    if u < 1:
        ee += .04*(1-u)**2
    z = (60/math.sqrt(ee)*math.log(8/u+u/4) if u <= 1 else
         120*math.pi/(math.sqrt(ee)*(u+1.393+.667*math.log(u+1.444))))
    beta = 2*math.pi*f*math.sqrt(ee)/299.792458
    return z, beta


def remove_line(zin, zc, beta, length):
    t = math.tan(beta*length)
    return zc*(zin-1j*zc*t)/(zc-1j*zin*t)


def transform_load(load, zc, beta, length):
    t = math.tan(beta*length)
    return zc*(load+1j*zc*t)/(zc+1j*load*t)


def synthesize(load, reference, er, h, f):
    r, x = load.real, load.imag
    if r <= 0 or abs(r-reference) < 1e-8:
        raise SpecError("This single-section synthesis is singular; use measured sensitivities or another network")
    if abs(x) < 1e-8:
        zc = math.sqrt(reference*r)
        width = microstrip_width(zc, er, h)
        return width, math.pi/(2*line(width,er,h,f)[1])
    square = reference*(r+x*x/(r-reference))
    if square <= 0:
        raise SpecError("This load cannot be matched by one uniform lossless microstrip section")
    zc = math.sqrt(square)
    width = microstrip_width(zc, er, h)
    theta = math.atan(zc*(reference-r)/(reference*x)) % math.pi
    return width, theta/line(width,er,h,f)[1]


def propose(directory, width_step=1.5, length_step=3):
    root, spec, metrics = evidence(directory)
    if spec.get("feed_network") != "branchline":
        raise SpecError("This helper applies to the physical branchline input")
    d = spec["dimensions_mm"]
    material = spec["layers"]["feed"]
    er,h,f = material["epsilon_r"],material["thickness_mm"],spec["frequency_ghz"]
    match = metrics["matching_at_target"]
    zin = complex(match["resistance_ohm"],match["reactance_ohm"])
    available = d["board_length"]/2-d["hybrid_y"]-d["hybrid_height"]
    z50,b50 = line(d["feed_width"],er,h,f)
    load = remove_line(zin,z50,b50,available-d["hybrid_input_length"])
    if d["hybrid_input_length"]:
        zold,bold = line(d["hybrid_input_width"],er,h,f)
        load = remove_line(load,zold,bold,d["hybrid_input_length"])
    width,length = synthesize(load,spec["impedance_ohm"],er,h,f)
    candidate = json.loads(json.dumps(spec))
    candidate["name"] = (spec["name"][:55]+"Matched")
    cd = candidate["dimensions_mm"]
    for key, desired, bound in (("hybrid_input_width",width,width_step),
                                ("hybrid_input_length",length,length_step)):
        old = d[key]
        cd[key] = old+max(-bound,min(bound,desired-old))
    candidate = normalize(candidate)
    znew,bnew = line(cd["hybrid_input_width"],er,h,f)
    predicted = transform_load(load,znew,bnew,cd["hybrid_input_length"])
    gamma = (predicted-spec["impedance_ohm"])/(predicted+spec["impedance_ohm"])
    return dict(status="circuit_proposal_only", source=str(root),
                deembedded_coupler_load_ohm=dict(real=load.real,imag=load.imag),
                unconstrained_width_mm=width,unconstrained_length_mm=length,
                step_limits_mm=dict(width=width_step,length=length_step),
                predicted_section_input_ohm=dict(real=predicted.real,imag=predicted.imag),
                predicted_s11_db=20*math.log10(max(abs(gamma),1e-15)),
                candidate_spec=candidate,
                warning="Quasi-static, lossless transmission-line prediction only. "
                        "Port impedance/reference plane remain unchanged. "
                        "Bends, discontinuities and loss require a new physical HFSS solution.")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("run")
    p.add_argument("--output",required=True)
    p.add_argument("--max-width-step-mm",type=float,default=1.5)
    p.add_argument("--max-length-step-mm",type=float,default=3)
    args=p.parse_args()
    try:
        for value in (args.max_width_step_mm,args.max_length_step_mm):
            if not math.isfinite(value) or value<=0:
                raise SpecError("Step bounds must be positive and finite")
        output=Path(args.output).resolve()
        if output.exists():
            raise SpecError("Use a new proposal output")
        result=propose(args.run,args.max_width_step_mm,args.max_length_step_mm)
        output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        output.with_name(output.stem+"_spec.json").write_text(
            json.dumps(result["candidate_spec"],ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        print(json.dumps({k:v for k,v in result.items() if k!="candidate_spec"},indent=2))
    except (OSError,ValueError,KeyError) as exc:
        p.exit(2,str(exc)+"\n")


if __name__=="__main__":
    main()
