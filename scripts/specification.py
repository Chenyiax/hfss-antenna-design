"""Validated design contract and first-order antenna synthesis. Standard library only."""
import copy
import math
import re

C_MM_GHZ = 299.792458
TOPOLOGIES = ("patch", "aperture_patch", "cpw_slot", "dipole", "monopole", "stacked_cp")


class SpecError(ValueError):
    pass


def number(value, label, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SpecError("%s must be a number" % label)
    value = float(value)
    if not math.isfinite(value) or not low <= value <= high:
        raise SpecError("%s must be in [%s, %s]" % (label, low, high))
    return value


def keys(obj, allowed, label):
    if not isinstance(obj, dict):
        raise SpecError("%s must be an object" % label)
    extra = set(obj) - set(allowed)
    if extra:
        raise SpecError("Unknown %s keys: %s" % (label, ", ".join(sorted(extra))))


def microstrip_width(z0, er, h):
    """Hammerstad-style quasi-static inversion by bisection, width in mm."""
    def impedance(u):
        ee = (er + 1) / 2 + (er - 1) / 2 / math.sqrt(1 + 12 / u)
        if u < 1:
            ee += 0.04 * (1 - u) ** 2
        if u <= 1:
            return 60 / math.sqrt(ee) * math.log(8 / u + u / 4)
        return 120 * math.pi / (math.sqrt(ee) * (u + 1.393 + 0.667 * math.log(u + 1.444)))
    lo, hi = 0.001, 1000.0
    for _ in range(80):
        u = (lo + hi) / 2
        if impedance(u) > z0:
            lo = u
        else:
            hi = u
    return h * (lo + hi) / 2


def normalize(raw):
    if isinstance(raw, dict) and raw.get("topology") == "patch_array":
        from patch_array import normalize_patch_array
        return normalize_patch_array(raw)
    if isinstance(raw, dict) and raw.get("topology") == "cpw_slot":
        return normalize_cpw_slot(raw)
    if isinstance(raw, dict) and raw.get("topology") == "stacked_cp":
        from stacked_cp import normalize_cp
        return normalize_cp(raw)
    keys(raw, ("schema_version", "name", "topology", "frequency_ghz", "band_ghz",
               "impedance_ohm", "substrate", "dimensions_mm", "simulation",
               "targets", "assumptions", "source_prompt", "metal"), "spec")
    s = copy.deepcopy(raw)
    if type(s.get("schema_version", 1)) is not int or s.get("schema_version", 1) != 1:
        raise SpecError("schema_version must be 1")
    s["schema_version"] = 1
    s.setdefault("name", "Antenna")
    if not isinstance(s["name"], str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", s["name"]):
        raise SpecError("name must start with an ASCII letter; use letters, digits, underscores (max 64)")
    if s.get("topology") not in TOPOLOGIES:
        raise SpecError("topology must be patch, aperture_patch, cpw_slot, dipole, monopole or stacked_cp")
    f = s["frequency_ghz"] = number(s.get("frequency_ghz"), "frequency_ghz", 0.01, 300)
    band = s.setdefault("band_ghz", [f * 0.8, f * 1.2])
    if not isinstance(band, list) or len(band) != 2:
        raise SpecError("band_ghz must be [start, stop]")
    a, b = [number(x, "band_ghz", 0.001, 600) for x in band]
    if not a < f < b:
        raise SpecError("band_ghz must strictly contain frequency_ghz")
    s["band_ghz"] = [a, b]
    z0 = s["impedance_ohm"] = number(s.get("impedance_ohm", 50), "impedance_ohm", 1, 1000)
    assumptions = s.setdefault("assumptions", [])
    if not isinstance(assumptions, list) or not all(isinstance(x, str) for x in assumptions):
        raise SpecError("assumptions must be a list of strings")
    if not isinstance(s.get("source_prompt", ""), str):
        raise SpecError("source_prompt must be a string")
    s.setdefault("source_prompt", "")
    sim = s.setdefault("simulation", {})
    keys(sim, ("max_passes", "min_passes", "min_converged_passes", "max_delta_s", "sweep_points",
               "air_margin_lambda", "surface_mesh_mm", "port_mesh_mm", "sweep_type",
               "verification_band_ghz", "linear_solver", "percent_refinement",
               "screening_only"), "simulation")
    for k, default, lo, hi in (("max_passes", 20, 2, 100), ("min_passes", 2, 1, 100),
                               ("sweep_points", 101, 3, 10001), ("min_converged_passes", 1, 1, 10)):
        v = sim.setdefault(k, default)
        if type(v) is not int or not lo <= v <= hi:
            raise SpecError("simulation.%s must be an integer in [%s, %s]" % (k, lo, hi))
    if sim["min_passes"] > sim["max_passes"]:
        raise SpecError("min_passes must not exceed max_passes")
    if sim["min_converged_passes"] >= sim["max_passes"]:
        raise SpecError("min_converged_passes must be less than max_passes")
    sim["max_delta_s"] = number(sim.get("max_delta_s", 0.02), "max_delta_s", 0.0001, 0.2)
    sim["air_margin_lambda"] = number(sim.get("air_margin_lambda", 0.25), "air_margin_lambda", 0.25, 5)
    for key in ("surface_mesh_mm", "port_mesh_mm"):
        if key in sim:
            sim[key] = number(sim[key], key, .01, 100)
    sim.setdefault("sweep_type", "Interpolating")
    if sim["sweep_type"] not in ("Interpolating", "Discrete"):
        raise SpecError("sweep_type must be Interpolating or Discrete")
    sim.setdefault("linear_solver", "Direct")
    if sim["linear_solver"] not in ("Direct", "Iterative"):
        raise SpecError("linear_solver must be Direct or Iterative")
    sim["percent_refinement"] = number(sim.get("percent_refinement", 30),
                                        "simulation.percent_refinement", 10, 50)
    sim.setdefault("screening_only", False)
    if type(sim["screening_only"]) is not bool:
        raise SpecError("simulation.screening_only must be a boolean")
    if sim["screening_only"] and "verification_band_ghz" not in sim:
        raise SpecError("Screening requires three real discrete verification frequencies")
    if "verification_band_ghz" in sim:
        v = sim["verification_band_ghz"]
        if not isinstance(v, list) or len(v) != 2:
            raise SpecError("verification_band_ghz must be [start, stop], defining 3 discrete check points")
        va, vb = [number(x, "verification_band_ghz", .001, 600) for x in v]
        if not a <= va < vb <= b:
            raise SpecError("Verification frequencies must lie within sweep band")
        sim["verification_band_ghz"] = [va, vb]
    metal = s.setdefault("metal", {"model": "pec"})
    keys(metal, ("model", "conductivity_s_per_m", "thickness_mm"), "metal")
    if metal.get("model") not in ("pec", "copper"):
        raise SpecError("metal.model must be pec or copper")
    if metal["model"] == "copper":
        if s["topology"] not in ("patch", "aperture_patch"):
            raise SpecError("Finite-conductivity sheets are only supported for patch topologies")
        metal["conductivity_s_per_m"] = number(metal.get("conductivity_s_per_m", 5.8e7), "conductivity", 1e5, 1e9)
        metal["thickness_mm"] = number(metal.get("thickness_mm", .035), "metal.thickness_mm", .001, 1)
    elif set(metal) != {"model"}:
        raise SpecError("PEC does not accept conductivity or thickness")
    targets = s.setdefault("targets", {})
    keys(targets, ("s11_db", "match_band_s11_db", "gain_dbi", "broadside_gain_dbi", "match_band_ghz",
                   "vswr_max", "vswr_db_max", "front_to_back_db", "cross_pol_isolation_db",
                   "radiation_efficiency_min"), "targets")
    if "vswr_db_max" in targets:
        targets["vswr_db_max"] = number(targets["vswr_db_max"], "targets.vswr_db_max", .01, 40)
        # AEDT's dB() uses 20*log10 for this amplitude-style quantity.
        # Preserve the user's dB requirement and its equivalent linear threshold.
        targets.setdefault("vswr_max", 10 ** (targets["vswr_db_max"] / 20))
    if "vswr_max" in targets:
        targets["vswr_max"] = number(targets["vswr_max"], "targets.vswr_max", 1.001, 100)
    vswr_limits = []
    if "vswr_max" in targets:
        vswr_limits.append(targets["vswr_max"])
    if "vswr_db_max" in targets:
        vswr_limits.append(10 ** (targets["vswr_db_max"] / 20))
    effective_limit = min(vswr_limits) if vswr_limits else None
    default_s11 = (20 * math.log10((effective_limit - 1) / (effective_limit + 1))
                   if effective_limit is not None else -10)
    targets["s11_db"] = number(targets.get("s11_db", default_s11), "targets.s11_db", -100, -0.01)
    if "match_band_ghz" in targets:
        targets["match_band_s11_db"] = number(
            targets.get("match_band_s11_db", targets["s11_db"]),
            "targets.match_band_s11_db", -100, -0.01)
    if "gain_dbi" in targets:
        targets["gain_dbi"] = number(targets["gain_dbi"], "targets.gain_dbi", -50, 60)
    for key in ("broadside_gain_dbi", "front_to_back_db", "cross_pol_isolation_db"):
        if key in targets:
            targets[key] = number(targets[key], "targets." + key, -50, 100)
    if "radiation_efficiency_min" in targets:
        targets["radiation_efficiency_min"] = number(
            targets["radiation_efficiency_min"], "targets.radiation_efficiency_min", 0, 1)
    if "match_band_ghz" in targets:
        match = targets["match_band_ghz"]
        if not isinstance(match, list) or len(match) != 2:
            raise SpecError("targets.match_band_ghz must be [start, stop]")
        ma, mb = [number(x, "targets.match_band_ghz", 0.001, 600) for x in match]
        if not a <= ma < mb <= b:
            raise SpecError("Target match band must be inside the sweep band")
        targets["match_band_ghz"] = [ma, mb]
    wl = C_MM_GHZ / f
    overrides = s.get("dimensions_mm", {})
    if not isinstance(overrides, dict):
        raise SpecError("dimensions_mm must be an object")
    if s["topology"] in ("patch", "aperture_patch"):
        sub = s.setdefault("substrate", {})
        substrate_keys = ("epsilon_r", "loss_tangent", "thickness_mm", "radiator_thickness_mm")
        keys(sub, substrate_keys if s["topology"] == "aperture_patch" else substrate_keys[:3], "substrate")
        if s["topology"] == "aperture_patch":
            for dimension, property_name in (("feed_sub_h", "thickness_mm"),
                                             ("patch_sub_h", "radiator_thickness_mm")):
                if dimension in overrides:
                    actual = number(overrides[dimension], "dimensions_mm." + dimension, .001, 100)
                    if property_name in sub and not math.isclose(
                            number(sub[property_name], "substrate." + property_name, .001, 100),
                            actual, rel_tol=1e-9, abs_tol=1e-9):
                        raise SpecError("Conflicting substrate and dimensions_mm thickness: " + dimension)
                    sub[property_name] = actual
        er = sub["epsilon_r"] = number(sub.get("epsilon_r", 4.4), "epsilon_r", 1.01, 100)
        sub["loss_tangent"] = number(sub.get("loss_tangent", 0.02), "loss_tangent", 0, 1)
        h = sub["thickness_mm"] = number(sub.get("thickness_mm", 1.6), "thickness_mm", 0.001, 100)
        radiator_h = (number(sub.get("radiator_thickness_mm", 1.6),
                             "substrate.radiator_thickness_mm", 0.001, 100)
                      if s["topology"] == "aperture_patch" else h)
        if s["topology"] == "aperture_patch":
            sub["radiator_thickness_mm"] = radiator_h
        # An explicitly wider radiator changes effective permittivity and edge
        # extension. Synthesize the missing length from the actual width.
        w = number(overrides.get("patch_width", wl / 2 * math.sqrt(2 / (er + 1))),
                   "dimensions_mm.patch_width", .0001, 1e6)
        ee = (er + 1) / 2 + (er - 1) / 2 / math.sqrt(1 + 12 * radiator_h / w)
        dl = 0.412 * radiator_h * ((ee + 0.3) * (w / radiator_h + 0.264)) / ((ee - 0.258) * (w / radiator_h + 0.8))
        length = wl / (2 * math.sqrt(ee)) - 2 * dl
        if length <= 0:
            raise SpecError("Substrate is too thick for the patch synthesis formula")
        if s["topology"] == "aperture_patch":
            dims = {"patch_width": w, "patch_length": length,
                    "board_width": max(w + 0.3 * wl, 0.62 * wl),
                    "board_length": max(length + 0.4 * wl, 0.62 * wl),
                    "feed_width": microstrip_width(z0, er, h),
                    "slot_length": 0.15 * wl, "slot_width": 1.5,
                    "feed_stub_length": 0.25 * wl / math.sqrt(
                        (er + 1) / 2 + (er - 1) / 2 / math.sqrt(
                            1 + 12 * h / microstrip_width(z0, er, h))) - .75,
                    "feed_sub_h": h, "patch_sub_h": radiator_h}
        else:
            dims = {"patch_width": w, "patch_length": length,
                    "board_width": w + max(12 * h, wl * 0.12),
                    "board_length": length + max(12 * h, wl * 0.20),
                    "feed_width": microstrip_width(z0, er, h),
                    "inset_depth": length * 0.30, "inset_gap": max(0.1, h * 0.2)}
        extra_dimensions = ("transformer_width", "transformer_length") if s["topology"] == "aperture_patch" else ()
        keys(overrides, tuple(dims) + extra_dimensions, "dimensions_mm")
        if s["topology"] == "aperture_patch" and any(key in overrides for key in extra_dimensions):
            if not all(key in overrides for key in extra_dimensions):
                raise SpecError("A printed transformer requires both transformer_width and transformer_length")
        dims.update(overrides)
        dims = {k: number(v, "dimensions_mm." + k, 0.0001, 1e6) for k, v in dims.items()}
        if not dims["board_width"] > dims["patch_width"] or not dims["board_length"] > dims["patch_length"]:
            raise SpecError("Board must be larger than patch in both axes")
        if s["topology"] == "aperture_patch":
            if dims["slot_length"] >= dims["board_width"] or dims["slot_width"] >= dims["board_length"]:
                raise SpecError("Ground aperture must fit inside the finite ground plane")
            if dims["feed_width"] >= dims["slot_length"] or dims["feed_sub_h"] <= 0 or dims["patch_sub_h"] <= 0:
                raise SpecError("Feed, aperture, and dielectric stack dimensions are not physically valid")
            if dims["feed_stub_length"] + dims["slot_width"] / 2 >= dims["board_length"] / 2:
                raise SpecError("Feed open stub must terminate inside the board")
            if "transformer_width" in dims:
                if (not dims["feed_width"] < dims["transformer_width"] < dims["board_width"]
                        or dims["transformer_length"] + dims["slot_width"] / 2 >= dims["board_length"] / 2):
                    raise SpecError("Printed transformer must be wider than the feed and fit before the ground aperture")
                assumptions.append("Printed microstrip impedance transformer before the aperture; the physical port remains at the same board edge and keeps its specified reference impedance.")
            assumptions.append("Single aperture-coupled rectangular patch: bottom feed substrate, slotted ground, upper radiator substrate; common nominal FR4 properties.")
            assumptions.append("Centered transverse ground slot and open-ended 50-ohm microstrip stub are initial dimensions; full-wave tuning is required.")
        elif metal["model"] == "pec":
            if dims["feed_width"] + 2 * dims["inset_gap"] >= dims["patch_width"]:
                raise SpecError("Feed and inset slots must fit inside patch width")
            if dims["inset_depth"] >= dims["patch_length"] / 2:
                raise SpecError("inset_depth must be less than half patch_length")
            assumptions.append("Rectangular inset-fed patch; PEC sheets; quasi-static dimensions and heuristic inset require EM tuning.")
        else:
            if dims["feed_width"] + 2 * dims["inset_gap"] >= dims["patch_width"]:
                raise SpecError("Feed and inset slots must fit inside patch width")
            if dims["inset_depth"] >= dims["patch_length"] / 2:
                raise SpecError("inset_depth must be less than half patch_length")
            assumptions.append("Rectangular inset-fed patch; finite-conductivity smooth copper sheets; no roughness, connectors or manufacturing tolerances.")
        if s["topology"] == "aperture_patch" and metal["model"] == "copper":
            assumptions.append("All patch, slotted-ground, and feed sheets use finite-conductivity smooth copper.")
        if radiator_h > wl / (20 * math.sqrt(er)):
            assumptions.append("Substrate is electrically thick; the initial patch formula has limited accuracy.")
    else:
        if "substrate" in s:
            raise SpecError("substrate is only supported for patch")
        if s["topology"] == "dipole":
            dims = {"total_length": 0.47 * wl, "wire_radius": wl / 400, "feed_gap": wl / 200}
        else:
            dims = {"rod_length": 0.235 * wl, "wire_radius": wl / 400,
                    "feed_gap": wl / 200, "ground_width": wl * 0.75, "ground_length": wl * 0.75}
        keys(overrides, dims, "dimensions_mm")
        dims.update(overrides)
        dims = {k: number(v, "dimensions_mm." + k, 0.0001, 1e6) for k, v in dims.items()}
        length_key = "total_length" if s["topology"] == "dipole" else "rod_length"
        if dims["feed_gap"] >= dims[length_key] / 10 or dims["wire_radius"] >= dims[length_key] / 10:
            raise SpecError("Feed gap and wire radius must be small relative to antenna length")
        if s["topology"] == "monopole" and min(dims["ground_width"], dims["ground_length"]) <= 2 * dims["wire_radius"]:
            raise SpecError("Ground must extend beyond the rod diameter")
        assumptions.append("PEC cylindrical radiator with lumped feed; dimensions are initial estimates and need EM tuning.")
    assumptions.append("Air clearance is referenced to the lowest sweep frequency; radiation boundary, one driven-modal port.")
    s["assumptions"] = list(dict.fromkeys(assumptions))
    s["dimensions_mm"] = dims
    return s


def normalize_cpw_slot(raw):
    """Normalize a CPW-fed slot while reusing the common frequency/target contract."""
    keys(raw, ("schema_version", "name", "topology", "frequency_ghz", "band_ghz",
               "impedance_ohm", "substrate", "dimensions_mm", "simulation",
               "targets", "assumptions", "source_prompt", "metal"), "spec")
    dimensions = raw.get("dimensions_mm", {})
    if not isinstance(dimensions, dict):
        raise SpecError("dimensions_mm must be an object")
    dimension_names = ("board_width", "board_length", "feed_width", "feed_gap",
                       "slot_width", "slot_length", "feed_stub_length",
                       "cpw_feed_extension")
    keys(dimensions, dimension_names, "dimensions_mm")
    substrate = copy.deepcopy(raw.get("substrate", {}))
    keys(substrate, ("epsilon_r", "loss_tangent", "thickness_mm"), "substrate")
    metal = copy.deepcopy(raw.get("metal", {"model": "pec"}))
    keys(metal, ("model", "conductivity_s_per_m", "thickness_mm"), "metal")
    if metal.get("model", "pec") not in ("pec", "copper"):
        raise SpecError("metal.model must be pec or copper")
    if metal.get("model", "pec") == "pec" and set(metal) - {"model"}:
        raise SpecError("PEC does not accept conductivity or thickness")

    # The common contract (frequency, sweep, solver, target and report checks)
    # is topology-independent. Normalize it with a harmless wire placeholder,
    # then replace its physical substrate and dimensions below.
    common = copy.deepcopy(raw)
    common["topology"] = "dipole"
    common.pop("substrate", None)
    common.pop("metal", None)
    common.pop("dimensions_mm", None)
    spec = normalize(common)
    spec["topology"] = "cpw_slot"

    sub = {
        "epsilon_r": number(substrate.get("epsilon_r", 4.4), "epsilon_r", 1.01, 100),
        "loss_tangent": number(substrate.get("loss_tangent", 0.02), "loss_tangent", 0, 1),
        "thickness_mm": number(substrate.get("thickness_mm", 1.6), "thickness_mm", .001, 100),
    }
    defaults = {
        "board_width": 60.0,
        "board_length": 55.0,
        "feed_width": 3.0,
        "feed_gap": 0.30,
        "slot_width": 28.0,
        "slot_length": 24.0,
        "feed_stub_length": 9.0,
        "cpw_feed_extension": 12.0,
    }
    dims = {key: number(dimensions.get(key, value), "dimensions_mm." + key, .0001, 1e6)
            for key, value in defaults.items()}
    if dims["board_width"] <= dims["slot_width"] + 2 * (dims["feed_width"] + 2 * dims["feed_gap"]):
        raise SpecError("Board must leave finite ground outside the slot and CPW feed")
    if dims["board_length"] <= dims["slot_length"] + 2 * dims["feed_stub_length"]:
        raise SpecError("Board must leave room for the slot and feed launch")
    if dims["feed_width"] + 2 * dims["feed_gap"] >= dims["slot_width"]:
        raise SpecError("CPW feed and gaps must fit within the wide slot")
    if dims["feed_stub_length"] >= dims["slot_length"]:
        raise SpecError("Feed stub must terminate inside the slot aperture")
    if dims["cpw_feed_extension"] < 5 * sub["thickness_mm"]:
        raise SpecError("CPW feed extension must be at least five substrate thicknesses for a uniform port section")

    if metal.get("model", "pec") == "copper":
        normalized_metal = {
            "model": "copper",
            "conductivity_s_per_m": number(metal.get("conductivity_s_per_m", 5.8e7),
                                             "conductivity", 1e5, 1e9),
            "thickness_mm": number(metal.get("thickness_mm", .035),
                                   "metal.thickness_mm", .001, 1),
        }
        spec["metal"] = normalized_metal
    else:
        spec["metal"] = {"model": "pec"}
    spec["substrate"] = sub
    spec["dimensions_mm"] = dims
    assumptions = [x for x in raw.get("assumptions", []) if isinstance(x, str)]
    assumptions.extend([
        "Single-layer CPW-fed rectangular wide-slot antenna on a finite dielectric board; no patch radiator.",
        "The CPW center strip terminates inside the slot as a tuning stub; slot, feed and board dimensions are starting values requiring full-wave assessment.",
        "The uniform CPW feed and ground conductors extend beyond the original board edge to a compact wave-port reference plane.",
        "CPW gap and finite-ground geometry are explicitly modeled; connector launch and fabrication tolerances are excluded.",
    ])
    if spec["metal"]["model"] == "copper":
        assumptions.append("Smooth finite-conductivity copper sheets; copper roughness is excluded.")
    spec["assumptions"] = list(dict.fromkeys(assumptions))
    return spec


def from_prompt(prompt):
    """A deliberately narrow offline shorthand; the skill handles unrestricted language."""
    low = prompt.lower()
    if any(x in low for x in ("阵列", "array", "mimo", "八木", "yagi", "喇叭", "horn", "螺旋",
                              "helix", "vivaldi", "维瓦尔第", "开槽", "slot", "孔径耦合",
                              "aperture", "双频", "多频", "圆极化")):
        raise SpecError("This topology/requirement needs the skill's custom-design workflow; do not substitute a built-in template")
    kinds = []
    for kind, aliases in (("patch", ("贴片", "微带", "patch")),
                          ("dipole", ("偶极", "dipole")), ("monopole", ("单极", "monopole"))):
        if any(x in low for x in aliases):
            kinds.append(kind)
    if len(kinds) != 1:
        raise SpecError("State exactly one supported type: patch/贴片, dipole/偶极子, monopole/单极子")
    matches = re.findall(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(ghz|mhz|khz|吉赫兹|兆赫兹)", low)
    values = [float(v) * {"ghz": 1, "mhz": .001, "khz": .000001, "吉赫兹": 1, "兆赫兹": .001}[u]
              for v, u in matches]
    if len(values) != 1:
        raise SpecError("Offline shorthand requires one explicit frequency, e.g. 2.45 GHz; use JSON/skill for frequency bands")
    # Refuse text we cannot reliably map rather than silently dropping constraints.
    numeric = re.sub(r"(?<![\d.])\d+(?:\.\d+)?\s*(ghz|mhz|khz|吉赫兹|兆赫兹)", "", low)
    numeric = re.sub(r"(fr[\s-]?4|rogers\s*4003c?|rogers\s*4350b?)", "", numeric)
    numeric = re.sub(r"\d+(?:\.\d+)?\s*(?:mm|毫米|ohms?|欧姆|Ω|dbi|db)", "", numeric)
    if re.search(r"\d", numeric):
        raise SpecError("Unrecognized numeric requirement; use the skill to produce an explicit JSON specification")
    if re.search(r"\d+(?:\.\d+)?\s*(?:mm|毫米|ohms?|欧姆|ω|dbi|db)", low):
        raise SpecError("Dimensions, impedance and performance targets require JSON/skill to avoid ambiguous parsing")
    raw = {"name": kinds[0].capitalize() + "_" + str(values[0]).replace(".", "p") + "GHz",
           "topology": kinds[0], "frequency_ghz": values[0], "source_prompt": prompt,
           "assumptions": ["Offline shorthand interprets topology, one frequency, and known substrate names only."]}
    if kinds[0] == "patch":
        if re.search(r"4003", low):
            raw["substrate"] = {"epsilon_r": 3.55, "loss_tangent": .0027, "thickness_mm": .813}
        elif re.search(r"4350", low):
            raw["substrate"] = {"epsilon_r": 3.66, "loss_tangent": .0037, "thickness_mm": .762}
        else:
            raw["substrate"] = {"epsilon_r": 4.4, "loss_tangent": .02, "thickness_mm": 1.6}
        raw["assumptions"].append("Substrate constants and thickness are nominal defaults, not supplier tolerances.")
    return normalize(raw)
