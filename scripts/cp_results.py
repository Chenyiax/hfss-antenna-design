"""Independent circular-polarization checks on actual HFSS complex fields."""
import json
import math
import re
from pathlib import Path
from results import read_csv, frequency_column, target_matching, convergence_evidence


def scalar_table(path, expressions, angles=None):
    """Read every sample, optionally requiring explicit global angles in the CSV."""
    rows = read_csv(path)
    fi, scale = frequency_column(rows)
    indices = {}
    for label, expression in expressions.items():
        found = [i for i, h in enumerate(rows[0])
                 if re.fullmatch(re.escape(expression) + r"\s*(?:\[[^\]]*\])?", h, re.I)]
        if len(found) != 1:
            raise ValueError("%s lacks a unique %s" % (path.name, expression))
        indices[label] = found[0]
    angle_indices = {}
    for label, expected in (angles or {}).items():
        found = [i for i, h in enumerate(rows[0])
                 if re.fullmatch(re.escape(label) + r"\s*\[deg\]", h, re.I)]
        if len(found) != 1:
            raise ValueError("%s needs one explicit %s [deg] column" % (path.name, label))
        angle_indices[label] = (found[0], expected)
    table = {}
    for row in rows[1:]:
        if not row or not any(x.strip() for x in row):
            continue
        try:
            f = float(row[fi])*scale
            values = {k: float(row[i]) for k, i in indices.items()}
            for label, (i, expected) in angle_indices.items():
                angle = float(row[i])
                if not math.isfinite(angle) or abs(angle-expected) > 1e-8:
                    raise ValueError("Wrong " + label)
        except (ValueError, IndexError) as exc:
            raise ValueError("Malformed or wrong-angle CP evidence in " + path.name) from exc
        if not math.isfinite(f) or not all(math.isfinite(v) for v in values.values()) or f in table:
            raise ValueError("Duplicate/nonfinite CP evidence in " + path.name)
        table[f] = values
    if not table:
        raise ValueError("Empty CP evidence in " + path.name)
    return table


def require_grid(table, expected, name):
    actual = sorted(table)
    if len(actual) != len(expected) or any(abs(x-y) > 1e-8 for x, y in zip(actual, expected)):
        raise ValueError(name + " omits required distinct frequencies or uses a different grid")


def matching_table(spec, path, expected):
    """Reuse the common complex S11/Z/VSWR checks after validating the whole grid."""
    table = scalar_table(path, dict(s_real="re(S(Port1,Port1))", s_imag="im(S(Port1,Port1))",
                                   resistance="re(Z(Port1,Port1))", reactance="im(Z(Port1,Port1))",
                                   vswr="VSWR(Port1)"))
    require_grid(table, expected, path.name)
    return {f: target_matching(dict(spec, frequency_ghz=f), path) for f in sorted(table)}


def check_matching_limits(spec, f, match, native_db=None):
    """Apply each explicit limit independently, without using consistency tolerances as margins."""
    targets = spec["targets"]
    linear = (1+match["reflection_magnitude"])/(1-match["reflection_magnitude"])
    db = 20*math.log10(linear)
    if native_db is not None and abs(db-native_db) > 1e-5:
        raise ValueError("Native VSWR disagrees with exact complex S11")
    tests = {}
    if abs(f-spec["frequency_ghz"]) <= 1e-8:
        tests["s11_at_target_pass"] = match["s11_db"] <= targets["s11_db"]
        if "vswr_max" in targets:
            tests["vswr_target_pass"] = max(linear, match["vswr_linear"]) < targets["vswr_max"]
        if "vswr_db_max" in targets:
            tests["vswr_db_target_pass"] = max(db, native_db if native_db is not None else db) < targets["vswr_db_max"]
    if "match_band_ghz" in targets:
        a, b = targets["match_band_ghz"]
        if a-1e-9 <= f <= b+1e-9:
            tests["match_band_pass"] = match["s11_db"] <= targets["match_band_s11_db"]
            if "band_vswr_db_max" in targets:
                tests["band_vswr_db_pass"] = max(db, native_db if native_db is not None else db) < targets["band_vswr_db_max"]
    return tests


