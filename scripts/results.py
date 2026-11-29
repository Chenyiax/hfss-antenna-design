"""Read HFSS CSV evidence without assuming the requested target was met."""
import csv
import json
import math
import re
from pathlib import Path


def read_csv(path):
    for encoding in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            with open(str(path), newline="", encoding=encoding) as handle:
                rows = list(csv.reader(handle))
            if rows and len(rows[0]) > 1:
                return rows
        except (UnicodeError, csv.Error):
            pass
    raise ValueError("Cannot read HFSS CSV: %s" % path)


def numeric_rows(rows, x_index, y_indices, strict=False):
    result = []
    for row in rows[1:]:
        if not row or all(not field.strip() for field in row):
            continue
        try:
            x = float(row[x_index])
            ys = [float(row[i]) for i in y_indices]
            if math.isfinite(x) and all(math.isfinite(y) for y in ys):
                result.extend((x, y) for y in ys)
            elif strict:
                raise ValueError("Non-finite sample")
        except (ValueError, IndexError):
            if strict:
                raise ValueError("Malformed or non-finite CSV sample; evidence cannot be interpolated across missing rows")
            continue
    return result


def frequency_column(rows):
    cols = [i for i, h in enumerate(rows[0]) if "freq" in h.lower()]
    if len(cols) != 1:
        raise ValueError("Expected exactly one frequency column")
    index = cols[0]
    unit = re.search(r"\[\s*(ghz|mhz|khz|hz)\s*\]", rows[0][index], re.I)
    if not unit:
        raise ValueError("HFSS frequency unit is missing or unsupported")
    scale = {"ghz": 1, "mhz": .001, "khz": .000001, "hz": 1e-9}[unit.group(1).lower()]
    return index, scale


def interpolate(points, x):
    if not points or x < points[0][0] or x > points[-1][0]:
        return None
    for (a, ya), (b, yb) in zip(points, points[1:]):
        if a <= x <= b:
            return ya if a == b else ya + (yb - ya) * (x - a) / (b - a)
    return points[-1][1] if x == points[-1][0] else None


def matched_intervals(points, threshold):
    """Threshold crossings interpolated in dB; sampled sweep is not a proof between samples."""
    segments = []
    for (a, ya), (b, yb) in zip(points, points[1:]):
        if ya <= threshold and yb <= threshold:
            segments.append((a, b))
        elif (ya <= threshold) != (yb <= threshold):
            crossing = a + (threshold - ya) * (b - a) / (yb - ya)
            segments.append((a, crossing) if ya <= threshold else (crossing, b))
    merged = []
    for a, b in segments:
        if merged and abs(merged[-1][1] - a) < 1e-9:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    return merged


def convergence_evidence(spec, output):
    """Recognize the actual single-frequency AEDT 2023 R1 export, fail closed."""
    path = Path(output) / "convergence.txt"
    if not path.is_file():
        return {"convergence": "unverified"}
    text = path.read_bytes().decode("utf-8-sig", errors="replace")
    required = {
        "target_delta_s": r"^Target\s*:\s*([0-9.eE+-]+)\s*$",
        "current_delta_s": r"^Current\s*:\s*([0-9.eE+-]+)\s*$",
        "completed_passes": r"^Completed\s*:\s*(\d+)\s*$",
        "target_consecutive_passes": r"^Target Consecutive Passes\s*:\s*(\d+)\s*$",
        "current_consecutive_passes": r"^Current Consecutive Passes\s*:\s*(\d+)\s*$",
    }
    details = {}
    for key, pattern in required.items():
        matches = re.findall(pattern, text, re.M)
        if len(matches) != 1:
            return {"convergence": "unverified"}
        details[key] = float(matches[0])
    if (not all(math.isfinite(v) for v in details.values())
            or details["target_delta_s"] <= 0 or details["current_delta_s"] < 0
            or any(not details[k].is_integer() for k in (
                "completed_passes", "target_consecutive_passes", "current_consecutive_passes"))
            or not 1 <= details["completed_passes"] <= spec["simulation"]["max_passes"]
            or not 1 <= details["target_consecutive_passes"] <= details["completed_passes"]
            or not 0 <= details["current_consecutive_passes"] <= details["completed_passes"]):
        return {"convergence": "unverified"}
    converged = re.findall(r"^Converged\s*:\s*(Yes|No)\s*$", text, re.M | re.I)
    if (len(converged) != 1 or not re.search(r"^Criterion\s*:\s*Max Mag\.\s*Delta S\s*$", text, re.M)
            or not re.search(r"^Setup\s*:\s*Setup1\s*$", text, re.M)
            or not math.isclose(details["target_delta_s"], spec["simulation"]["max_delta_s"], rel_tol=1e-6)
            or details["target_consecutive_passes"] != spec["simulation"].get("min_converged_passes", 1)):
        return {"convergence": "unverified"}
    passed = (converged[0].lower() == "yes"
              and details["current_delta_s"] <= details["target_delta_s"]
              and details["completed_passes"] >= spec["simulation"]["min_passes"]
              and details["current_consecutive_passes"] >= details["target_consecutive_passes"])
    return {"convergence": "converged" if passed else "not_converged",
            "convergence_details": details}


