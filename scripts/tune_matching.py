#!/usr/bin/env python
"""Propose a bounded geometry step from three actual HFSS complex-S11 solutions."""
import argparse
import copy
import json
import math
from pathlib import Path

from results import target_matching, convergence_evidence
from specification import normalize, SpecError


def load_run(directory):
    path = Path(directory).resolve()
    spec = normalize(json.loads((path / "design_spec.json").read_text(encoding="utf-8-sig")))
    state = json.loads((path / "aedt_status.json").read_text(encoding="utf-8-sig"))
    if (not state.get("solved") or state.get("status") != "completed"
            or not state.get("port_geometry_verified")):
        raise SpecError("Sensitivity evidence needs a completed solution with verified port geometry: " + str(path))
    if convergence_evidence(spec, path)["convergence"] != "converged":
        raise SpecError("Sensitivity evidence must be adaptively converged: " + str(path))
    matching = target_matching(spec, path / "matching_target.csv")
    return spec, complex(matching["s_real"], matching["s_imag"])


def propose(base, first, second, max_step_mm=1.0):
    spec, gamma = load_run(base)
    columns = []
    names = []
    derivatives = {}
    for directory in (first, second):
        other, response = load_run(directory)
        for key in ("topology", "frequency_ghz", "impedance_ohm", "substrate", "metal", "band_ghz"):
            if other.get(key) != spec.get(key):
                raise SpecError("Sensitivity runs must share " + key)
        for key in ("surface_mesh_mm", "port_mesh_mm", "air_margin_lambda", "linear_solver",
                    "max_delta_s", "min_converged_passes", "percent_refinement"):
            if other["simulation"].get(key) != spec["simulation"].get(key):
                raise SpecError("Sensitivity runs must share simulation." + key)
        changed = [key for key, value in spec["dimensions_mm"].items()
                   if not math.isclose(value, other["dimensions_mm"][key], abs_tol=1e-9)]
        if len(changed) != 1:
            raise SpecError("Each sensitivity run must change exactly one geometric dimension")
        key = changed[0]
        if key in names or key in ("board_length", "board_width", "feed_sub_h", "patch_sub_h", "feed_width"):
            raise SpecError("Use two distinct tuning dimensions with the port and stack held fixed")
        step = other["dimensions_mm"][key] - spec["dimensions_mm"][key]
        derivative = (response - gamma) / step
        names.append(key)
        columns.append(derivative)
        derivatives[key] = {"real_per_mm": derivative.real, "imag_per_mm": derivative.imag,
                            "perturbation_mm": step, "run": str(Path(directory).resolve())}
    a, b = columns
    determinant = a.real * b.imag - b.real * a.imag
    if abs(determinant) < 1e-4 * max(abs(a) * abs(b), 1e-12):
        raise SpecError("Sensitivity matrix is singular; choose a different parameter pair")
    x = (-gamma.real * b.imag + b.real * gamma.imag) / determinant
    y = (-a.real * gamma.imag + gamma.real * a.imag) / determinant
    scale = min(1.0, max_step_mm / max(abs(x), abs(y), 1e-12))
    steps = [x * scale, y * scale]
    candidate = copy.deepcopy(spec)
    candidate["name"] = "ApertureTuned"
    for key, step in zip(names, steps):
        candidate["dimensions_mm"][key] += step
    predicted = gamma + sum((d * step for d, step in zip(columns, steps)), 0j)
    evidence = {"base": str(Path(base).resolve()), "derivatives": derivatives,
                "step_mm": dict(zip(names, steps)), "trust_radius_mm": max_step_mm,
                "linear_prediction_gamma": [predicted.real, predicted.imag],
                "status": "proposal_only_requires_new_full_wave_solution"}
    candidate["assumptions"].append(
        "Local complex-S11 sensitivity step; predicted matching is not acceptance evidence.")
    return normalize(candidate), evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("perturbation_one")
    parser.add_argument("perturbation_two")
    parser.add_argument("--max-step-mm", type=float, default=1)
    parser.add_argument("--output", required=True, help="New JSON specification; never overwrites")
    args = parser.parse_args()
    if not math.isfinite(args.max_step_mm) or not 0 < args.max_step_mm <= 10:
        parser.error("--max-step-mm must be in (0, 10]")
    path = Path(args.output).resolve()
    if path.exists() or path.with_suffix(".proposal.json").exists():
        parser.error("Proposal output already exists")
    try:
        spec, evidence = propose(args.base, args.perturbation_one, args.perturbation_two, args.max_step_mm)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        path.with_suffix(".proposal.json").write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(evidence, ensure_ascii=True, indent=2))
    except (OSError, ValueError) as exc:
        parser.exit(2, str(exc) + "\n")


if __name__ == "__main__":
    main()
