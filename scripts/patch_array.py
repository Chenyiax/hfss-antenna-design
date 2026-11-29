"""Specification and deterministic feed layout for the first corporate-fed patch array."""
import copy
import math


def normalize_patch_array(raw):
    from specification import C_MM_GHZ, SpecError, microstrip_width, normalize, number

    allowed = ("schema_version", "name", "topology", "frequency_ghz", "band_ghz",
               "impedance_ohm", "substrate", "dimensions_mm", "simulation",
               "targets", "assumptions", "source_prompt", "metal", "array")
    extra = set(raw) - set(allowed)
    if extra:
        raise SpecError("Unknown spec keys: %s" % ", ".join(sorted(extra)))

    array_raw = copy.deepcopy(raw.get("array", {}))
    if not isinstance(array_raw, dict):
        raise SpecError("array must be an object")
    array_keys = ("rows", "cols", "spacing_x_mm", "spacing_y_mm", "feed_network",
                  "amplitude_weights", "phase_deg", "patch_center_y_mm",
                  "root_split_y_mm", "second_split_y_mm", "feed_y_mm",
                  "transformer_length_mm", "line_width_50_ohm_mm",
                  "line_width_70_71_ohm_mm", "root_trunk_width_mm",
                  "element_centers_x_mm")
    unknown = set(array_raw) - set(array_keys)
    if unknown:
        raise SpecError("Unknown array keys: %s" % ", ".join(sorted(unknown)))
    rows, cols = array_raw.get("rows", 1), array_raw.get("cols", 4)
    if type(rows) is not int or type(cols) is not int or rows != 1 or cols != 4:
        raise SpecError("Initial patch_array release supports exactly rows=1, cols=4")
    if array_raw.get("feed_network", "corporate_equal") != "corporate_equal":
        raise SpecError("Initial patch_array release supports feed_network=corporate_equal only")
    weights = array_raw.get("amplitude_weights", [1, 1, 1, 1])
    phases = array_raw.get("phase_deg", [0, 0, 0, 0])
    if not isinstance(weights, list) or len(weights) != 4:
        raise SpecError("array.amplitude_weights must contain four values")
    if not isinstance(phases, list) or len(phases) != 4:
        raise SpecError("array.phase_deg must contain four values")
    weights = [number(value, "array.amplitude_weights", 0.0001, 100) for value in weights]
    phases = [number(value, "array.phase_deg", -3600, 3600) for value in phases]
    if any(not math.isclose(value, weights[0], rel_tol=1e-9, abs_tol=1e-9) for value in weights):
        raise SpecError("Initial corporate feed requires equal amplitude weights")
    if any(not math.isclose(value, phases[0], rel_tol=0, abs_tol=1e-9) for value in phases):
        raise SpecError("Initial corporate feed requires equal phase weights")
    if any(not math.isclose(value % 360, 0, rel_tol=0, abs_tol=1e-9) for value in phases):
        raise SpecError("Initial corporate feed is in-phase only")

    common = copy.deepcopy(raw)
    common.pop("array", None)
    common["topology"] = "patch"
    common["dimensions_mm"] = copy.deepcopy(raw.get("dimensions_mm", {}))
    if not isinstance(common["dimensions_mm"], dict):
        raise SpecError("dimensions_mm must be an object")
    common["dimensions_mm"].setdefault("board_width", 230.0)
    common["dimensions_mm"].setdefault("board_length", 180.0)
    spec = normalize(common)
    spec["topology"] = "patch_array"
    spec["metal"] = copy.deepcopy(raw.get("metal", {
        "model": "copper", "conductivity_s_per_m": 5.8e7, "thickness_mm": 0.035}))
    if spec["metal"].get("model") != "copper":
        raise SpecError("patch_array requires finite-conductivity copper for feed-loss and efficiency evaluation")
    spec["metal"]["conductivity_s_per_m"] = number(
        spec["metal"].get("conductivity_s_per_m", 5.8e7), "metal.conductivity_s_per_m", 1e5, 1e9)
    spec["metal"]["thickness_mm"] = number(
        spec["metal"].get("thickness_mm", 0.035), "metal.thickness_mm", 0.001, 1)
    dims = spec["dimensions_mm"]
    wl = C_MM_GHZ / spec["frequency_ghz"]
    spacing_x = number(array_raw.get("spacing_x_mm", 0.474 * wl),
                       "array.spacing_x_mm", 0.01, 1e5)
    spacing_y = number(array_raw.get("spacing_y_mm", 0), "array.spacing_y_mm", 0, 1e5)
    if not math.isclose(spacing_y, 0, abs_tol=1e-12):
        raise SpecError("A single-row array requires spacing_y_mm=0")
    span_x = 3 * spacing_x + dims["patch_width"]
    if dims["board_width"] < span_x + 12:
        raise SpecError("Finite board must extend at least 6 mm beyond the outer patch edges")
    if dims["board_length"] < dims["patch_length"] + 80:
        raise SpecError("Board length must leave room for the corporate feed below the patches")
    if dims["patch_width"] >= spacing_x:
        raise SpecError("Adjacent patch elements overlap at the requested spacing")

    feed_width_50 = microstrip_width(spec["impedance_ohm"], spec["substrate"]["epsilon_r"],
                                     spec["substrate"]["thickness_mm"])
    feed_width_70 = microstrip_width(70.710678, spec["substrate"]["epsilon_r"],
                                     spec["substrate"]["thickness_mm"])
    u70 = feed_width_70 / spec["substrate"]["thickness_mm"]
    effective_er_70 = ((spec["substrate"]["epsilon_r"] + 1) / 2
                       + (spec["substrate"]["epsilon_r"] - 1) / 2
                       / math.sqrt(1 + 12 / u70))
    if u70 < 1:
        effective_er_70 += 0.04 * (1 - u70) ** 2
    dimensions = dims
    center_y = number(array_raw.get("patch_center_y_mm", 35.0),
                      "array.patch_center_y_mm", -1e5, 1e5)
    root_y = number(array_raw.get("root_split_y_mm", -65.0),
                    "array.root_split_y_mm", -1e5, 1e5)
    second_y = number(array_raw.get("second_split_y_mm", -25.0),
                      "array.second_split_y_mm", -1e5, 1e5)
    synthesized_transformer_mm = (
        C_MM_GHZ / spec["frequency_ghz"] / (4 * math.sqrt(effective_er_70)))
    transformer_mm = number(
        array_raw.get("transformer_length_mm", synthesized_transformer_mm),
        "array.transformer_length_mm", .0001, 1e5)
    feed_width_50 = number(
        array_raw.get("line_width_50_ohm_mm", feed_width_50),
        "array.line_width_50_ohm_mm", .0001, 1e5)
    feed_width_70 = number(
        array_raw.get("line_width_70_71_ohm_mm", feed_width_70),
        "array.line_width_70_71_ohm_mm", .0001, 1e5)
    if feed_width_70 >= feed_width_50:
        raise SpecError("The higher-impedance transformer line must be narrower than the 50-ohm line")
    root_trunk_width = number(
        array_raw.get("root_trunk_width_mm", feed_width_50),
        "array.root_trunk_width_mm", .0001, 1e5)
    if root_trunk_width >= dimensions["patch_width"]:
        raise SpecError("array.root_trunk_width_mm must fit inside the finite board and patch scale")
    if transformer_mm >= spacing_x / 2:
        raise SpecError("array.transformer_length_mm must be less than half the element spacing")
    requested_dimensions = raw.get("dimensions_mm", {})
    if ("feed_width" in requested_dimensions
            and not math.isclose(dimensions["feed_width"], feed_width_50,
                                 rel_tol=1e-9, abs_tol=1e-9)):
        raise SpecError("dimensions_mm.feed_width must equal array.line_width_50_ohm_mm")
    dimensions["feed_width"] = feed_width_50
    inset_depth = (dimensions["inset_depth"] if "inset_depth" in requested_dimensions
                   else dimensions["patch_length"] * 0.333)
    inset_gap = (dimensions["inset_gap"] if "inset_gap" in requested_dimensions
                 else max(0.15, spec["substrate"]["thickness_mm"] * 0.2))
    if inset_depth >= dimensions["patch_length"] / 2:
        raise SpecError("dimensions_mm.inset_depth must be less than half patch_length")
    dimensions["inset_depth"] = inset_depth
    dimensions["inset_gap"] = inset_gap
    if feed_width_50 + 2 * dimensions["inset_gap"] >= dimensions["patch_width"]:
        raise SpecError("Patch inset feed does not fit the element width")
    feed_y = center_y - dimensions["patch_length"] / 2 + inset_depth
    if "feed_y_mm" in array_raw and not math.isclose(
            number(array_raw["feed_y_mm"], "array.feed_y_mm", -1e5, 1e5),
            feed_y, rel_tol=1e-9, abs_tol=1e-9):
        raise SpecError("array.feed_y_mm conflicts with the synthesized patch inset feed point")
    expected_centers = [(-1.5 + index) * spacing_x for index in range(4)]
    if "element_centers_x_mm" in array_raw:
        actual_centers = array_raw["element_centers_x_mm"]
        if (not isinstance(actual_centers, list) or len(actual_centers) != 4
                or any(not math.isclose(number(value, "array.element_centers_x_mm", -1e5, 1e5),
                                        expected, rel_tol=1e-9, abs_tol=1e-9)
                       for value, expected in zip(actual_centers, expected_centers))):
            raise SpecError("array.element_centers_x_mm conflicts with rows, cols and spacing")
    if (root_y <= -dimensions["board_length"] / 2
            or feed_y >= dimensions["board_length"] / 2
            or center_y + dimensions["patch_length"] / 2 >= dimensions["board_length"] / 2):
        raise SpecError("Array feed tree or patch elements extend beyond the finite board")

    spec["array"] = {
        "rows": 1, "cols": 4, "spacing_x_mm": spacing_x, "spacing_y_mm": 0.0,
        "feed_network": "corporate_equal", "amplitude_weights": weights,
        "phase_deg": phases, "patch_center_y_mm": center_y,
        "root_split_y_mm": root_y, "second_split_y_mm": second_y, "feed_y_mm": feed_y,
        "transformer_length_mm": transformer_mm,
        "line_width_50_ohm_mm": feed_width_50,
        "line_width_70_71_ohm_mm": feed_width_70,
        "root_trunk_width_mm": root_trunk_width,
        "element_centers_x_mm": expected_centers,
    }
    dims["board_width"] = number(dimensions["board_width"], "dimensions_mm.board_width", 0.0001, 1e6)
    spec["dimensions_mm"] = dimensions
    spec["assumptions"].extend([
        "Single-row 1x4 rectangular patch array; broadside beam toward global +Z.",
        "One external 50-ohm port drives a physical equal-amplitude, in-phase corporate microstrip tree.",
        "Two-level 70.71-ohm quarter-wave transformer sections are initial impedance-matching values; tee discontinuities and patch coupling require full-wave assessment.",
        "All four geometric feed paths are equal length; this is not a substitute for extracted HFSS element-current amplitude/phase verification.",
        "Smooth finite-conductivity copper and nominal homogeneous FR4 are modeled; connector launch, copper roughness and manufacturing tolerances are excluded.",
    ])
    spec["assumptions"] = list(dict.fromkeys(spec["assumptions"]))
    return spec