def field_polarization(et, ep):
    # |E| extrema of Re(E*exp(jwt)); independent of coordinate rotations.
    power = abs(et)**2 + abs(ep)**2
    discriminant = math.sqrt(max(0, (abs(et)**2-abs(ep)**2)**2 + 4*(et*ep.conjugate()).real**2))
    major2, minor2 = (power+discriminant)/2, (power-discriminant)/2
    if minor2 <= 0:
        raise ValueError("Degenerate linear field cannot validate a finite circular axial ratio")
    return 10*math.log10(major2/minor2)


def extend_metrics(spec, output, metrics):
    output = Path(output)
    targets = spec["targets"]
    simulation = spec["simulation"]
    final = not simulation["screening_only"]
    center_only = simulation.get("screening_center_only", False)
    metrics.setdefault("notes", [])
    required = ["cp_target.csv", "cp_back_target.csv", "cp_efficiency_target.csv",
                "matching_target.csv", "vswr_db_target.csv"]
    if not center_only:
        required += ["cp_band.csv", "cp_back_band.csv", "cp_efficiency_band.csv",
                     "matching_discrete.csv"]
    if final:
        required += ["cp_dense.csv", "cp_back_dense.csv", "cp_efficiency_dense.csv",
                     "matching_dense.csv", "vswr_db_dense.csv",
                     "s11.csv", "aedt_status.json", "convergence.txt"]
    if not center_only and (final or "band_vswr_db_max" in targets):
        required.append("vswr_db.csv")
    missing = [name for name in required if not (output/name).is_file()]
    if missing:
        metrics.update(cp_evidence_missing=missing, cp_targets_pass=None,
                       sampled_targets="unverified", acceptance="unverified")
        return
    if not center_only:
        a, b = simulation["verification_band_ghz"]
        ma, mb = targets.get("match_band_ghz", (spec["frequency_ghz"], spec["frequency_ghz"]))
        if a > min(ma, spec["frequency_ghz"])+1e-9 or b < max(mb, spec["frequency_ghz"])-1e-9:
            raise ValueError("CP verification band must cover match_band_ghz and the center frequency")
    quantities = dict(rhcp="dB(RealizedGainRHCP)", lhcp="dB(RealizedGainLHCP)",
                      total="dB(RealizedGainTotal)", axial_db="dB(AxialRatioValue)",
                      et_re="re(rETheta)", et_im="im(rETheta)", ep_re="re(rEPhi)", ep_im="im(rEPhi)")
    records = {}
    checks = []
    matching_records = {}
    for suffix in ("target", "band", "dense"):
        if center_only and suffix != "target":
            continue
        if suffix == "dense" and spec["simulation"]["screening_only"]:
            continue
        front = scalar_table(output/("cp_"+suffix+".csv"), quantities, dict(Theta=0, Phi=0))
        back = scalar_table(output/("cp_back_"+suffix+".csv"), dict(total="dB(RealizedGainTotal)"),
                            dict(Theta=180, Phi=0))
        efficiency = scalar_table(output/("cp_efficiency_"+suffix+".csv"),
                                 dict(rad_eff="RadiationEfficiency", total_eff="TotalEfficiency",
                                      incident="IncidentPower", accepted="AcceptedPower", radiated="RadiatedPower"))
        if set(front) != set(back) or set(front) != set(efficiency):
            raise ValueError("CP, back-radiation and efficiency frequencies do not match")
        a, b = spec["simulation"]["verification_band_ghz"]
        n = (1 if suffix == "target" else spec["simulation"]["verification_points"]
             if suffix == "band" else int(round((b-a)/spec["simulation"]["far_field_step_ghz"]))+1)
        expected = [spec["frequency_ghz"]] if n == 1 else [a+(b-a)*i/(n-1) for i in range(n)]
        require_grid(front, expected, "CP "+suffix)
        if not any(abs(f-spec["frequency_ghz"]) <= 1e-8 for f in front):
            raise ValueError("CP field grid must include the center frequency")
        match_name = "matching_discrete.csv" if suffix == "band" else "matching_"+suffix+".csv"
        matching = matching_table(spec, output/match_name, sorted(front))
        native = None
        if suffix in ("target", "dense"):
            native = scalar_table(output/("vswr_db_"+suffix+".csv"), dict(db="dB(VSWR(Port1))"))
            require_grid(native, sorted(front), "Native VSWR "+suffix)
        native_values = [v["db"] for _, v in sorted(native.items())] if native else [None]*n
        samples = []
        exact = []
        for (f, v), (_, match), native_db in zip(sorted(front.items()), sorted(matching.items()), native_values):
            e = efficiency[f]
            if not (0 < e["radiated"] <= e["accepted"]*1.005 and
                    0 < e["accepted"] <= e["incident"]*1.005 and
                    0 < e["rad_eff"] <= 1.005 and 0 < e["total_eff"] <= 1.005):
                raise ValueError("CP efficiency violates passive power balance")
            if abs(e["radiated"]/e["accepted"]-e["rad_eff"]) > .003:
                raise ValueError("CP radiation efficiency disagrees with raw powers")
            if abs(e["radiated"]/e["incident"]-e["total_eff"]) > .003:
                raise ValueError("CP total efficiency disagrees with raw powers")
            accepted_fraction = e["accepted"]/e["incident"]
            if abs(accepted_fraction-(1-match["reflection_magnitude"]**2)) > .003:
                raise ValueError("CP single-port accepted/incident power disagrees with exact S11")
            matching_tests = check_matching_limits(spec, f, match, native_db)
            checks.extend(matching_tests.values())
            exact.append(dict(frequency_ghz=f, **match, **matching_tests,
                              passed=all(matching_tests.values())))
            total_reconstructed = 10*math.log10(10**(v["rhcp"]/10)+10**(v["lhcp"]/10))
            if abs(total_reconstructed-v["total"]) > .01:
                raise ValueError("RHCP+LHCP gain does not reconstruct total gain")
            ar_field = field_polarization(complex(v["et_re"], v["et_im"]),
                                          complex(v["ep_re"], v["ep_im"]))
            if abs(ar_field-v["axial_db"]) > .02:
                raise ValueError("Native axial ratio disagrees with complex-field ellipse")
            et, ep = complex(v["et_re"], v["et_im"]), complex(v["ep_re"], v["ep_im"])
            field_rhcp_fraction = abs(et+1j*ep)**2/(2*(abs(et)**2+abs(ep)**2))
            native_rhcp_fraction = 10**((v["rhcp"]-v["total"])/10)
            if abs(field_rhcp_fraction-native_rhcp_fraction) > .003:
                raise ValueError("Native RHCP handedness disagrees with complex-field circular decomposition")
            item = dict(frequency_ghz=f, **v)
            item.update(e)
            item.update(axial_from_fields_db=ar_field, front_to_back_db=v["total"]-back[f]["total"],
                        right_handed_dominant=v["rhcp"]>v["lhcp"],
                        rhcp_fraction_from_fields=field_rhcp_fraction,
                        accepted_power_fraction=accepted_fraction)
            center = abs(f-spec["frequency_ghz"]) <= 1e-8
            tests = [item["right_handed_dominant"]]
            cp_band = targets.get("match_band_ghz", simulation["verification_band_ghz"])
            in_band = cp_band[0]-1e-9 <= f <= cp_band[1]+1e-9
            for prefix in ([""] if center else []) + (["band_"] if in_band else []):
                for base_key, actual, sense in (
                        ("rhcp_gain_dbi", v["rhcp"], 1),
                        ("axial_ratio_db_max", v["axial_db"], -1),
                        ("radiation_efficiency_min", e["rad_eff"], 1),
                        ("front_to_back_db", item["front_to_back_db"], 1)):
                    key = prefix+base_key
                    if key in targets:
                        passed = actual >= targets[key] if sense == 1 else actual <= targets[key]
                        item[key+"_pass"] = passed
                        tests.append(passed)
            item["passed"] = all(tests)
            checks.extend(tests)
            samples.append(item)
        records[suffix] = samples
        matching_records[suffix] = exact
    target = matching_records["target"][0]
    metrics.update(matching_at_target={k: target[k] for k in (
        "s_real", "s_imag", "resistance_ohm", "reactance_ohm", "vswr_linear",
        "s11_db", "reflection_magnitude", "z_s11_consistency_error")},
        target_evidence="exact_adaptive_complex_s11", s11_at_target_db=target["s11_db"],
        vswr_linear_at_target=target["vswr_linear"],
        vswr_db_at_target=20*math.log10((1+target["reflection_magnitude"])/(1-target["reflection_magnitude"])))
    for key in ("s11_at_target_pass", "vswr_target_pass", "vswr_db_target_pass"):
        if key in target:
            metrics[key] = target[key]
    metrics["native_vswr_db_at_target"] = next(iter(scalar_table(
        output/"vswr_db_target.csv", dict(db="dB(VSWR(Port1))")).values()))["db"]
    metrics["cp_matching"] = matching_records
    if final:
        metrics["dense_matching"] = matching_records["dense"]
    if not center_only and (final or "band_vswr_db_max" in targets):
        sweep = scalar_table(output/"vswr_db.csv", dict(vswr_db="dB(VSWR(Port1))"))
        if any(v["vswr_db"] < 0 for v in sweep.values()):
            raise ValueError("Native VSWR violates passivity")
    if "match_band_ghz" in targets and not center_only:
        band_checks = [item["match_band_pass"] for samples in matching_records.values()
                       for item in samples if "match_band_pass" in item]
        metrics["match_band_pass"] = bool(band_checks) and all(band_checks) and metrics.get("match_band_pass", True)
        checks.append(metrics["match_band_pass"])
    if "band_vswr_db_max" in targets and not center_only:
        a, b = targets["match_band_ghz"]
        if min(sweep) > a+1e-9 or max(sweep) < b-1e-9:
            raise ValueError("Native VSWR sweep does not cover the match band")
        values = [v["vswr_db"] for f, v in sweep.items() if a-1e-9 <= f <= b+1e-9]
        values += [20*math.log10((1+x["reflection_magnitude"])/(1-x["reflection_magnitude"]))
                   for samples in matching_records.values() for x in samples
                   if a-1e-9 <= x["frequency_ghz"] <= b+1e-9]
        band_pass = bool(values) and max(values) < targets["band_vswr_db_max"]
        band_pass &= all(item.get("band_vswr_db_pass", True)
                         for samples in matching_records.values() for item in samples)
        checks.append(band_pass)
        metrics["band_vswr_db_sampled_max"] = max(values) if values else None
        metrics["band_vswr_db_pass"] = band_pass
    state_path = output/"aedt_status.json"
    state = json.loads(state_path.read_text(encoding="utf-8-sig")) if state_path.exists() else {}
    checks += [state.get("port_geometry_verified") is True, state.get("validation_passed") is True]
    if final:
        checks.append(state.get("physical_geometry_verified") is True)
        checks.append(state.get("aperture_crossings_verified") is True)
        checks.append(type(state.get("external_port_count")) is int and state["external_port_count"] == 1)
        checks += [state.get("status") == "completed", state.get("solved") is True,
                   not spec.get("diagnostic_two_port", False), not center_only]
        metrics.update(convergence_evidence(spec, output))
        checks.append(metrics["convergence"] == "converged")
    metrics["circular_polarization"] = records
    metrics["cp_targets_pass"] = all(checks)
    metrics["notes"].append("CP band acceptance is sampled at saved, explicitly listed field frequencies.")
    if not all(checks):
        metrics["sampled_targets"] = "fail"
        metrics["acceptance"] = "failed"
    if spec["simulation"]["screening_only"]:
        metrics["acceptance"] = "screening_only"


