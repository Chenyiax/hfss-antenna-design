"""Contract for a single-port quadrature-fed aperture-coupled stacked patch."""
import copy
import math


def normalize_cp(raw):
    from specification import keys, number, normalize, microstrip_width, SpecError
    keys(raw, ("schema_version", "name", "topology", "frequency_ghz", "band_ghz",
               "impedance_ohm", "layers", "dimensions_mm", "simulation", "targets",
               "assumptions", "source_prompt", "metal", "limits", "mirror_x", "diagnostic_two_port",
               "feed_network", "isolation_ohm", "back_supports", "aperture_layout",
               "stub_termination", "branch_transformer"), "stacked_cp")
    raw = copy.deepcopy(raw)
    layers = raw.get("layers", {})
    keys(layers, ("feed", "lower", "upper", "support"), "layers")
    defaults = {"feed": (2.2, .0009, .787), "lower": (2.2, .0009, .508),
                "upper": (2.2, .0009, .508), "support": (2.1, .0002, None)}
    for label, (er, loss, h) in defaults.items():
        material = layers.setdefault(label, {})
        keys(material, ("epsilon_r", "loss_tangent", "thickness_mm", "source", "name"), label)
        material["epsilon_r"] = number(material.get("epsilon_r", er), label + ".epsilon_r", 1, 30)
        material["loss_tangent"] = number(material.get("loss_tangent", loss), label + ".loss_tangent", 0, .1)
        if h is not None:
            material["thickness_mm"] = number(material.get("thickness_mm", h), label + ".thickness_mm", .05, 5)
        elif "thickness_mm" in material:
            raise SpecError("Support height follows the actual stack, not thickness_mm")
        for key in ("source", "name"):
            if key in material and not isinstance(material[key], str):
                raise SpecError(label + "." + key + " must be text")
    sim = copy.deepcopy(raw.get("simulation", {}))
    cp_sim = {}
    for key in ("verification_points", "far_field_step_ghz", "screening_center_only"):
        if key in sim:
            cp_sim[key] = sim.pop(key)
    n = cp_sim.get("verification_points", 5)
    if type(n) is not int or not 5 <= n <= 101 or n % 2 != 1:
        raise SpecError("verification_points must be an odd integer from 5 to 101")
    cp_sim["verification_points"] = n
    cp_sim["far_field_step_ghz"] = number(cp_sim.get("far_field_step_ghz", .005),
                                        "far_field_step_ghz", .001, .025)
    cp_sim.setdefault("screening_center_only", False)
    if type(cp_sim["screening_center_only"]) is not bool:
        raise SpecError("screening_center_only must be boolean")
    if cp_sim["screening_center_only"] and not sim.get("screening_only", False):
        raise SpecError("Center-only studies must be explicitly screening_only")
    targets = copy.deepcopy(raw.get("targets", {}))
    custom = ("band_vswr_db_max", "rhcp_gain_dbi", "band_rhcp_gain_dbi", "axial_ratio_db_max",
              "band_axial_ratio_db_max", "radiation_efficiency_min", "band_radiation_efficiency_min",
              "band_front_to_back_db")
    keys(targets, custom + ("vswr_db_max", "vswr_max", "s11_db", "match_band_ghz",
                           "match_band_s11_db", "front_to_back_db"), "stacked_cp targets")
    extra = {key: targets.pop(key) for key in custom if key in targets}
    if "band_vswr_db_max" in extra:
        limit = number(extra["band_vswr_db_max"], "band_vswr_db_max", .01, 40)
        rho = (10 ** (limit / 20) - 1) / (10 ** (limit / 20) + 1)
        equivalent = 20 * math.log10(rho)
        targets["match_band_s11_db"] = min(targets.get("match_band_s11_db", equivalent), equivalent)
    proxy = {k: v for k, v in raw.items() if k not in (
        "layers", "limits", "dimensions_mm", "targets", "mirror_x", "diagnostic_two_port",
        "feed_network", "isolation_ohm", "back_supports", "aperture_layout", "stub_termination",
        "branch_transformer")}
    proxy.update(topology="aperture_patch", simulation=sim, targets=targets,
                 substrate={"epsilon_r": layers["feed"]["epsilon_r"],
                            "loss_tangent": layers["feed"]["loss_tangent"],
                            "thickness_mm": layers["feed"]["thickness_mm"],
                            "radiator_thickness_mm": 1.6})
    spec = normalize(proxy)
    spec["topology"] = "stacked_cp"
    spec.pop("substrate")
    spec["layers"] = layers
    spec["simulation"].update(cp_sim)
    if "verification_band_ghz" not in spec["simulation"]:
        raise SpecError("stacked_cp requires verification_band_ghz")
    for key, value in extra.items():
        lo, hi = ((0, 1) if "efficiency" in key else
                  ((.01, 40) if "vswr" in key else ((0, 40) if "axial" in key else (-30, 60))))
        spec["targets"][key] = number(value, key, lo, hi)
    spec["mirror_x"] = raw.get("mirror_x", False)
    if type(spec["mirror_x"]) is not bool:
        raise SpecError("mirror_x must be boolean")
    spec["diagnostic_two_port"] = raw.get("diagnostic_two_port", False)
    if type(spec["diagnostic_two_port"]) is not bool:
        raise SpecError("diagnostic_two_port must be boolean")
    if spec["diagnostic_two_port"] and (spec["mirror_x"] or not cp_sim["screening_center_only"]):
        raise SpecError("Two-port diagnostics require center-only screening and unmirrored geometry")
    spec["feed_network"] = raw.get("feed_network", "t_split")
    if spec["feed_network"] not in ("t_split", "branchline"):
        raise SpecError("feed_network must be t_split or branchline")
    if spec["diagnostic_two_port"] and spec["feed_network"] != "t_split":
        raise SpecError("Two-port diagnostics bypass the physical power divider")
    spec["isolation_ohm"] = number(raw.get("isolation_ohm", 50), "isolation_ohm", 5, 500)
    spec["back_supports"] = raw.get("back_supports", False)
    if type(spec["back_supports"]) is not bool:
        raise SpecError("back_supports must be boolean")
    spec["aperture_layout"] = raw.get("aperture_layout", "crossed")
    if spec["aperture_layout"] not in ("crossed", "separated"):
        raise SpecError("aperture_layout must be crossed or separated")
    spec["stub_termination"] = raw.get("stub_termination", "open")
    if spec["stub_termination"] not in ("open", "short"):
        raise SpecError("stub_termination must be open or short")
    spec["branch_transformer"] = raw.get("branch_transformer", False)
    if type(spec["branch_transformer"]) is not bool:
        raise SpecError("branch_transformer must be boolean")
    if spec["branch_transformer"] and spec["feed_network"]=="t_split" and not spec["diagnostic_two_port"]:
        raise SpecError("Branch transformers currently require the branchline network or diagnostic feeders")
    scale = 2.45 / spec["frequency_ghz"]
    dims = dict(board_width=100*scale, board_length=100*scale, lower_side=48*scale,
                upper_side=47*scale, lower_cut=0, upper_cut=0, lower_gap=5.5*scale,
                upper_gap=3*scale, reflector_gap=4*scale, slot_length=34*scale,
                slot_width=1.5*scale, slot_displacement=0, feed_offset=11*scale, junction_offset=30*scale,
                stub_length=8*scale, stub_bend=0, stub_pitch=0, branch_width=1.5*scale, phase_extra=0,
                transformer_width=2.4*scale, transformer_length=8*scale,
                branch_transformer_width=8*scale, branch_transformer_length=21*scale,
                support_side=3*scale, support_offset=43*scale)
    feed_h = layers["feed"]["thickness_mm"]
    feed_er = layers["feed"]["epsilon_r"]
    zref = spec["impedance_ohm"]
    wh = microstrip_width(zref/math.sqrt(2), feed_er, feed_h)
    wv = microstrip_width(zref, feed_er, feed_h)
    def quarter(w):
        ee = (feed_er+1)/2+(feed_er-1)/2/math.sqrt(1+12*feed_h/w)
        return 299.792458/spec["frequency_ghz"]/math.sqrt(ee)/4
    dims.update(hybrid_width=quarter(wh), hybrid_height=quarter(wv),
                hybrid_horizontal_width=wh, hybrid_vertical_width=wv,
                hybrid_x=20*scale, hybrid_y=20*scale, output_a_detour=0,
                output_b_outer_x=0, output_b_underpass=0,
                hybrid_input_width=microstrip_width(zref, feed_er, feed_h), hybrid_input_length=0)
    dims["feed_width"] = microstrip_width(spec["impedance_ohm"], layers["feed"]["epsilon_r"],
                                         layers["feed"]["thickness_mm"])
    keys(raw.get("dimensions_mm", {}), dims, "stacked_cp dimensions_mm")
    dims.update(raw.get("dimensions_mm", {}))
    for key, value in dims.items():
        dims[key] = number(value, "dimensions_mm." + key,
                           0 if key in ("lower_cut", "upper_cut", "phase_extra", "stub_bend", "stub_pitch",
                                        "slot_displacement", "output_a_detour",
                                        "output_b_outer_x", "output_b_underpass",
                                        "hybrid_input_length") else .01, 1e4)
    if dims["phase_extra"] != 0:
        raise SpecError("phase_extra is reserved; adjust feed_offset for implemented physical phase control")
    if spec["stub_termination"] == "short" and (dims["stub_bend"] or dims["stub_pitch"]):
        raise SpecError("Shorted stubs currently use straight feeds and physical ground vias")
    if spec["feed_network"] == "branchline":
        if (dims["hybrid_x"]+dims["hybrid_width"]+dims["hybrid_vertical_width"]/2+1.3 >= dims["board_width"]/2
                or dims["hybrid_y"]+dims["hybrid_height"]+max(
                    dims["hybrid_horizontal_width"]/2, dims["output_a_detour"]+dims["feed_width"]/2) >= dims["board_length"]/2):
            raise SpecError("Hybrid and physical termination pads must fit inside board")
        if dims["hybrid_x"] <= dims["feed_offset"]+dims["feed_width"]+.3:
            raise SpecError("Hybrid output feeds must remain separate")
        if dims["stub_bend"] or dims["stub_pitch"]:
            raise SpecError("Branchline builder currently uses straight aperture stubs")
        input_width = dims["hybrid_input_width"] if dims["hybrid_input_length"] else dims["feed_width"]
        if dims["hybrid_width"]-(input_width+max(
                dims["feed_width"], dims["hybrid_vertical_width"]))/2 < .3:
            raise SpecError("Hybrid input must clear output A and the right arm by at least 0.3 mm")
        if dims["hybrid_input_length"]:
            if (dims["hybrid_input_length"] >= dims["board_length"]/2-dims["hybrid_y"]-
                    dims["hybrid_height"]-.3 or dims["hybrid_x"]+dims["hybrid_width"]+
                    dims["hybrid_input_width"]/2 >= dims["board_width"]/2-.3):
                raise SpecError("Hybrid input matching section must fit before the coupler and clear board edge")
        if bool(dims["output_b_outer_x"]) != bool(dims["output_b_underpass"]):
            raise SpecError("Aperture bypass requires both outer X and underpass distance")
        if dims["output_b_outer_x"]:
            if not (dims["hybrid_x"] < dims["output_b_outer_x"] <
                    dims["board_width"]/2-dims["feed_width"]/2-.3):
                raise SpecError("Aperture bypass must fit outside the hybrid output and inside board")
            if (dims["output_b_underpass"]-dims["feed_width"]/2-dims["slot_width"]/2 < .3 or
                    dims["hybrid_y"]-dims["output_b_underpass"]-
                    (dims["hybrid_horizontal_width"]+dims["feed_width"])/2 < .3):
                raise SpecError("Aperture bypass must clear the unintended slot and hybrid top arm")
    elif dims["output_b_outer_x"] or dims["output_b_underpass"]:
        raise SpecError("The outer aperture bypass currently applies to branchline feeds")
    if spec["branch_transformer"]:
        tw, tl = dims["branch_transformer_width"], dims["branch_transformer_length"]
        if tw <= dims["feed_width"] or tl+dims["slot_width"]/2 >= dims["board_width"]/2:
            raise SpecError("Branch transformers must be wider than input lines and fit before slots")
        if dims["stub_length"]+tw/2+.3 >= dims["feed_offset"]:
            raise SpecError("Aperture stub would intersect orthogonal branch transformer")
        if spec["feed_network"]=="branchline":
            if (dims["hybrid_x"]-dims["feed_width"]/2-dims["feed_offset"]-tw/2 < .3 or
                    dims["hybrid_x"]-dims["feed_width"]/2-tl-dims["slot_width"]/2 < .3):
                raise SpecError("Branch transformers would intersect the other hybrid output feed")
            if dims["hybrid_x"]-dims["hybrid_vertical_width"]/2-dims["feed_offset"]-tw/2 < .3:
                raise SpecError("Wide hybrid arm would intersect the aperture matching transformer")
    if spec["diagnostic_two_port"] and (dims["stub_bend"] or dims["stub_pitch"]):
        raise SpecError("Two-port diagnostics currently use straight independent feeders")
    limits = raw.get("limits", {"width_mm": 100, "length_mm": 100, "height_mm": 16})
    keys(limits, ("width_mm", "length_mm", "height_mm"), "limits")
    spec["limits"] = {k: number(limits[k], k, .1, 1e4)
                      for k in ("width_mm", "length_mm", "height_mm")}
    height = sum(layers[x]["thickness_mm"] for x in ("feed", "lower", "upper")) + sum(
        dims[x] for x in ("lower_gap", "upper_gap", "reflector_gap")) + 2*spec["metal"].get("thickness_mm", 0)
    if (dims["board_width"] > spec["limits"]["width_mm"] or
            dims["board_length"] > spec["limits"]["length_mm"] or height > spec["limits"]["height_mm"]):
        raise SpecError("Physical envelope exceeds limits")
    if max(dims["lower_side"], dims["upper_side"]) >= min(dims["board_width"], dims["board_length"]):
        raise SpecError("Radiating patches must fit inside boards")
    displacement = dims["slot_displacement"] if spec["aperture_layout"] == "separated" else 0
    other_feed_x = (dims["output_b_outer_x"] or dims["hybrid_x"]
                    if spec["feed_network"] == "branchline" else dims["junction_offset"])
    if (not spec["diagnostic_two_port"] and
            other_feed_x-displacement-dims["slot_length"]/2-
            max(dims["feed_width"], dims["branch_width"])/2 < .3):
        raise SpecError("Feed branch crosses the unintended orthogonal aperture; route it outside that slot")
    if not abs(dims["feed_offset"]-displacement)+max(dims["branch_width"],dims["feed_width"])/2+.3 < dims["slot_length"]/2:
        raise SpecError("Both feed crossings must lie inside their coupling apertures")
    if spec["aperture_layout"] == "crossed" and dims["slot_displacement"]:
        raise SpecError("Crossed layout uses centered slots; slot_displacement must be zero")
    if spec["aperture_layout"] == "separated":
        if displacement-dims["slot_length"]/2-dims["slot_width"]/2 < .3:
            raise SpecError("Separated aperture slots must retain a physical ground bridge")
        if displacement+dims["slot_length"]/2 >= min(dims["board_width"],dims["board_length"])/2:
            raise SpecError("Displaced slots must fit inside board")
    if dims["slot_width"] >= dims["feed_offset"] or dims["stub_length"] >= min(dims["board_width"], dims["board_length"])/2:
        raise SpecError("Apertures or stubs do not fit")
    straight = dims["stub_bend"] if dims["stub_bend"] else dims["stub_length"]
    stub_w = dims["feed_width"] if spec["diagnostic_two_port"] or spec["feed_network"]=="branchline" else dims["branch_width"]
    landing = .35 if spec["stub_termination"]=="short" else 0
    if straight >= dims["feed_offset"]-stub_w/2-.3-landing:
        raise SpecError("Open stub intersects orthogonal feed branch or leaves less than 0.3 mm clearance")
    if dims["stub_bend"]:
        if not dims["slot_width"]/2+dims["branch_width"] < dims["stub_bend"] < dims["stub_length"]:
            raise SpecError("Stub bend must clear aperture and leave positive folded length")
        span = ((dims["stub_length"]-dims["stub_bend"]-dims["stub_pitch"])/2
                if dims["stub_pitch"] else dims["stub_length"]-dims["stub_bend"])
        if span <= dims["branch_width"]:
            raise SpecError("Folded stub needs positive useful leg length")
        if span >= dims["junction_offset"]-dims["feed_offset"]-dims["branch_width"]-.3:
            raise SpecError("Folded stub intersects the other input branch")
        if dims["stub_pitch"] and (dims["stub_pitch"] < dims["branch_width"]+.3 or
                dims["stub_bend"]+dims["stub_pitch"] >= dims["feed_offset"]-dims["branch_width"]-.3):
            raise SpecError("U-stub pitch must clear itself and the orthogonal branch")
    elif dims["stub_pitch"]:
        raise SpecError("U-stub pitch requires stub_bend")
    if not dims["feed_offset"] + dims["branch_width"] < dims["junction_offset"] < min(
            dims["board_width"], dims["board_length"])/2 - dims["feed_width"]:
        raise SpecError("Feed junction must fit outside coupling crossings")
    if dims["transformer_length"] >= dims["board_length"]/2-dims["junction_offset"]:
        raise SpecError("Input transformer must terminate before junction")
    if dims["phase_extra"]/2 + dims["junction_offset"] + dims["branch_width"] >= dims["board_width"]/2:
        raise SpecError("Phase meander exceeds board edge")
    if dims["support_offset"] + dims["support_side"]/2 >= min(dims["board_width"], dims["board_length"])/2:
        raise SpecError("Supports must fit inside boards")
    if dims["support_offset"]-dims["support_side"]/2 <= max(dims["lower_side"], dims["upper_side"])/2:
        raise SpecError("Supports must clear both radiators")
    for label in ("lower", "upper"):
        if dims[label+"_cut"] >= dims[label+"_side"]/3:
            raise SpecError("Corner cuts must be less than one third of side")
    spec["dimensions_mm"] = dims
    spec["assumptions"] = list(dict.fromkeys(list(raw.get("assumptions", [])) + [
        "One RF input and two connected physical feed branches; no independently phased sources.",
        "RT/duroid-like nominal material values must be checked against named stock before fabrication.",
        "Smooth copper sheets, actual four dielectric supports and finite reflector; no connector or enclosure.",
        "Circular gain, complex electric fields, axial ratio and frequency-dependent efficiency require separate exports."]))
    return spec
