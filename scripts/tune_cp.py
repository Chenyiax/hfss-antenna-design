#!/usr/bin/env python
"""Bounded local proposal from real CP solutions and single-parameter perturbations."""
import argparse
import json
import math
from pathlib import Path
from results import analyze
from specification import normalize, SpecError


def evidence(directory):
    root = Path(directory).resolve()
    s = normalize(json.loads((root/"design_spec.json").read_text(encoding="utf-8-sig")))
    status = json.loads((root/"aedt_status.json").read_text(encoding="utf-8-sig"))
    m = analyze(s, root)
    if (s["topology"] != "stacked_cp" or status.get("status") != "completed"
            or not status.get("solved") or not status.get("port_geometry_verified")
            or not status.get("physical_geometry_verified") or not status.get("validation_passed")
            or status.get("external_port_count") != 1
            or not m.get("provenance", {}).get("identity_verified")
            or m.get("convergence") != "converged"):
        raise SpecError("Proposal requires completed, physically verified, converged CP evidence")
    return root, s, m


def residual(spec, metrics):
    target = spec["targets"]
    g = metrics["matching_at_target"]
    result = [g["s_real"]/.05, g["s_imag"]/.05]
    fields = metrics["circular_polarization"]
    samples = fields.get("band", fields["target"])
    for sample in samples:
        et = complex(sample["et_re"], sample["et_im"])
        ep = complex(sample["ep_re"], sample["ep_im"])
        power = abs(et)**2+abs(ep)**2
        cross = et*ep.conjugate()
        # Normalized Stokes residuals: smooth through linear polarization,
        # and include the intended RHCP sense rather than axial ratio alone.
        result += [(abs(et)**2-abs(ep)**2)/power/.15,
                   2*cross.real/power/.15, (1-2*cross.imag/power)/.3]
        is_center = abs(sample["frequency_ghz"]-spec["frequency_ghz"]) < 1e-9
        gain = target.get("rhcp_gain_dbi" if is_center else "band_rhcp_gain_dbi")
        efficiency = target.get("radiation_efficiency_min" if is_center else "band_radiation_efficiency_min")
        if gain is not None:
            result.append(min(0, sample["rhcp"]-gain)/.5)
        if efficiency is not None:
            result.append(min(0, sample["rad_eff"]-efficiency)/.05)
    return result


def linear_solve(matrix, rhs):
    a = [list(row)+[value] for row, value in zip(matrix, rhs)]
    for k in range(len(a)):
        pivot = max(range(k, len(a)), key=lambda i: abs(a[i][k]))
        a[k], a[pivot] = a[pivot], a[k]
        if abs(a[k][k]) < 1e-14:
            raise SpecError("Insufficient independent parameter sensitivities")
        scale = a[k][k]
        a[k] = [v/scale for v in a[k]]
        for i in range(len(a)):
            if i != k:
                factor = a[i][k]
                a[i] = [x-factor*y for x, y in zip(a[i], a[k])]
    return [row[-1] for row in a]


def propose(base_dir, perturbation_dirs, trust=1):
    root, spec, metrics = evidence(base_dir)
    r = residual(spec, metrics)
    columns, parameters = [], []
    for path in perturbation_dirs:
        proot, ps, pm = evidence(path)
        for key in ("layers", "metal", "simulation", "targets", "mirror_x", "impedance_ohm", "frequency_ghz", "band_ghz",
                    "feed_network", "isolation_ohm", "back_supports", "aperture_layout", "diagnostic_two_port",
                    "stub_termination", "branch_transformer"):
            if ps[key] != spec[key]:
                raise SpecError("Sensitivity experiments must hold " + key + " fixed")
        changed = [k for k, v in spec["dimensions_mm"].items() if ps["dimensions_mm"][k] != v]
        if len(changed) != 1:
            raise SpecError("Each perturbation must change exactly one dimension")
        key = changed[0]
        if key in [v["parameter"] for v in parameters]:
            raise SpecError("Use one independent perturbation per parameter")
        step = ps["dimensions_mm"][key]-spec["dimensions_mm"][key]
        pr = residual(ps, pm)
        if len(pr) != len(r):
            raise SpecError("Sensitivity frequency grids differ")
        columns.append([y-x for x, y in zip(r, pr)])
        parameters.append(dict(parameter=key, probe_step_mm=step, evidence=str(proot)))
    n = len(columns)
    if not n:
        raise SpecError("At least one perturbation is required")
    matrix = [[sum(x*y for x, y in zip(columns[i], columns[j]))+(.02 if i == j else 0)
               for j in range(n)] for i in range(n)]
    rhs = [-sum(x*y for x, y in zip(col, r)) for col in columns]
    dx = linear_solve(matrix, rhs)
    bound = max(1, max(abs(x) for x in dx)/trust)
    dx = [x/bound for x in dx]
    candidate = None
    for alpha in (1, .5, .25, .125):
        raw = json.loads(json.dumps(spec))
        for p, x in zip(parameters, dx):
            raw["dimensions_mm"][p["parameter"]] += alpha*x*p["probe_step_mm"]
        try:
            candidate = normalize(raw)
            break
        except SpecError:
            continue
    if candidate is None:
        raise SpecError("Proposed geometry violates physical constraints even after step reduction")
    predicted = [r[i]+alpha*sum(columns[j][i]*dx[j] for j in range(n)) for i in range(len(r))]
    return dict(status="proposal_only", base=str(root), sensitivity=parameters,
                scaled_steps=[alpha*x for x in dx],
                base_residual_squared=sum(x*x for x in r),
                predicted_residual_squared=sum(x*x for x in predicted),
                warning="Local linear prediction only; candidate requires a new full-wave solution.",
                candidate_spec=candidate)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("base")
    p.add_argument("perturbations", nargs="+")
    p.add_argument("--trust", type=float, default=1)
    p.add_argument("--output", required=True)
    args = p.parse_args()
    try:
        if not math.isfinite(args.trust) or not 0 < args.trust <= 2:
            raise SpecError("trust must be in (0, 2]")
        target = Path(args.output)
        if target.exists():
            raise SpecError("Output already exists")
        result = propose(args.base, args.perturbations, args.trust)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
        target.with_name(target.stem+"_spec.json").write_text(
            json.dumps(result["candidate_spec"], ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
        print(str(target))
    except (OSError, ValueError, KeyError) as exc:
        p.exit(2, str(exc)+"\n")


if __name__ == "__main__":
    main()
