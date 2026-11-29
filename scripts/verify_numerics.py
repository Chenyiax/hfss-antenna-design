#!/usr/bin/env python
"""Compare independently solved, identical antenna geometries at different numerical settings."""
import argparse
import hashlib
import json
import math
from pathlib import Path

from results import analyze
from specification import normalize, SpecError


def common_cp_samples(reference, check, suffix, center_frequency):
    by_frequency = {round(item["frequency_ghz"], 10): item for item in check}
    common = [(left, by_frequency[round(left["frequency_ghz"], 10)]) for left in reference
              if round(left["frequency_ghz"], 10) in by_frequency]
    if suffix == "target" and len(common) != 1:
        raise SpecError("Exact center CP field evidence must agree")
    if suffix == "band" and len(common) != len(reference):
        raise SpecError("Independent discrete band field frequencies differ")
    if suffix == "dense":
        required = [min(x["frequency_ghz"] for x in reference), center_frequency,
                    max(x["frequency_ghz"] for x in reference)]
        common_frequencies = [x["frequency_ghz"] for x, _ in common]
        if len(common) < 3 or any(not any(math.isclose(f, v, abs_tol=1e-9)
                                           for v in common_frequencies) for f in required):
            raise SpecError("Dense CP comparisons must share both band edges and center")
    return common


def load_evidence(directory):
    root = Path(directory).resolve()
    spec = normalize(json.loads((root / "design_spec.json").read_text(encoding="utf-8-sig")))
    state = json.loads((root / "aedt_status.json").read_text(encoding="utf-8-sig"))
    project = root / (spec["name"] + ".aedt")
    if (state.get("status") != "completed" or not state.get("solved")
            or not state.get("validation_passed") or not state.get("port_geometry_verified")
            or not project.is_file() or not project.stat().st_size
            or not project.with_suffix(".aedtresults").is_dir()):
        raise SpecError("Completed, validated project with solved data and verified port required: " + str(root))
    if spec["simulation"].get("screening_only"):
        raise SpecError("Numerical acceptance requires a full frequency sweep: " + str(root))
    manifest = json.loads((root/"manifest.json").read_text(encoding="utf-8-sig"))
    if manifest.get("status")!="completed" or manifest.get("aedt_return_code")!=0:
        raise SpecError("Successful native process completion evidence required: "+str(root))
    metrics = analyze(spec, root)
    if spec["topology"] == "stacked_cp":
        from stacked_cp_runtime import aperture_feed_intersections, hybrid_input_clearance
        feed_edges = state.get("feed_edges_mm")
        if not isinstance(feed_edges, dict) or not feed_edges.get("FeedLine"):
            raise SpecError("Offline CP geometry review requires native feed_edges_mm: "+str(root))
        try:
            apertures = aperture_feed_intersections(spec, feed_edges)
            clearance = (hybrid_input_clearance(spec, feed_edges)
                         if spec.get("feed_network") == "branchline" else None)
            apertures_pass = all(apertures.get(name, {}).get("full_rectangle", {}).get("verified") is True
                                 for name in ("SlotX", "SlotY"))
            clearance_pass = clearance is None or clearance.get("verified") is True
        except (RuntimeError, ValueError, KeyError, TypeError) as exc:
            raise SpecError("Offline CP geometry review has invalid native boundaries: "
                            +str(root)+": "+str(exc)) from exc
        metrics["offline_geometry_review"] = {
            "source": "aedt_status.json:feed_edges_mm",
            "aperture_feed_intersections": apertures,
            "hybrid_input_clearance": clearance,
            "verified": apertures_pass and clearance_pass,
        }
        if not metrics["offline_geometry_review"]["verified"]:
            raise SpecError("Offline CP geometry review failed (full aperture rectangles or hybrid input clearance): "
                            +str(root))
    if (metrics.get("target_evidence") != "exact_adaptive_complex_s11"
            or "native_vswr_db_at_target" not in metrics
            or metrics.get("discrete_targets_pass") is not True):
        raise SpecError("Exact matching, native VSWR and discrete target evidence required: " + str(root))
    for item in metrics["discrete_verification"]:
        sweep_db = item.get("sweep_s11_db")
        if sweep_db is None or abs(10 ** (sweep_db / 20) - 10 ** (item["s11_db"] / 20)) > .01:
            raise SpecError("Sweep and independent discrete reflection magnitudes disagree: " + str(root))
    sim = spec["simulation"]
    if sim.get("min_converged_passes", 1) < 2:
        raise SpecError("At least two consecutive adaptive passes required: " + str(root))
    files = (spec["name"] + ".aedt", "manifest.json",
             "design_spec.json", "aedt_status.json", "matching_target.csv",
             "vswr_db_target.csv", "s11.csv", "matching_discrete.csv", "convergence.txt",
             "realized_gain.csv", "efficiency.csv",
             "E_Plane_Phi90.csv", "H_Plane_Phi0.csv")
    if spec["topology"] == "aperture_patch":
        files += ("polarization_ludwig3.csv",)
    if spec["topology"] == "stacked_cp":
        files += tuple("cp_" + part + suffix + ".csv"
                       for part in ("", "back_", "efficiency_")
                       for suffix in ("target", "band", "dense"))
        files += ("cp_pattern.csv", "matching_dense.csv", "vswr_db_dense.csv")
    files = set(files)
    files.update(path.name for path in root.glob("*.csv"))
    files.update(name for name in ("build_in_aedt.py", "evidence_manifest.json")
                 if (root / name).is_file())
    hashes = {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
              for name in sorted(files)}
    return root, spec, state, metrics, hashes