def s11_to_vswr(db):
    """Linear voltage standing-wave ratio, never dB(VSWR)."""
    if db is None or db >= 0:
        return None
    rho = 10 ** (db / 20)
    return (1 + rho) / (1 - rho)


def target_matching(spec, path):
    rows = read_csv(path)
    fi, scale = frequency_column(rows)
    port_name = "Port1_T1" if spec["topology"] == "cpw_slot" else "Port1"
    s_name = "St" if spec["topology"] == "cpw_slot" else "S"
    z_name = "Zt" if spec["topology"] == "cpw_slot" else "Z"
    port = re.escape(port_name)
    patterns = {
        "resistance_ohm": r"re\s*\(\s*%s\s*\(\s*%s\s*,\s*%s\s*\)\s*\)" % (z_name, port, port),
        "reactance_ohm": r"im\s*\(\s*%s\s*\(\s*%s\s*,\s*%s\s*\)\s*\)" % (z_name, port, port),
        "s_real": r"re\s*\(\s*%s\s*\(\s*%s\s*,\s*%s\s*\)\s*\)" % (s_name, port, port),
        "s_imag": r"im\s*\(\s*%s\s*\(\s*%s\s*,\s*%s\s*\)\s*\)" % (s_name, port, port),
        "vswr_linear": r"VSWR\s*\(\s*%s\s*\)" % port}
    indices = {}
    for key, pattern in patterns.items():
        found = [i for i, h in enumerate(rows[0]) if re.fullmatch(pattern + r"\s*(?:\[[^\]]*\])?\s*", h, re.I)]
        if len(found) != 1:
            raise ValueError("Matching_Target missing a unique " + key)
        indices[key] = found[0]
    samples = []
    for row in rows[1:]:
        if not row or all(not v.strip() for v in row):
            continue
        try:
            frequency = float(row[fi]) * scale
            values = {k: float(row[i]) for k, i in indices.items()}
        except (IndexError, ValueError):
            raise ValueError("Invalid adaptive matching row")
        if not math.isfinite(frequency) or not all(math.isfinite(v) for v in values.values()):
            raise ValueError("Non-finite adaptive matching row")
        if math.isclose(frequency, spec["frequency_ghz"], rel_tol=1e-9, abs_tol=1e-10):
            samples.append(values)
    if len(samples) != 1:
        raise ValueError("Expected one exact adaptive matching sample at target frequency")
    values = samples[0]
    rho = abs(complex(values["s_real"], values["s_imag"]))
    if not 0 < rho < 1:
        raise ValueError("Adaptive reflection magnitude must lie between zero and one")
    db = 20 * math.log10(rho)
    if not math.isclose(s11_to_vswr(db), values["vswr_linear"], rel_tol=.001, abs_tol=.001):
        raise ValueError("HFSS linear VSWR is inconsistent with complex S11")
    values["s11_db"] = db
    values["reflection_magnitude"] = rho
    z = complex(values["resistance_ohm"], values["reactance_ohm"])
    gamma_z = (z - spec["impedance_ohm"]) / (z + spec["impedance_ohm"])
    error = abs(gamma_z - complex(values["s_real"], values["s_imag"]))
    if spec["topology"] == "cpw_slot":
        values["native_terminal_impedance"] = {
            "resistance_ohm": values["resistance_ohm"],
            "reactance_ohm": values["reactance_ohm"],
            "s11_consistency_error": error,
        }
        input_z = spec["impedance_ohm"] * (1 + complex(values["s_real"], values["s_imag"])) / (
            1 - complex(values["s_real"], values["s_imag"]))
        values["resistance_ohm"] = input_z.real
        values["reactance_ohm"] = input_z.imag
        values["impedance_source"] = "derived_from_signal_terminal_complex_s11"
        error = abs((input_z - spec["impedance_ohm"]) / (input_z + spec["impedance_ohm"])
                    - complex(values["s_real"], values["s_imag"]))
    elif error > .001:
        raise ValueError("Input Z and complex S11 do not share the requested real reference impedance")
    values["z_s11_consistency_error"] = error
    if spec["topology"] == "cpw_slot" and error > .001:
        raise ValueError("Derived common-mode impedance is inconsistent with complex terminal S11")
    return values