def analyze_center(spec, output):
    """A real center-only solution is a diagnostic, never a band acceptance."""
    from pathlib import Path
    output = Path(output)
    metrics = {"evidence": "not_solved", "acceptance": "unverified", "notes": []}
    metrics.update(convergence_evidence(spec, output))
    if not (output/"matching_target.csv").is_file():
        return metrics
    matching = target_matching(spec, output/"matching_target.csv")
    metrics.update(evidence="exported_csv", target_evidence="exact_adaptive_complex_s11",
                   matching_at_target=matching, s11_at_target_db=matching["s11_db"],
                   vswr_linear_at_target=matching["vswr_linear"],
                   vswr_db_at_target=20*math.log10(matching["vswr_linear"]))
    native = scalar_table(output/"vswr_db_target.csv", dict(db="dB(VSWR(Port1))"))
    if len(native) != 1:
        raise ValueError("Expected one center VSWR sample")
    f, v = next(iter(native.items()))
    if abs(f-spec["frequency_ghz"]) > 1e-9 or abs(v["db"]-metrics["vswr_db_at_target"]) > 1e-5:
        raise ValueError("Center native VSWR disagrees with complex S11")
    metrics["native_vswr_db_at_target"] = v["db"]
    metrics["s11_at_target_pass"] = matching["s11_db"] <= spec["targets"]["s11_db"]
    metrics["vswr_db_target_pass"] = v["db"] < spec["targets"]["vswr_db_max"]
    extend_metrics(spec, output, metrics)
    metrics["acceptance"] = "screening_only"
    metrics["notes"].append("Only the adaptive center was solved; all bandwidth targets remain unverified.")
    return metrics