def compare(reference, check, gamma_limit=.02, gain_limit_db=.2, edge_limit_db=.5, ar_limit_db=.2):
    for value in (gamma_limit, gain_limit_db, edge_limit_db, ar_limit_db):
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise SpecError("Comparison limits must be finite and positive")
    aroot, a, ast, am, ah = load_evidence(reference)
    broot, b, bst, bm, bh = load_evidence(check)
    if aroot == broot:
        raise SpecError("Use two independent solution directories")
    run_ids = (ast.get("run_id"), bst.get("run_id"))
    if any(not isinstance(run_id, str) or not run_id.strip() for run_id in run_ids):
        raise SpecError("Independent numerical solutions require nonempty run_id values")
    if run_ids[0] == run_ids[1]:
        raise SpecError("Independent numerical solutions must have different run_id values")
    for key in ("topology", "frequency_ghz", "impedance_ohm", "substrate", "metal",
                "dimensions_mm", "band_ghz", "targets", "layers", "mirror_x", "limits",
                "feed_network", "isolation_ohm", "back_supports", "aperture_layout", "diagnostic_two_port",
                "stub_termination", "branch_transformer"):
        if a.get(key) != b.get(key):
            raise SpecError("Numerical comparison must hold physical specifications fixed: " + key)
    if ast.get("far_field_setups") != bst.get("far_field_setups"):
        raise SpecError("Far-field sampling differs")
    if len(ast.get("port_bounds_mm", [])) != 6 or len(bst.get("port_bounds_mm", [])) != 6:
        raise SpecError("Missing evaluated physical port bounds")
    if any(not math.isclose(x, y, abs_tol=1e-8, rel_tol=1e-9)
           for x, y in zip(ast["port_bounds_mm"], bst["port_bounds_mm"])):
        raise SpecError("Evaluated port geometry differs")
    sa, sb = a["simulation"], b["simulation"]
    changes = {key: {"reference": sa.get(key), "check": sb.get(key)}
               for key in set(sa) | set(sb) if sa.get(key) != sb.get(key)}
    refined = [key for key in ("surface_mesh_mm", "port_mesh_mm")
               if key in sa and key in sb and sb[key] < sa[key]]
    enlarged = sb["air_margin_lambda"] > sa["air_margin_lambda"]
    if not refined and not enlarged:
        raise SpecError("Check must refine a mesh constraint or enlarge the air domain")
    if (sb["max_delta_s"] > sa["max_delta_s"]
            or sb.get("min_converged_passes", 1) < sa.get("min_converged_passes", 1)
            or sb["sweep_points"] < sa["sweep_points"]
            or sb["air_margin_lambda"] < sa["air_margin_lambda"]
            or any(sb.get(key, math.inf) > sa[key]
                   for key in ("surface_mesh_mm", "port_mesh_mm") if key in sa)):
        raise SpecError("Check may not loosen numerical accuracy settings")
    ga = complex(am["matching_at_target"]["s_real"], am["matching_at_target"]["s_imag"])
    gb = complex(bm["matching_at_target"]["s_real"], bm["matching_at_target"]["s_imag"])
    edge_changes = []
    da = am["discrete_verification"]
    db = bm["discrete_verification"]
    if len(da) != len(db):
        raise SpecError("Discrete verification frequencies differ")
    required_edges = [min(item["frequency_ghz"] for item in da),
                      max(item["frequency_ghz"] for item in da)]
    for left, right in zip(da, db):
        if not math.isclose(left["frequency_ghz"], right["frequency_ghz"], abs_tol=1e-9):
            raise SpecError("Discrete verification frequencies differ")
        # Compare dB at the band edges; near a deep center null use complex Gamma.
        if any(math.isclose(left["frequency_ghz"], edge, abs_tol=1e-9)
               for edge in required_edges):
            edge_changes.append({"frequency_ghz": left["frequency_ghz"],
                                 "difference_db": right["s11_db"] - left["s11_db"]})
    if len(edge_changes) != 2:
        raise SpecError("Two independent verification band edges are required")
    delta_gamma = abs(gb - ga)
    delta_gain = bm["broadside_realized_gain_dbi"] - am["broadside_realized_gain_dbi"]
    stable = (delta_gamma <= gamma_limit and abs(delta_gain) <= gain_limit_db
              and all(abs(item["difference_db"]) <= edge_limit_db for item in edge_changes))
    cp_changes = []
    if a["topology"] == "stacked_cp":
        for suffix in ("target", "band", "dense"):
            ca = am["circular_polarization"][suffix]
            cb = bm["circular_polarization"][suffix]
            common = common_cp_samples(ca, cb, suffix, a["frequency_ghz"])
            for left, right in common:
                dg = right["rhcp"]-left["rhcp"]
                dar = right["axial_db"]-left["axial_db"]
                cp_changes.append({"dataset": suffix, "frequency_ghz": left["frequency_ghz"],
                                   "rhcp_gain_db": dg, "axial_ratio_db": dar})
                stable &= abs(dg) <= gain_limit_db and abs(dar) <= ar_limit_db
    targets = all(m.get("acceptance") == "passed_sampled_model"
                  and m.get("convergence") == "converged" for m in (am, bm))
    return {
        "schema_version": 1,
        "status": "passed" if targets and stable else "failed",
        "scope": "Nominal simulated model; sampled sweep plus independent discrete band edges.",
        "reference": str(aroot), "check": str(broot),
        "geometry_held_fixed": True, "physical_port_held_fixed": True,
        "refined_mesh_constraints": refined, "air_domain_enlarged": enlarged,
        "simulation_changes": changes, "both_target_sets_pass": targets,
        "numerical_stability_pass": stable,
        "limits": {"complex_s11_absolute": gamma_limit, "broadside_gain_db": gain_limit_db,
                   "band_edge_s11_db": edge_limit_db, "axial_ratio_db": ar_limit_db},
        "differences": {"complex_s11_absolute": delta_gamma,
                        "broadside_gain_db": delta_gain, "band_edges": edge_changes,
                        "circular_polarization": cp_changes},
        "metrics": {"reference": am, "check": bm},
        "evidence_sha256": {"reference": ah, "check": bh},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference")
    parser.add_argument("check")
    parser.add_argument("--output", required=True)
    parser.add_argument("--gamma-limit", type=float, default=.02)
    parser.add_argument("--gain-limit-db", type=float, default=.2)
    parser.add_argument("--edge-limit-db", type=float, default=.5)
    parser.add_argument("--ar-limit-db", type=float, default=.2)
    args = parser.parse_args()
    try:
        for value in (args.gamma_limit, args.gain_limit_db, args.edge_limit_db, args.ar_limit_db):
            if not math.isfinite(value) or value <= 0:
                raise SpecError("Comparison limits must be finite and positive")
        output = Path(args.output).resolve()
        if output.exists():
            raise SpecError("Verification output already exists")
        result = compare(args.reference, args.check, args.gamma_limit,
                         args.gain_limit_db, args.edge_limit_db, args.ar_limit_db)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({key: result[key] for key in ("status", "differences", "limits")}, indent=2))
        return 0 if result["status"] == "passed" else 1
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(2, str(exc) + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