def principal_plane(path):
    """Absolute total realized gain, with the front beam assessed around broadside."""
    rows = read_csv(path)
    ti = [i for i, h in enumerate(rows[0]) if re.fullmatch(r"Theta\s*\[deg\]", h, re.I)]
    gi = [i for i, h in enumerate(rows[0]) if re.fullmatch(
        r"dB\(RealizedGainTotal\)\s*\[[^\]]*\]", h, re.I)]
    if len(ti) != 1 or len(gi) != 1:
        raise ValueError("Principal-plane export needs Theta [deg] and dB(RealizedGainTotal)")
    points = sorted(numeric_rows(rows, ti[0], gi, strict=True))
    if len(points) < 3:
        raise ValueError("Principal-plane export has too few angular samples")
    front = [(t, g) for t, g in points if -90 <= t <= 90]
    if not front:
        raise ValueError("Principal-plane export does not cover the forward hemisphere")
    peak_t, peak_g = max(front, key=lambda item: item[1])
    intervals = matched_intervals([(t, -g) for t, g in points], -(peak_g - 3))
    beam = next(((a, b) for a, b in intervals if a <= peak_t <= b), None)
    result = {"peak_front_gain_dbi": peak_g, "peak_front_theta_deg": peak_t,
              "broadside_gain_dbi": interpolate(points, 0),
              "hpbw_deg": None if beam is None else beam[1] - beam[0],
              "theta_samples": len(points)}
    back = [g for t, g in points if abs(t) >= 90]
    if back:
        result["peak_front_to_peak_back_db"] = peak_g - max(back)
    return result


