#!/usr/bin/env python
"""Infer a feed imbalance from separately excited, actual HFSS antenna fields."""
import argparse
import cmath
import json
import math
from pathlib import Path

from cp_results import scalar_table
from run_evidence import check_evidence
from specification import SpecError


def load(root):
    root = Path(root).resolve()
    provenance = check_evidence(root)
    if not provenance["identity_verified"]:
        raise SpecError("Use sealed, identified full-wave evidence")
    spec = json.loads((root/"design_spec.json").read_text(encoding="utf-8-sig"))
    state = json.loads((root/"aedt_status.json").read_text(encoding="utf-8-sig"))
    if not all(state.get(k) is True for k in (
            "solved", "validation_passed", "physical_geometry_verified", "port_geometry_verified")):
        raise SpecError("Use solved and physically validated evidence")
    return root, spec, state


def field(path):
    table = scalar_table(path, dict(et_re="re(rETheta)", et_im="im(rETheta)",
                                    ep_re="re(rEPhi)", ep_im="im(rEPhi)"))
    if len(table) != 1:
        raise SpecError("One exact basis frequency required")
    f, v = next(iter(table.items()))
    return f, (complex(v["et_re"], v["et_im"]), complex(v["ep_re"], v["ep_im"]))


def solve2(a, b, y):
    det = a[0]*b[1]-a[1]*b[0]
    if abs(det) < 1e-10*(abs(a[0]*b[1])+abs(a[1]*b[0])):
        raise SpecError("Radiated basis is nearly singular")
    return ((y[0]*b[1]-y[1]*b[0])/det, (a[0]*y[1]-a[1]*y[0])/det)


def describe(waves):
    a, b = waves
    ratio = b/a
    return dict(port1=dict(real=a.real, imag=a.imag),
                port2=dict(real=b.real, imag=b.imag),
                port2_over_port1=dict(real=ratio.real, imag=ratio.imag),
                amplitude_ratio=abs(ratio), amplitude_ratio_db=20*math.log10(abs(ratio)),
                relative_phase_deg=math.degrees(cmath.phase(ratio)),
                incident_wave_norm=sum(abs(w)**2 for w in waves))


def diagnose(diagnostic, system=None):
    root, spec, state = load(diagnostic)
    if not spec.get("diagnostic_two_port") or not state.get("diagnostic_basis_sources"):
        raise SpecError("Separate two-port field basis required")
    f1, a = field(root/"diagnostic_port1_fields.csv")
    f2, b = field(root/"diagnostic_port2_fields.csv")
    if abs(f1-f2) > 1e-10 or abs(f1-spec["frequency_ghz"]) > 1e-10:
        raise SpecError("Basis frequencies differ")
    # This example's final physical feed is mirrored in X; transform its
    # broadside vector to the unmirrored diagnostic coordinate geometry.
    desired = solve2(a, b, (1, 1j))
    norm = math.sqrt(sum(abs(w)**2 for w in desired))
    desired = tuple(w/norm for w in desired)
    result = dict(status="diagnostic_prediction_only", frequency_ghz=f1,
                  basis=str(root), intended_final_mirror_x=True,
                  desired_incoming_waves=describe(desired),
                  warning="A basis fit is not the solution of the final physical feed, "
                          "and cannot establish antenna performance.")
    if system:
        sroot, ss, _ = load(system)
        for k in ("frequency_ghz", "layers", "metal", "aperture_layout", "stub_termination",
                  "branch_transformer", "impedance_ohm"):
            if ss[k] != spec[k]:
                raise SpecError("Physical antenna basis differs: " + k)
        for k in ("lower_side", "upper_side", "lower_gap", "upper_gap", "lower_cut", "upper_cut",
                  "reflector_gap", "slot_length", "slot_width", "slot_displacement", "feed_offset",
                  "stub_length", "branch_transformer_width", "branch_transformer_length"):
            if ss["dimensions_mm"][k] != spec["dimensions_mm"][k]:
                raise SpecError("Antenna geometry differs: " + k)
        fs, e = field(sroot/"cp_target.csv")
        if abs(fs-f1)>1e-10:
            raise SpecError("System frequency differs")
        if ss["mirror_x"]:
            e = (-e[0], e[1])
        actual = solve2(a, b, e)
        result["system"] = str(sroot)
        result["inferred_incoming_waves"] = describe(actual)
        correction = (desired[1]/desired[0])/(actual[1]/actual[0])
        result["port2_relative_correction"] = dict(
            amplitude_db=20*math.log10(abs(correction)),
            phase_deg=math.degrees(cmath.phase(correction)))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("diagnostic")
    parser.add_argument("--system")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        output = Path(args.output).resolve()
        if output.exists():
            raise SpecError("Preserve prior diagnosis; use a new output")
        result = diagnose(args.diagnostic, args.system)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
        print(json.dumps(result, ensure_ascii=True, indent=2))
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(2, str(exc)+"\n")


if __name__ == "__main__":
    main()