def analyze_twoport(spec, output):
    from pathlib import Path
    output = Path(output)
    m = dict(evidence="not_solved", acceptance="unverified",
             notes=["Two-port characterization only; cannot satisfy a single-port delivery."])
    m.update(convergence_evidence(spec, output))
    if not (output/"two_port.csv").exists():
        return m
    q = {part+str(i)+str(j): part+"(S(Port%d,Port%d))" % (i,j)
         for i in (1,2) for j in (1,2) for part in ("re","im")}
    table = scalar_table(output/"two_port.csv", q)
    if len(table)!=1:
        raise ValueError("Two-port diagnostic requires one exact frequency")
    f, v = next(iter(table.items()))
    if abs(f-spec["frequency_ghz"])>1e-9:
        raise ValueError("Wrong diagnostic frequency")
    sm = {str(i)+str(j): complex(v["re"+str(i)+str(j)],v["im"+str(i)+str(j)])
          for i in (1,2) for j in (1,2)}
    for port in ("1","2"):
        if sum(abs(sm[i+port])**2 for i in ("1","2"))>1.005:
            raise ValueError("Two-port S matrix violates passivity")
    if abs(sm["12"]-sm["21"])>.005:
        raise ValueError("Passive reciprocal antenna produced inconsistent S12 and S21")
    diag = {}
    for label, value in sm.items():
        diag["s"+label] = dict(real=value.real, imag=value.imag,
                              magnitude_db=20*math.log10(abs(value)))
    z = spec["impedance_ohm"]*(1+sm["11"])/(1-sm["11"])
    vswr = (1+abs(sm["11"]))/(1-abs(sm["11"]))
    m.update(evidence="exported_csv", acceptance="diagnostic_only", two_port=diag,
             target_evidence="exact_adaptive_twoport_smatrix", s11_at_target_db=diag["s11"]["magnitude_db"],
             vswr_linear_at_target=vswr, vswr_db_at_target=20*math.log10(vswr),
             terminated_input_impedance_ohm=dict(real=z.real,imag=z.imag))
    return m