def analyze(spec, output):
    from run_evidence import check_evidence
    provenance = check_evidence(output)
    metrics = analyze_exports(spec, output)
    metrics["provenance"] = provenance
    if spec["topology"] == "cpw_slot":
        status_path = Path(output) / "aedt_status.json"
        status = {}
        if status_path.is_file():
            try:
                status = json.loads(status_path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                pass
        qualified = (status.get("port_qualification_passed") is True
                     and status.get("cpw_wave_port_face_verified") is True
                     and status.get("cpw_port_contacts_verified") is True
                     and status.get("cpw_terminals_verified") is True
                     and status.get("cpw_air_region_verified") is True)
        metrics["port_qualification"] = {
            "passed": qualified,
            "status_file_present": status_path.is_file(),
            "native_warning_detected": status.get("port_warning_detected"),
            "terminals": status.get("cpw_excitation_definitions"),
        }
        if not qualified:
            metrics["acceptance"] = "unverified"
            metrics["sampled_targets"] = "unverified"
            metrics.setdefault("notes", []).append(
                "CPW terminal wave-port or air-region geometry qualification is absent or failed; do not use this data for tuning or acceptance.")
        elif metrics.get("matching_at_target", {}).get("native_terminal_impedance"):
            metrics.setdefault("notes", []).append(
                "CPW input impedance is derived from signal-terminal complex St using the declared 50-ohm reference; HFSS Zt is retained separately as the terminal-network diagonal.")
    if (spec["topology"] == "stacked_cp" and not spec["simulation"]["screening_only"]
            and provenance["identity_verified"] is not True):
        metrics["acceptance"] = "unverified"
        metrics.setdefault("notes", []).append("Final CP acceptance requires a sealed, independently identified run.")
    return metrics


def analyze_exports(spec, output):
    if spec["topology"] == "stacked_cp" and spec.get("diagnostic_two_port"):
        from cp_results import analyze_twoport
        return analyze_twoport(spec, output)
    if spec["topology"] == "stacked_cp" and spec["simulation"].get("screening_center_only"):
        from cp_results import analyze_center
        return analyze_center(spec, output)
    output = Path(output)
    metrics = {"evidence": "not_solved", "convergence": "unverified",
               "acceptance": "unverified", "notes": [
                   "Target checks use exported samples; acceptance applies to this simplified model.",
                   ("Smooth finite-conductivity copper sheets; roughness, connectors and fabrication tolerances are excluded."
                    if spec.get("metal", {}).get("model") == "copper" else
                    "Geometry uses PEC metal; conductor loss and fabrication tolerances are not included.")]}
    metrics.update(convergence_evidence(spec, output))
    s11 = output / "s11.csv"
    if not s11.exists():
        return metrics
    rows = read_csv(s11)
    port_name = "Port1_T1" if spec["topology"] == "cpw_slot" else "Port1"
    s_name = "St" if spec["topology"] == "cpw_slot" else "S"
    port = re.escape(port_name)
    s_parameter = re.escape(s_name)
    value_cols = [i for i, h in enumerate(rows[0]) if re.fullmatch(
        r"\s*db\s*\(\s*%s\s*\(\s*%s\s*,\s*%s\s*\)\s*\)\s*(?:\[[^\]]*\])?\s*" %
        (s_parameter, port, port), h, re.I)]
    s_cols = [i for i, h in enumerate(rows[0]) if re.search(
        r"db\s*\(\s*%s\s*\(\s*%s\s*," % (s_parameter, port), h, re.I)]
    if len(value_cols) != 1 or len(s_cols) != 1:
        raise ValueError("Expected exactly one reflection trace for the selected physical feed terminal")
    fi, scale = frequency_column(rows)
    points = sorted((x * scale, y) for x, y in numeric_rows(rows, fi, value_cols, strict=True))
    if len(points) < 3 or len(set(x for x, _ in points)) != len(points):
        raise ValueError("S11 evidence requires at least three distinct frequency samples")
    fmin, smin = min(points, key=lambda p: p[1])
    center = interpolate(points, spec["frequency_ghz"])
    center_evidence = "interpolated_sweep_db"
    if (output / "matching_target.csv").exists():
        metrics["matching_at_target"] = target_matching(spec, output / "matching_target.csv")
        metrics["s11_sweep_at_target_db"] = center
        center = metrics["matching_at_target"]["s11_db"]
        center_evidence = "exact_adaptive_complex_s11"
    threshold = spec["targets"]["s11_db"]
    metrics.update({"evidence": "exported_csv", "sample_count": len(points),
                    "minimum_s11_db": smin, "sampled_resonance_ghz": fmin,
                    "s11_at_target_db": center, "s11_threshold_db": threshold,
                    "s11_at_target_pass": center is not None and center <= threshold,
                    "matched_intervals_ghz": matched_intervals(points, threshold)})
    center_vswr = s11_to_vswr(center)
    metrics.update({"target_evidence": center_evidence, "vswr_linear_at_target": center_vswr,
                    "vswr_linear_at_sampled_resonance": s11_to_vswr(smin),
                    "vswr_lt2_intervals_ghz": matched_intervals(points, 20 * math.log10(1 / 3))})
    center_vswr_db = None if center_vswr is None else 20 * math.log10(center_vswr)
    metrics["vswr_db_at_target"] = center_vswr_db
    metrics["minus10db_intervals_ghz"] = matched_intervals(points, -10)
    if "vswr_db_max" in spec["targets"]:
        limit_db = spec["targets"]["vswr_db_max"]
        limit_linear = 10 ** (limit_db / 20)
        limit_s11 = 20 * math.log10((limit_linear - 1) / (limit_linear + 1))
        metrics["vswr_db_limit"] = limit_db
        metrics["vswr_db_target_pass"] = None if center_vswr_db is None else center_vswr_db < limit_db
        metrics["vswr_db_matched_intervals_ghz"] = matched_intervals(points, limit_s11)
    if (output / "vswr_db_target.csv").exists():
        rows = read_csv(output / "vswr_db_target.csv")
        vi, vscale = frequency_column(rows)
        di = [i for i, h in enumerate(rows[0]) if re.fullmatch(
            r"dB\(VSWR\(%s\)\)\s*(?:\[[^\]]*\])?" % re.escape(port_name), h, re.I)]
        if len(di) != 1:
            raise ValueError("Expected a unique target dB(VSWR) trace for the feed terminal")
        values = [y for x, y in numeric_rows(rows, vi, di, strict=True)
                  if math.isclose(x * vscale, spec["frequency_ghz"], rel_tol=1e-9, abs_tol=1e-10)]
        if len(values) != 1 or center_vswr_db is None or not math.isclose(
                values[0], center_vswr_db, rel_tol=1e-5, abs_tol=1e-5):
            raise ValueError("Native dB(VSWR) is inconsistent with target complex S11")
        metrics["native_vswr_db_at_target"] = values[0]
        if "vswr_db_max" in spec["targets"]:
            # A consistency tolerance must never relax the user's strict boundary.
            metrics["vswr_db_target_pass"] = (
                metrics["vswr_db_target_pass"] and values[0] < spec["targets"]["vswr_db_max"])
    if center is not None and center < 0:
        accepted = 1 - 10 ** (center / 10)
        metrics["accepted_power_fraction_at_target"] = accepted
        metrics["mismatch_loss_db_at_target"] = -10 * math.log10(accepted)
    if "vswr_max" in spec["targets"]:
        metrics["vswr_target_pass"] = None if center_vswr is None else center_vswr < spec["targets"]["vswr_max"]
    if (output / "matching_discrete.csv").exists():
        rows = read_csv(output / "matching_discrete.csv")
        di, dscale = frequency_column(rows)
        indices = []
        s_expr = "%s(%s,%s)" % (s_name, port_name, port_name)
        for expression in ("re(%s)" % s_expr, "im(%s)" % s_expr):
            found = [i for i, h in enumerate(rows[0]) if h.split(" [")[0].strip().lower() == expression.lower()]
            if len(found) != 1:
                raise ValueError("Discrete verification lacks a unique " + expression)
            indices.append(found[0])
        checks = []
        for row in rows[1:]:
            if not row or all(not v.strip() for v in row):
                continue
            f = float(row[di]) * dscale
            gamma = complex(float(row[indices[0]]), float(row[indices[1]]))
            if not math.isfinite(f) or not 0 < abs(gamma) < 1:
                raise ValueError("Invalid discrete matching evidence")
            db = 20 * math.log10(abs(gamma))
            sweep_db = interpolate(points, f)
            checks.append({"frequency_ghz": f, "s11_db": db, "vswr_linear": s11_to_vswr(db),
                           "sweep_s11_db": sweep_db,
                           "sweep_difference_db": None if sweep_db is None else db - sweep_db})
        metrics["discrete_verification"] = checks
        metrics["discrete_sweep_max_difference_db"] = max(
            (abs(item["sweep_difference_db"]) for item in checks if item["sweep_difference_db"] is not None),
            default=None)
        if "verification_band_ghz" in spec["simulation"]:
            va, vb = spec["simulation"]["verification_band_ghz"]
            count = spec["simulation"].get("verification_points", 3)
            expected = [va+(vb-va)*i/(count-1) for i in range(count)]
            actual = sorted(item["frequency_ghz"] for item in checks)
            if len(actual) != count or any(not math.isclose(a, b, abs_tol=1e-9, rel_tol=1e-9)
                                       for a, b in zip(actual, expected)):
                raise ValueError("Discrete verification does not contain its required distinct frequencies")
            verified = True
            for item in checks:
                frequency = item["frequency_ghz"]
                if math.isclose(frequency, spec["frequency_ghz"], abs_tol=1e-9):
                    verified &= item["s11_db"] <= spec["targets"]["s11_db"]
                if "match_band_ghz" in spec["targets"]:
                    a, b = spec["targets"]["match_band_ghz"]
                    if a - 1e-9 <= frequency <= b + 1e-9:
                        verified &= item["s11_db"] <= spec["targets"]["match_band_s11_db"]
            metrics["discrete_targets_pass"] = verified
    elif "verification_band_ghz" in spec["simulation"]:
        metrics["discrete_targets_pass"] = None
    gain = output / "realized_gain.csv"
    if gain.exists():
        rows = read_csv(gain)
        cols = [i for i, h in enumerate(rows[0]) if re.search(r"db\s*\(\s*realizedgaintotal\s*\)", h, re.I)]
        # HFSS may place one phi cut per Y column; evaluate the whole exported sphere.
        ys = []
        angular = []
        try:
            gi, gain_scale = frequency_column(rows)
            theta_cols = [i for i, h in enumerate(rows[0]) if re.fullmatch(r"Theta\s*\[deg\]", h, re.I)]
            phi_cols = [i for i, h in enumerate(rows[0]) if re.fullmatch(r"Phi\s*\[deg\]", h, re.I)]
            for row in rows[1:]:
                if not row or all(not field.strip() for field in row):
                    continue
                freq = float(row[gi]) * gain_scale
                if not math.isfinite(freq):
                    raise ValueError("Non-finite gain frequency")
                if not math.isclose(freq, spec["frequency_ghz"], rel_tol=1e-8, abs_tol=1e-10):
                    continue
                for i in cols:
                    value = float(row[i])
                    if math.isfinite(value):
                        ys.append(value)
                        if len(theta_cols) == len(phi_cols) == 1 and len(cols) == 1:
                            angular.append((float(row[theta_cols[0]]), float(row[phi_cols[0]]), value))
        except (IndexError, ValueError) as exc:
            ys = []
            metrics["notes"].append("Gain evidence unavailable: " + str(exc))
        if ys:
            metrics["peak_sampled_realized_gain_dbi"] = max(ys)
        if angular:
            best = max(angular, key=lambda item: item[2])
            # At the Z axis phi is undefined; roundoff must not suggest an azimuth tilt.
            azimuth = None if abs(math.sin(math.radians(best[0]))) < 1e-9 else best[1]
            metrics["peak_gain_direction_deg"] = {"theta": best[0], "phi": azimuth}
            metrics["far_field_sample_count"] = len(angular)
            broadside = [value for theta, phi, value in angular if math.isclose(theta, 0, abs_tol=1e-8)]
            if broadside:
                metrics["broadside_realized_gain_dbi"] = max(broadside)
            front = [v for t, p, v in angular if math.isclose(t, 0, abs_tol=1e-8)]
            back = [v for t, p, v in angular if math.isclose(t, 180, abs_tol=1e-8)]
            if front and back:
                metrics["broadside_front_to_back_db"] = max(front) - max(back)
            rear = [(t, p, v) for t, p, v in angular if t > 90]
            if front and rear:
                rear_peak = max(rear, key=lambda item: item[2])
                metrics["broadside_to_peak_rear_db"] = max(front) - rear_peak[2]
                metrics["peak_rear_direction_deg"] = {
                    "theta": rear_peak[0], "phi": rear_peak[1], "realized_gain_dbi": rear_peak[2]}
    efficiency = output / "efficiency.csv"
    if efficiency.exists():
        rows = read_csv(efficiency)
        fi, scale = frequency_column(rows)
        values = {}
        for row in rows[1:]:
            if not row or not math.isclose(float(row[fi]) * scale, spec["frequency_ghz"], rel_tol=1e-8):
                continue
            for label in ("RadiationEfficiency", "TotalEfficiency", "PeakDirectivity", "PeakGain",
                          "PeakRealizedGain", "IncidentPower", "AcceptedPower", "RadiatedPower"):
                cols = [i for i, h in enumerate(rows[0]) if re.fullmatch(label + r"\s*(?:\[[^\]]*\])?", h, re.I)]
                if len(cols) == 1:
                    v = float(row[cols[0]])
                    if math.isfinite(v):
                        values[label] = v
        if values:
            metrics["antenna_parameters_linear"] = values
            if all(k in values for k in ("RadiationEfficiency", "TotalEfficiency")):
                metrics["radiation_efficiency_percent"] = 100 * values["RadiationEfficiency"]
                metrics["total_efficiency_percent"] = 100 * values["TotalEfficiency"]
            for label in ("PeakDirectivity", "PeakGain", "PeakRealizedGain"):
                if values.get(label, 0) > 0:
                    metrics[label + "_dbi"] = 10 * math.log10(values[label])
            if all(k in values for k in ("IncidentPower", "AcceptedPower", "RadiatedPower")):
                incident, accepted, radiated = [values[k] for k in (
                    "IncidentPower", "AcceptedPower", "RadiatedPower")]
                if not 0 < radiated <= accepted * 1.005 or not 0 < accepted <= incident * 1.005:
                    raise ValueError("Exported antenna powers violate passive power balance")
                metrics["power_balance"] = {
                    "incident_w": incident, "accepted_w": accepted, "radiated_w": radiated,
                    "dissipated_w": accepted - radiated,
                    "accepted_fraction": accepted / incident}
                if "accepted_power_fraction_at_target" in metrics:
                    metrics["power_balance"]["s11_accepted_fraction_error"] = abs(
                        accepted / incident - metrics["accepted_power_fraction_at_target"])
    if spec["topology"] != "stacked_cp" and "radiation_efficiency_min" in spec["targets"]:
        value = metrics.get("radiation_efficiency_percent")
        threshold = 100 * spec["targets"]["radiation_efficiency_min"]
        metrics["radiation_efficiency_min_percent"] = threshold
        metrics["radiation_efficiency_target_pass"] = (
            None if value is None else value >= threshold)
    if spec["topology"] == "patch_array":
        metrics.setdefault("notes", []).append(
            "Element amplitude/phase balance is not inferred from geometric feed-path equality; it requires per-element complex-current field evidence.")
    cuts = {}
    for name, filename in (("E_phi90", "E_Plane_Phi90.csv"), ("H_phi0", "H_Plane_Phi0.csv")):
        if (output / filename).exists():
            cuts[name] = principal_plane(output / filename)
    if cuts:
        metrics["principal_planes"] = cuts
    if len(cuts) == 2:
        e0, h0 = cuts["E_phi90"]["broadside_gain_dbi"], cuts["H_phi0"]["broadside_gain_dbi"]
        if e0 is None or h0 is None or abs(e0 - h0) > .001:
            raise ValueError("E/H total-gain cuts do not agree at the common broadside direction")
        metrics["eh_broadside_consistency_db"] = abs(e0 - h0)
    polarization = output / "polarization_ludwig3.csv"
    if polarization.exists():
        rows = read_csv(polarization)
        fi, fscale = frequency_column(rows)
        ti = [i for i, h in enumerate(rows[0]) if re.fullmatch(r"Theta\s*\[deg\]", h, re.I)]
        xcols = [i for i, h in enumerate(rows[0]) if re.fullmatch(
            r"dB\(RealizedGainL3X\)\s*(?:\[[^\]]*\])?", h, re.I)]
        ycols = [i for i, h in enumerate(rows[0]) if re.fullmatch(
            r"dB\(RealizedGainL3Y\)\s*(?:\[[^\]]*\])?", h, re.I)]
        if not ti or len(xcols) != 1 or len(ycols) != 1:
            raise ValueError("Ludwig-3 polarization export must contain Theta, X, and Y realized-gain traces")
        samples = []
        near_axis = []
        phi_cols = [i for i, h in enumerate(rows[0]) if re.fullmatch(r"Phi\s*\[deg\]", h, re.I)]
        if len(phi_cols) != 1:
            raise ValueError("Ludwig-3 polarization export needs one explicit Phi column")
        for row in rows[1:]:
            if not row or all(not field.strip() for field in row):
                continue
            try:
                frequency, theta = float(row[fi]) * fscale, float(row[ti[0]])
                phi = float(row[phi_cols[0]])
                thetas = [float(row[index]) for index in ti]
                gx, gy = float(row[xcols[0]]), float(row[ycols[0]])
            except (IndexError, ValueError):
                raise ValueError("Invalid Ludwig-3 polarization sample")
            if not all(math.isfinite(value) for value in [frequency, phi, gx, gy] + thetas):
                raise ValueError("Non-finite Ludwig-3 polarization sample")
            if any(not math.isclose(value, theta, rel_tol=0, abs_tol=1e-8) for value in thetas):
                raise ValueError("Ludwig-3 traces have different Theta coordinates")
            if (math.isclose(frequency, spec["frequency_ghz"], rel_tol=1e-8, abs_tol=1e-10)
                    and math.isclose(phi, 0, rel_tol=0, abs_tol=1e-8)):
                sample = {"theta_deg": theta, "phi_deg": phi,
                          "co_pol_y_dbi": gy, "cross_pol_x_dbi": gx}
                if math.isclose(theta, 0, rel_tol=0, abs_tol=1e-8):
                    samples.append(sample)
                elif math.isclose(theta, 1, rel_tol=0, abs_tol=1e-8):
                    near_axis.append(sample)
        if len(samples) != 1:
            raise ValueError("Expected one Ludwig-3 sample at target frequency, theta=0 deg, phi=0 deg")
        metrics["polarization_reference"] = samples[0]
        metrics["cross_pol_isolation_db"] = samples[0]["co_pol_y_dbi"] - samples[0]["cross_pol_x_dbi"]
        if len(near_axis) == 1:
            metrics["near_axis_polarization_reference"] = near_axis[0]
            metrics["near_axis_cross_pol_isolation_db"] = (
                near_axis[0]["co_pol_y_dbi"] - near_axis[0]["cross_pol_x_dbi"])
    if "gain_dbi" in spec["targets"]:
        gain_value = metrics.get("peak_sampled_realized_gain_dbi")
        metrics["gain_target_pass"] = None if gain_value is None else gain_value >= spec["targets"]["gain_dbi"]
    if "broadside_gain_dbi" in spec["targets"]:
        gain_value = metrics.get("broadside_realized_gain_dbi")
        metrics["broadside_gain_target_pass"] = (
            None if gain_value is None else gain_value >= spec["targets"]["broadside_gain_dbi"])
    if "front_to_back_db" in spec["targets"]:
        value = metrics.get("broadside_front_to_back_db")
        metrics["front_to_back_target_pass"] = (
            None if value is None else value >= spec["targets"]["front_to_back_db"])
    if "cross_pol_isolation_db" in spec["targets"]:
        value = metrics.get("cross_pol_isolation_db")
        metrics["cross_pol_target_pass"] = (
            None if value is None else value >= spec["targets"]["cross_pol_isolation_db"])
    if "match_band_ghz" in spec["targets"]:
        a, b = spec["targets"]["match_band_ghz"]
        band_db = spec["targets"]["match_band_s11_db"]
        band_intervals = matched_intervals(points, band_db)
        metrics["match_band_s11_db"] = band_db
        metrics["match_band_intervals_ghz"] = band_intervals
        metrics["match_band_pass"] = any(x <= a and y >= b for x, y in band_intervals)
    checked = [metrics["s11_at_target_pass"]]
    for key in ("gain_target_pass", "broadside_gain_target_pass", "front_to_back_target_pass",
                "cross_pol_target_pass", "match_band_pass", "vswr_target_pass", "vswr_db_target_pass",
                "discrete_targets_pass", "radiation_efficiency_target_pass"):
        if key in metrics:
            checked.append(metrics[key])
    metrics["sampled_targets"] = "fail" if False in checked else ("unverified" if None in checked else "pass")
    # An AnalyzeAll call alone does not establish adaptive convergence.
    if False in checked or metrics["convergence"] == "not_converged":
        metrics["acceptance"] = "failed"
    elif None in checked:
        metrics["acceptance"] = "unverified"
    elif metrics["convergence"] == "converged":
        metrics["acceptance"] = "passed_sampled_model"
    else:
        metrics["acceptance"] = "pending_convergence_review"
    if spec["simulation"].get("screening_only"):
        metrics["acceptance"] = "screening_only"
        metrics["notes"].append(
            "Three discrete frequencies are for candidate screening; no continuous-band acceptance is claimed.")
    if spec["topology"] == "stacked_cp":
        from cp_results import extend_metrics
        extend_metrics(spec, output, metrics)
    return metrics