def feed_segments(spec):
    """Return orthogonal copper strip centerline segments with their design impedance."""
    array = spec["array"]
    pitch = array["spacing_x_mm"]
    x_centers = array["element_centers_x_mm"]
    root_y = array["root_split_y_mm"]
    second_y = array["second_split_y_mm"]
    feed_y = array["feed_y_mm"]
    transformer = array["transformer_length_mm"]
    segments = []

    def add(name, start, end, impedance, width=None):
        segments.append({"name": name, "start": list(start), "end": list(end),
                         "impedance_ohm": impedance,
                         "width_mm": width})

    board_bottom = -spec["dimensions_mm"]["board_length"] / 2
    add("PortTrunk", (0, board_bottom), (0, root_y), 50.0,
        array.get("root_trunk_width_mm", array["line_width_50_ohm_mm"]))
    for side, center in (("L", -pitch), ("R", pitch)):
        transformer_x = transformer if side == "R" else -transformer
        add("RootBranch%sTransformer" % side,
            (0, root_y), (transformer_x, root_y), 70.710678)
        add("RootBranch%sHorizontal" % side,
            (transformer_x, root_y), (center, root_y), 50.0)
        add("RootBranch%sVertical" % side, (center, root_y), (center, second_y), 50.0)
        pair = range(0, 2) if side == "L" else range(2, 4)
        for element_index in pair:
            target_x = x_centers[element_index]
            tag = "Element%d" % (element_index + 1)
            direction = 1 if target_x > center else -1
            transformer_end = center + direction * transformer
            add(tag + "Transformer", (center, second_y), (transformer_end, second_y), 70.710678)
            add(tag + "Horizontal", (transformer_end, second_y), (target_x, second_y), 50.0)
            add(tag + "Vertical", (target_x, second_y), (target_x, feed_y), 50.0)
    return segments


def path_lengths(spec):
    """Calculate the equal geometric feed-path lengths from port plane to each patch."""
    array = spec["array"]
    dims = spec["dimensions_mm"]
    pitch = array["spacing_x_mm"]
    board_bottom = -dims["board_length"] / 2
    trunk = array["root_split_y_mm"] - board_bottom
    first = pitch + array["second_split_y_mm"] - array["root_split_y_mm"]
    second = pitch / 2 + array["feed_y_mm"] - array["second_split_y_mm"]
    return [trunk + first + second for _ in range(4)]
