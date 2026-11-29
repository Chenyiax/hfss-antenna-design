# -*- coding: utf-8 -*-
"""Native IronPython helpers, embedded into each standalone AEDT build."""


def build_stacked_cp(spec, project, design, editor, boundary, rectangle, box, mm):
    d = spec["dimensions_mm"]
    layers = spec["layers"]
    mirrored = spec["mirror_x"]
    for label in ("feed", "lower", "upper", "support"):
        mat = layers[label]
        project.GetDefinitionManager().AddMaterial([
            "NAME:CP_" + label, "CoordinateSystemType:=", "Cartesian", "BulkOrSurfaceType:=", 1,
            ["NAME:PhysicsTypes", "set:=", ["Electromagnetic"]],
            "permittivity:=", str(mat["epsilon_r"]),
            "dielectric_loss_tangent:=", str(mat["loss_tangent"])])
    hf, hl, hu = [layers[k]["thickness_mm"] for k in ("feed", "lower", "upper")]
    zg = hf
    zl = hf + d["lower_gap"] + hl
    zu = zl + d["upper_gap"] + hu
    # Independent layer variables remain editable in the native project.
    props = [["NAME:" + k, "PropType:=", "VariableProp", "UserDef:=", True, "Value:=", mm(v)]
             for k, v in (("feed_h", hf), ("lower_h", hl), ("upper_h", hu))]
    design.ChangeProperty(["NAME:AllTabs", ["NAME:LocalVariableTab",
                          ["NAME:PropServers", "LocalVariables"], ["NAME:NewProps"] + props]])
    zlower = "feed_h+lower_gap+lower_h"
    zupper = zlower + "+upper_gap+upper_h"
    def rect(name, x, y, z, w, h, axis="Z"):
        if mirrored:
            x = "-(" + x + ")-(" + w + ")"
        rectangle(name, axis, [x, y, z], w, h)
    boards = []
    for name, z, h, material in (
        ("FeedSubstrate", "0mm", "feed_h", "CP_feed"),
        ("LowerSubstrate", "feed_h+lower_gap", "lower_h", "CP_lower"),
        ("UpperSubstrate", zlower + "+upper_gap", "upper_h", "CP_upper")):
        box(name, ["-board_width/2", "-board_length/2", z],
            ["board_width", "board_length", h], material, .75)
        boards.append(name)
    for ix in (-1, 1):
        for iy in (-1, 1):
            name = "Support_%s_%s" % ("P" if ix > 0 else "M", "P" if iy > 0 else "M")
            box(name, [str(ix)+"*support_offset-support_side/2",
                       str(iy)+"*support_offset-support_side/2", "feed_h"],
                ["support_side", "support_side", "lower_gap+lower_h+upper_gap"], "CP_support", .4)
            # Remove material where the lower board passes through each support.
            # Supports are split into two nonoverlapping solids instead.
            editor.Delete(["NAME:Selections", "Selections:=", name])
            supports = [("Low", "feed_h", "lower_gap"), ("High", zlower, "upper_gap")]
            if spec.get("back_supports"):
                supports.append(("Back", "-reflector_gap", "reflector_gap"))
            for suffix, z, h in supports:
                part = name + suffix
                box(part, [str(ix)+"*support_offset-support_side/2",
                           str(iy)+"*support_offset-support_side/2", z],
                    ["support_side", "support_side", h], "CP_support", .4)
                boards.append(part)
    rect("Ground", "-board_width/2", "-board_length/2", "feed_h", "board_width", "board_length")
    separated = spec.get("aperture_layout") == "separated"
    rect("SlotX", "-slot_displacement-slot_length/2" if separated else "-slot_length/2",
         "-slot_width/2", "feed_h", "slot_length", "slot_width")
    rect("SlotY", "-slot_width/2", "slot_displacement-slot_length/2" if separated else "-slot_length/2",
         "feed_h", "slot_width", "slot_length")
    if not separated:
        editor.Unite(["NAME:Selections", "Selections:=", "SlotX,SlotY"],
                     ["NAME:UniteParameters", "KeepOriginals:=", False])
    editor.Subtract(["NAME:Selections", "Blank Parts:=", "Ground",
                     "Tool Parts:=", "SlotX,SlotY" if separated else "SlotX"],
                    ["NAME:SubtractParameters", "KeepOriginals:=", False])
    rect("Patch", "-lower_side/2", "-lower_side/2", zlower, "lower_side", "lower_side")
    rect("UpperPatch", "-upper_side/2", "-upper_side/2", zupper, "upper_side", "upper_side")
    # Square corner removals are deliberate, manufacturable modal perturbations.
    for name, side, cut, z in (("Patch", "lower_side", "lower_cut", zlower),
                                ("UpperPatch", "upper_side", "upper_cut", zupper)):
        if d[cut] > 0:
            rect(name+"Cut1", "-"+side+"/2", "-"+side+"/2", z, cut, cut)
            rect(name+"Cut2", side+"/2-"+cut, side+"/2-"+cut, z, cut, cut)
            editor.Subtract(["NAME:Selections", "Blank Parts:=", name,
                             "Tool Parts:=", name+"Cut1,"+name+"Cut2"],
                            ["NAME:SubtractParameters", "KeepOriginals:=", False])
    # One T junction. Branch B reaches its orthogonal aperture 2*feed_offset
    # later than branch A; an optional physical detour adds phase_extra.
    rect("FeedLine", "-junction_offset-feed_width/2", "-board_length/2", "0mm",
         "feed_width", "board_length/2-junction_offset")
    rect("InputTransformer", "-junction_offset-transformer_width/2",
         "-junction_offset-transformer_length", "0mm", "transformer_width", "transformer_length")
    rect("BranchA1", "-junction_offset-branch_width/2", "-junction_offset-branch_width/2",
         "0mm", "junction_offset-feed_offset+branch_width", "branch_width")
    stub_end = "stub_bend" if d["stub_bend"] else "stub_length"
    rect("BranchA2", "-feed_offset-branch_width/2", "-junction_offset-branch_width/2",
         "0mm", "branch_width", "junction_offset+"+stub_end+"+branch_width/2")
    rect("BranchB1", "-junction_offset-branch_width/2", "-junction_offset-branch_width/2",
         "0mm", "branch_width", "junction_offset+feed_offset+branch_width")
    rect("BranchB2", "-junction_offset-branch_width/2", "feed_offset-branch_width/2",
         "0mm", "junction_offset+"+stub_end+"+branch_width/2", "branch_width")
    feed_parts = ["FeedLine", "InputTransformer", "BranchA1", "BranchA2", "BranchB1", "BranchB2"]
    if d["stub_bend"]:
        span = "(stub_length-stub_bend-stub_pitch)/2" if d["stub_pitch"] else "stub_length-stub_bend"
        rect("FoldA", "-feed_offset-("+span+")", "stub_bend-branch_width/2",
             "0mm", "("+span+")+branch_width/2", "branch_width")
        rect("FoldB", "stub_bend-branch_width/2", "feed_offset-branch_width/2",
             "0mm", "branch_width", "("+span+")+branch_width/2")
        feed_parts += ["FoldA", "FoldB"]
        if d["stub_pitch"]:
            for name, x, y, w, h in (
                ("ReturnA1", "-feed_offset-("+span+")-branch_width/2", "stub_bend-branch_width/2",
                 "branch_width", "stub_pitch+branch_width"),
                ("ReturnA2", "-feed_offset-("+span+")-branch_width/2", "stub_bend+stub_pitch-branch_width/2",
                 "("+span+")+branch_width/2", "branch_width"),
                ("ReturnB1", "stub_bend-branch_width/2", "feed_offset+("+span+")-branch_width/2",
                 "stub_pitch+branch_width", "branch_width"),
                ("ReturnB2", "stub_bend+stub_pitch-branch_width/2", "feed_offset",
                 "branch_width", "("+span+")+branch_width/2")):
                rect(name, x, y, "0mm", w, h)
                feed_parts.append(name)
    if d["phase_extra"] > 0:
        # Replace central part of B1 by a leftward U detour. Actual extra
        # centreline distance is phase_extra, with no disconnected conductor.
        rect("MeanderCut", "-junction_offset-branch_width/2", "-junction_offset/2",
             "0mm", "branch_width", "branch_width*3")
        editor.Subtract(["NAME:Selections", "Blank Parts:=", "BranchB1", "Tool Parts:=", "MeanderCut"],
                        ["NAME:SubtractParameters", "KeepOriginals:=", False])
        # Subtraction can split a sheet; do not use this optional feature until
        # all resulting sheet components have been discovered and united.
        raise RuntimeError("Nonzero phase_extra requires split-sheet connectivity implementation")
    editor.Unite(["NAME:Selections", "Selections:=", ",".join(feed_parts)],
                 ["NAME:UniteParameters", "KeepOriginals:=", False])
    rect("Reflector", "-board_width/2", "-board_length/2", "-reflector_gap", "board_width", "board_length")
    metals = ["Ground", "Patch", "UpperPatch", "FeedLine", "Reflector"]
    metal = spec["metal"]
    if metal["model"] == "copper":
        boundary.AssignFiniteCond([
            "NAME:CopperSheets", "Objects:=", metals, "UseMaterial:=", False,
            "Conductivity:=", str(metal["conductivity_s_per_m"]), "Permeability:=", "1",
            "UseThickness:=", True, "Thickness:=", mm(metal["thickness_mm"]),
            "Roughness:=", "0um", "InfGroundPlane:=", False, "IsTwoSided:=", True])
    else:
        boundary.AssignPerfectE(["NAME:MetalSheets", "Objects:=", metals, "InfGroundPlane:=", False])
    rect("PortSheet", "-junction_offset-feed_width/2", "-board_length/2", "0mm",
         "feed_width", "feed_h", axis="Y")
    xp = d["junction_offset"] if mirrored else -d["junction_offset"]
    start = [mm(xp), mm(-d["board_length"]/2), "0mm"]
    end = [mm(xp), mm(-d["board_length"]/2), mm(hf)]
    box("AirBox", ["-board_width/2-air_margin", "-board_length/2-air_margin", "-reflector_gap-air_margin"],
        ["board_width+2*air_margin", "board_length+2*air_margin",
         zupper+"+reflector_gap+2*air_margin"], transparency=.9)
    expected = [xp-d["feed_width"]/2, xp+d["feed_width"]/2,
                -d["board_length"]/2, -d["board_length"]/2, 0, hf]
    geometry = {"start": start, "end": end, "metals": metals, "audit_objects": boards+metals,
                "expected_port": expected, "stack_z_mm": [zg, zl, zu]}
    if spec.get("feed_network") == "branchline":
        editor.Delete(["NAME:Selections", "Selections:=", "FeedLine,PortSheet"])
        boundary.DeleteBoundaries(["CopperSheets" if metal["model"] == "copper" else "MetalSheets"])
        left = "-hybrid_x-hybrid_width"
        bottom = "-hybrid_y-hybrid_height"
        rect("FeedLine", left+"-feed_width/2", "-board_length/2", "0mm",
             "feed_width", "board_length/2-hybrid_y-hybrid_height-hybrid_input_length")
        parts = ["FeedLine"]
        if d["hybrid_input_length"]:
            rect("HybridInputMatch", left+"-hybrid_input_width/2",
                 bottom+"-hybrid_input_length", "0mm", "hybrid_input_width", "hybrid_input_length")
            parts.append("HybridInputMatch")
        for name, x, y, w, h in (
            ("HybridBottom", left+"-hybrid_vertical_width/2", bottom+"-hybrid_horizontal_width/2",
             "hybrid_width+hybrid_vertical_width", "hybrid_horizontal_width"),
            ("HybridTop", left+"-hybrid_vertical_width/2", "-hybrid_y-hybrid_horizontal_width/2",
             "hybrid_width+hybrid_vertical_width", "hybrid_horizontal_width"),
            ("HybridLeft", left+"-hybrid_vertical_width/2", bottom,
             "hybrid_vertical_width", "hybrid_height"),
            ("HybridRight", "-hybrid_x-hybrid_vertical_width/2", bottom,
             "hybrid_vertical_width", "hybrid_height"),
            ("OutA1", "-hybrid_x-feed_width/2", bottom+"-output_a_detour-feed_width/2",
             "hybrid_x-feed_offset+feed_width", "feed_width"),
            ("OutA2", "-feed_offset-feed_width/2", bottom+"-output_a_detour-feed_width/2",
             "feed_width", "hybrid_y+hybrid_height+output_a_detour+stub_length+feed_width/2"),
            ("OutB1", "-hybrid_x-feed_width/2", "-hybrid_y",
             "feed_width", "hybrid_y+feed_offset+feed_width/2"),
            ("OutB2", ("-output_b_outer_x" if d["output_b_outer_x"] else "-hybrid_x")+"-feed_width/2",
             "feed_offset-feed_width/2",
             ("output_b_outer_x" if d["output_b_outer_x"] else "hybrid_x")+"+stub_length+feed_width/2",
             "feed_width"),
            ("TerminationLead", left+"-hybrid_vertical_width/2-0.3mm", "-hybrid_y-0.25mm",
             "hybrid_vertical_width/2+0.3mm", "0.5mm")):
            if name == "OutB1" and d["output_b_outer_x"]:
                continue
            rect(name, x, y, "0mm", w, h)
            parts.append(name)
        if d["output_b_outer_x"]:
            for name, x, y, w, h in (
                ("OutBStart", "-hybrid_x-feed_width/2", "-hybrid_y",
                 "feed_width", "hybrid_y-output_b_underpass+feed_width/2"),
                ("OutBBridge", "-output_b_outer_x-feed_width/2", "-output_b_underpass-feed_width/2",
                 "output_b_outer_x-hybrid_x+feed_width", "feed_width"),
                ("OutBOuter", "-output_b_outer_x-feed_width/2", "-output_b_underpass-feed_width/2",
                 "feed_width", "output_b_underpass+feed_offset+feed_width")):
                rect(name, x, y, "0mm", w, h)
                parts.append(name)
        if d["output_a_detour"]:
            rect("OutA0", "-hybrid_x-feed_width/2", bottom+"-output_a_detour",
                 "0mm", "feed_width", "output_a_detour")
            parts.append("OutA0")
        editor.Unite(["NAME:Selections", "Selections:=", ",".join(parts)],
                     ["NAME:UniteParameters", "KeepOriginals:=", False])
        pad_x = left+"-hybrid_vertical_width/2-1.2mm"
        film_x = left+"-hybrid_vertical_width/2-0.6mm"
        via_x_value = -d["hybrid_x"]-d["hybrid_width"]-d["hybrid_vertical_width"]/2-.9
        if mirrored:
            via_x_value = -via_x_value
        rect("TerminationPad", pad_x, "-hybrid_y-0.25mm", "0mm", "0.6mm", "0.5mm")
        rect("TerminationResistor", film_x, "-hybrid_y-0.25mm", "0mm", "0.3mm", "0.5mm")
        def via(name, material):
            editor.CreateCylinder([
                "NAME:CylinderParameters", "XCenter:=", mm(via_x_value), "YCenter:=", "-hybrid_y",
                "ZCenter:=", "0mm", "Radius:=", "0.15mm", "Height:=", "feed_h",
                "WhichAxis:=", "Z", "NumSides:=", "12"],
                ["NAME:Attributes", "Name:=", name, "Flags:=", "", "Color:=", "(220 170 50)",
                 "Transparency:=", 0, "PartCoordinateSystem:=", "Global", "UDMId:=", "",
                 "MaterialValue:=", '"'+material+'"', "SurfaceMaterialValue:=", '""',
                 "SolveInside:=", material == "vacuum"])
        via("TerminationViaHole", "vacuum")
        editor.Subtract(["NAME:Selections", "Blank Parts:=", "FeedSubstrate", "Tool Parts:=", "TerminationViaHole"],
                        ["NAME:SubtractParameters", "KeepOriginals:=", False])
        via("TerminationVia", "copper")
        xr = -d["hybrid_x"]-d["hybrid_width"]-d["hybrid_vertical_width"]/2-.3
        xl = xr-.3
        if mirrored:
            xl, xr = -xl, -xr
        boundary.AssignLumpedRLC([
            "NAME:IsolationLoad", "Objects:=", ["TerminationResistor"],
            ["NAME:CurrentLine", "Start:=", [mm(xr), mm(-d["hybrid_y"]), "0mm"],
             "End:=", [mm(xl), mm(-d["hybrid_y"]), "0mm"]],
            "RLC Type:=", "Parallel", "UseResist:=", True,
            "Resistance:=", str(spec["isolation_ohm"])+"ohm",
            "UseInduct:=", False, "Inductance:=", "0nH",
            "UseCap:=", False, "Capacitance:=", "0pF"])
        metals = ["Ground", "Patch", "UpperPatch", "FeedLine", "Reflector", "TerminationPad"]
        if metal["model"] == "copper":
            boundary.AssignFiniteCond([
                "NAME:CopperSheets", "Objects:=", metals, "UseMaterial:=", False,
                "Conductivity:=", str(metal["conductivity_s_per_m"]), "Permeability:=", "1",
                "UseThickness:=", True, "Thickness:=", mm(metal["thickness_mm"]),
                "Roughness:=", "0um", "InfGroundPlane:=", False, "IsTwoSided:=", True])
        else:
            boundary.AssignPerfectE(["NAME:MetalSheets", "Objects:=", metals, "InfGroundPlane:=", False])
        rect("PortSheet", left+"-feed_width/2", "-board_length/2", "0mm", "feed_width", "feed_h", axis="Y")
        xp = -d["hybrid_x"]-d["hybrid_width"]
        if mirrored:
            xp = -xp
        geometry.update(start=[mm(xp), mm(-d["board_length"]/2), "0mm"],
                        end=[mm(xp), mm(-d["board_length"]/2), mm(hf)],
                        metals=metals, audit_objects=boards+metals+["TerminationResistor", "TerminationVia"],
                        expected_port=[xp-d["feed_width"]/2, xp+d["feed_width"]/2,
                                       -d["board_length"]/2, -d["board_length"]/2, 0, hf])
    if spec.get("diagnostic_two_port"):
        editor.Delete(["NAME:Selections", "Selections:=", "FeedLine,PortSheet"])
        boundary.DeleteBoundaries(["CopperSheets" if metal["model"] == "copper" else "MetalSheets"])
        rect("FeedLineA", "-feed_offset-feed_width/2", "-board_length/2", "0mm",
             "feed_width", "board_length/2+stub_length")
        rect("FeedLineB", "-board_width/2", "feed_offset-feed_width/2", "0mm",
             "board_width/2+stub_length", "feed_width")
        rect("PortSheet", "-feed_offset-feed_width/2", "-board_length/2", "0mm",
             "feed_width", "feed_h", axis="Y")
        # Normal-X Width follows Y and Height follows Z, checked by vertices.
        rectangle("Port2Sheet", "X", ["-board_width/2", "feed_offset-feed_width/2", "0mm"],
                  "feed_width", "feed_h")
        metals = ["Ground", "Patch", "UpperPatch", "FeedLineA", "FeedLineB", "Reflector"]
        if metal["model"] == "copper":
            boundary.AssignFiniteCond([
                "NAME:CopperSheets", "Objects:=", metals, "UseMaterial:=", False,
                "Conductivity:=", str(metal["conductivity_s_per_m"]), "Permeability:=", "1",
                "UseThickness:=", True, "Thickness:=", mm(metal["thickness_mm"]),
                "Roughness:=", "0um", "InfGroundPlane:=", False, "IsTwoSided:=", True])
        else:
            boundary.AssignPerfectE(["NAME:MetalSheets", "Objects:=", metals, "InfGroundPlane:=", False])
        geometry.update(
            start=[mm(-d["feed_offset"]), mm(-d["board_length"]/2), "0mm"],
            end=[mm(-d["feed_offset"]), mm(-d["board_length"]/2), mm(hf)],
            metals=metals, audit_objects=boards+metals+["Port2Sheet"],
            expected_port=[-d["feed_offset"]-d["feed_width"]/2, -d["feed_offset"]+d["feed_width"]/2,
                           -d["board_length"]/2, -d["board_length"]/2, 0, hf],
            port2_start=[mm(-d["board_width"]/2), mm(d["feed_offset"]), "0mm"],
            port2_end=[mm(-d["board_width"]/2), mm(d["feed_offset"]), mm(hf)],
            port2_expected=[-d["board_width"]/2, -d["board_width"]/2,
                            d["feed_offset"]-d["feed_width"]/2, d["feed_offset"]+d["feed_width"]/2, 0, hf])
    if spec.get("branch_transformer"):
        rect("BranchTransformerA", "-feed_offset-branch_transformer_width/2",
             "-slot_width/2-branch_transformer_length", "0mm",
             "branch_transformer_width", "branch_transformer_length")
        rect("BranchTransformerB", "-slot_width/2-branch_transformer_length",
             "feed_offset-branch_transformer_width/2", "0mm",
             "branch_transformer_length", "branch_transformer_width")
        if spec.get("diagnostic_two_port"):
            for label in ("A","B"):
                editor.Unite(["NAME:Selections", "Selections:=", "FeedLine"+label+",BranchTransformer"+label],
                             ["NAME:UniteParameters", "KeepOriginals:=", False])
        else:
            editor.Unite(["NAME:Selections", "Selections:=", "FeedLine,BranchTransformerA,BranchTransformerB"],
                         ["NAME:UniteParameters", "KeepOriginals:=", False])
    if spec.get("stub_termination") == "short":
        for label, xexpr, yexpr, xv, yv in (
            ("A", "-feed_offset", "stub_length", -d["feed_offset"], d["stub_length"]),
            ("B", "stub_length", "feed_offset", d["stub_length"], d["feed_offset"])):
            rect("StubPad"+label, xexpr+"-0.35mm", yexpr+"-0.35mm", "0mm", "0.7mm", "0.7mm")
            feed_name = "FeedLine"+label if spec.get("diagnostic_two_port") else "FeedLine"
            editor.Unite(["NAME:Selections", "Selections:=", feed_name+",StubPad"+label],
                         ["NAME:UniteParameters", "KeepOriginals:=", False])
            if mirrored:
                xv = -xv
            for hole in (True, False):
                name = "StubVia"+label+("Hole" if hole else "")
                editor.CreateCylinder([
                    "NAME:CylinderParameters", "XCenter:=", mm(xv), "YCenter:=", mm(yv),
                    "ZCenter:=", "0mm", "Radius:=", "0.15mm", "Height:=", "feed_h",
                    "WhichAxis:=", "Z", "NumSides:=", "12"],
                    ["NAME:Attributes", "Name:=", name, "Flags:=", "", "Color:=", "(220 170 50)",
                     "Transparency:=", 0, "PartCoordinateSystem:=", "Global", "UDMId:=", "",
                     "MaterialValue:=", '"vacuum"' if hole else '"copper"', "SurfaceMaterialValue:=", '""',
                     "SolveInside:=", hole])
                if hole:
                    editor.Subtract(["NAME:Selections", "Blank Parts:=", "FeedSubstrate", "Tool Parts:=", name],
                                    ["NAME:SubtractParameters", "KeepOriginals:=", False])
            geometry["audit_objects"].append("StubVia"+label)
    return geometry


def export_cp_reports(spec, design, report, directory, state, ghz):
    """Raw modal, circular-gain and complex-field evidence; no predicted data."""
    import os
    f0 = spec["frequency_ghz"]
    a, b = spec["simulation"]["verification_band_ghz"]
    n = spec["simulation"]["verification_points"]
    frequencies = [ghz(a+(b-a)*i/(n-1)) for i in range(n)]
    quantities = ["dB(RealizedGainRHCP)", "dB(RealizedGainLHCP)", "dB(RealizedGainTotal)",
                  "dB(AxialRatioValue)", "re(rETheta)", "im(rETheta)", "re(rEPhi)", "im(rEPhi)"]
    def emit(name, filename, report_type, solution, family, qs):
        report.CreateReport(name, report_type, "Rectangular Plot", solution,
                            ["Context:=", "3D"], family,
                            ["X Component:=", "Freq", "Y Component:=", qs])
        path = os.path.join(directory, filename)
        report.ExportToFile(name, path, False)
        if not os.path.isfile(path) or os.path.getsize(path) < 30:
            raise RuntimeError("Missing mandatory CP export " + name)
        state["exports"][name] = path
    solutions = [("Setup1 : LastAdaptive", [ghz(f0)], "target"),
                 ("Setup1 : DiscreteCheck", frequencies, "band")]
    if spec["simulation"].get("screening_center_only"):
        solutions = solutions[:1]
    if not spec["simulation"]["screening_only"]:
        solutions.append(("Setup1 : FarFieldBand", ["All"], "dense"))
    for solution, fs, suffix in solutions:
        emit("CP_Broadside_"+suffix, "cp_"+suffix+".csv", "Far Fields", solution,
             ["Freq:=", fs, "Theta:=", ["0deg"], "Phi:=", ["0deg"]], quantities)
        emit("CP_Back_"+suffix, "cp_back_"+suffix+".csv", "Far Fields", solution,
             ["Freq:=", fs, "Theta:=", ["180deg"], "Phi:=", ["0deg"]], ["dB(RealizedGainTotal)"])
        emit("CP_Efficiency_"+suffix, "cp_efficiency_"+suffix+".csv", "Antenna Parameters", solution,
             ["Freq:=", fs], ["RadiationEfficiency", "TotalEfficiency",
                              "IncidentPower", "AcceptedPower", "RadiatedPower"])
    report.CreateReport("CP_Pattern", "Far Fields", "Rectangular Plot", "Setup1 : LastAdaptive",
                        ["Context:=", "3D"],
                        ["Freq:=", [ghz(f0)], "Theta:=", ["All"], "Phi:=", ["All"]],
                        ["X Component:=", "Theta", "Y Component:=", quantities[:3]])
    path = os.path.join(directory, "cp_pattern.csv")
    report.ExportToFile("CP_Pattern", path, False)
    state["exports"]["cp_pattern"] = path
    report.CreateReport("RHCP_3D", "Far Fields", "3D Polar Plot", "Setup1 : LastAdaptive",
                        ["Context:=", "3D"],
                        ["Freq:=", [ghz(f0)], "Theta:=", ["All"], "Phi:=", ["All"]],
                        ["Phi Component:=", "Phi", "Theta Component:=", "Theta",
                         "Mag Component:=", ["dB(RealizedGainRHCP)"]])
    for phi, name in (("0deg", "CP_Phi0"), ("90deg", "CP_Phi90")):
        report.CreateReport(name, "Far Fields", "Radiation Pattern", "Setup1 : LastAdaptive",
                            ["Context:=", "EH"],
                            ["Freq:=", [ghz(f0)], "Theta:=", ["All"], "Phi:=", [phi]],
                            ["Ang Component:=", "Theta", "Mag Component:=", quantities[:3]])


def export_twoport_basis(spec, design, report, directory, state, ghz):
    """Independent one-watt basis fields for diagnostics, never final acceptance."""
    import os
    solutions = design.GetModule("Solutions")
    sources = {}
    for excited in (1, 2):
        settings = [["IncludePortPostProcessing:=", False, "SpecifySystemPower:=", False]]
        for port in (1, 2):
            settings.append(["Name:=", "Port%d:1" % port,
                             "Magnitude:=", "1W" if port == excited else "0W",
                             "Phase:=", "0deg"])
        solutions.EditSources(settings)
        name = "Diagnostic_Basis_Port%d" % excited
        report.CreateReport(name, "Far Fields", "Rectangular Plot", "Setup1 : LastAdaptive",
                            ["Context:=", "3D"], ["Freq:=", [ghz(spec["frequency_ghz"])],
                            "Theta:=", ["0deg"], "Phi:=", ["0deg"]],
                            ["X Component:=", "Freq", "Y Component:=", [
                                "re(rETheta)", "im(rETheta)", "re(rEPhi)", "im(rEPhi)",
                                "dB(RealizedGainTotal)"]])
        path = os.path.join(directory, "diagnostic_port%d_fields.csv" % excited)
        report.ExportToFile(name, path, False)
        if not os.path.isfile(path) or os.path.getsize(path) < 30:
            raise RuntimeError("Missing diagnostic basis export")
        sources[path] = settings
        state["exports"][name] = path
    solutions.EditSources([
        ["IncludePortPostProcessing:=", False, "SpecifySystemPower:=", False],
        ["Name:=", "Port1:1", "Magnitude:=", "1W", "Phase:=", "0deg"],
        ["Name:=", "Port2:1", "Magnitude:=", "0W", "Phase:=", "0deg"]])
    state["diagnostic_basis_sources"] = sources


def planar_slice_intervals(edges, fixed_axis, level=0):
    """Intersect a rectilinear sheet boundary (including holes) with a line."""
    hits = []
    variable_axis = 1-fixed_axis
    for endpoints in edges:
        if len(endpoints) != 2:
            raise RuntimeError("Feed audit requires straight, two-vertex edges")
        p, q = [[float(v) for v in xyz] for xyz in endpoints]
        low, high = sorted((p[fixed_axis], q[fixed_axis]))
        # The half-open convention counts a shared polygon vertex only once.
        if low <= level < high:
            t = (level-p[fixed_axis])/(q[fixed_axis]-p[fixed_axis])
            hits.append(p[variable_axis]+t*(q[variable_axis]-p[variable_axis]))
    hits.sort()
    if len(hits) % 2:
        raise RuntimeError("Feed boundary has an invalid odd intersection count")
    return [[hits[i], hits[i+1]] for i in range(0, len(hits), 2)
            if hits[i+1]-hits[i] > 1e-8]


def _validated_planar_edges(edges, tolerance=1e-7):
    """Validate native straight rectilinear closed loops, including hole loops.

    No AEDT or CPython-only modules: this also runs in the embedded IronPython.
    Separate sheet objects must be validated separately, then geometrically
    unioned; pooling their crossings would XOR overlapping sheets.
    """
    import math
    result, vertices, degree = [], [], []
    segments = set()
    for edge in edges:
        if len(edge) != 2 or any(len(p) != 3 for p in edge):
            raise RuntimeError("Feed audit requires straight, two-vertex 3D edges")
        points = [[float(v) for v in p] for p in edge]
        if any(math.isnan(v) or math.isinf(v) for p in points for v in p):
            raise RuntimeError("Feed boundary contains nonfinite coordinates")
        if any(abs(p[2]) > tolerance for p in points):
            raise RuntimeError("Feed boundary is not in the z=0 plane")
        ids = []
        for p in points:
            index = next((i for i, q in enumerate(vertices)
                          if max(abs(p[j]-q[j]) for j in range(2)) <= tolerance), None)
            if index is None:
                index = len(vertices)
                vertices.append(p)
                degree.append(0)
            ids.append(index)
            degree[index] += 1
        p, q = [vertices[i] for i in ids]
        if ids[0] == ids[1]:
            raise RuntimeError("Feed boundary contains a zero-length edge")
        if abs(p[0]-q[0]) > tolerance and abs(p[1]-q[1]) > tolerance:
            raise RuntimeError("Feed audit requires rectilinear native edges")
        key = tuple(sorted(ids))
        if key in segments:
            raise RuntimeError("Feed boundary contains duplicate edges")
        segments.add(key)
        result.append([p, q])
    if not result or any(n != 2 for n in degree):
        raise RuntimeError("Feed boundary is empty, open or has branching vertices")
    # Intersections away from a shared endpoint are not a simple sheet boundary.
    for i, (p, q) in enumerate(result):
        for r, s in result[i+1:]:
            shared = any(a is b for a in (p, q) for b in (r, s))
            xlo = max(min(p[0], q[0]), min(r[0], s[0]))
            xhi = min(max(p[0], q[0]), max(r[0], s[0]))
            ylo = max(min(p[1], q[1]), min(r[1], s[1]))
            yhi = min(max(p[1], q[1]), max(r[1], s[1]))
            if xhi >= xlo-tolerance and yhi >= ylo-tolerance:
                if not shared or xhi-xlo > tolerance or yhi-ylo > tolerance:
                    raise RuntimeError("Feed boundary self-intersects or overlaps")
    return result


def _union_intervals(intervals, tolerance=1e-7):
    result = []
    for lo, hi in sorted(intervals):
        if result and lo <= result[-1][1]+tolerance:
            result[-1][1] = max(result[-1][1], hi)
        else:
            result.append([lo, hi])
    return result


def planar_rectangle_intersection(feed_edges, rectangle, expected=None, tolerance=1e-7):
    """Exact slab decomposition of rectilinear copper intersected with an XY box.

    feed_edges is a mapping of sheet names to native edge endpoints. rectangle
    and expected use [xmin, xmax, ymin, ymax] in mm. expected=None means no
    positive-area copper is allowed. Each slab is bounded by native vertex Y
    coordinates, so its midpoint represents the *entire* open slab, not a
    sampling approximation. Hole loops use even/odd fill within each sheet;
    different sheets use a union. Contacts confined to the slot's outer boundary
    are recorded separately: a transformer ending there does not enter the slot.
    """
    import math
    for box in (rectangle, expected):
        if box is not None and (len(box) != 4 or
                any(math.isnan(float(v)) or math.isinf(float(v)) for v in box) or
                box[1]-box[0] <= tolerance or box[3]-box[2] <= tolerance):
            raise RuntimeError("Invalid audit rectangle")
    xa, xb, ya, yb = [float(v) for v in rectangle]
    if expected is not None and (expected[0] < xa-tolerance or expected[1] > xb+tolerance
                                or expected[2] < ya-tolerance or expected[3] > yb+tolerance):
        raise RuntimeError("Expected copper crossing lies outside its aperture")
    sheets = [_validated_planar_edges(edges, tolerance) for _, edges in sorted(feed_edges.items())]
    if not sheets:
        raise RuntimeError("Missing native feed boundaries")
    levels = [ya, yb]
    levels += [p[1] for edges in sheets for edge in edges for p in edge if ya < p[1] < yb]
    if expected is not None:
        levels += [expected[2], expected[3]]
    levels = sorted(set(levels))
    slabs, area, extra_area, missing_area = [], 0., 0., 0.
    verified = True
    for low, high in zip(levels, levels[1:]):
        if high-low <= tolerance:
            continue
        mid = (low+high)/2.
        intervals = []
        for edges in sheets:
            intervals += [[max(xa, a), min(xb, b)]
                          for a, b in planar_slice_intervals(edges, 1, mid)
                          if min(xb, b)-max(xa, a) > tolerance]
        actual = _union_intervals(intervals, tolerance)
        wanted = ([list(expected[:2])] if expected is not None
                  and expected[2] <= mid <= expected[3] else [])
        passed = len(actual) == len(wanted) and all(
            abs(a-b) <= tolerance for pair, goal in zip(actual, wanted) for a, b in zip(pair, goal))
        verified = verified and passed
        width = sum(b-a for a, b in actual)
        wanted_width = sum(b-a for a, b in wanted)
        common = sum(max(0., min(b, d)-max(a, c)) for a, b in actual for c, d in wanted)
        area += width*(high-low)
        extra_area += (width-common)*(high-low)
        missing_area += (wanted_width-common)*(high-low)
        slabs.append(dict(y_interval_mm=[low, high], actual_intervals_mm=actual,
                          expected_intervals_mm=wanted, verified=passed))
    unexpected_boundary, tangent_boundary = [], []
    for edges in sheets:
        for p, q in edges:
            # Rectilinear segment clipping, including zero-area edge/corner contacts.
            lo = [max(xa, min(p[0], q[0])), max(ya, min(p[1], q[1]))]
            hi = [min(xb, max(p[0], q[0])), min(yb, max(p[1], q[1]))]
            if any(hi[i] < lo[i]-tolerance for i in (0, 1)):
                continue
            on_outer_boundary = (
                abs(lo[0]-xa) <= tolerance and abs(hi[0]-xa) <= tolerance or
                abs(lo[0]-xb) <= tolerance and abs(hi[0]-xb) <= tolerance or
                abs(lo[1]-ya) <= tolerance and abs(hi[1]-ya) <= tolerance or
                abs(lo[1]-yb) <= tolerance and abs(hi[1]-yb) <= tolerance)
            if on_outer_boundary:
                tangent_boundary.append([lo, hi])
            elif expected is not None and (lo[0] < expected[0]-tolerance or
                    hi[0] > expected[1]+tolerance or lo[1] < expected[2]-tolerance or
                    hi[1] > expected[3]+tolerance):
                unexpected_boundary.append([lo, hi])
    return dict(rectangle_mm=list(rectangle), expected_rectangle_mm=expected,
                slabs=slabs, actual_area_mm2=area, extra_area_mm2=extra_area,
                missing_area_mm2=missing_area, unexpected_boundary_segments_mm=unexpected_boundary,
                tangent_boundary_segments_mm=tangent_boundary,
                verified=verified and not unexpected_boundary)


def aperture_feed_intersections(spec, feed_edges):
    """Pure, offline-capable audit of saved native feed_edges_mm; no file writes."""
    d = spec["dimensions_mm"]
    slot_center = d["slot_displacement"] if spec.get("aperture_layout") == "separated" else 0
    xcenter = slot_center if spec["mirror_x"] else -slot_center
    expected_x = d["feed_offset"] if spec["mirror_x"] else -d["feed_offset"]
    trace_width = (d["feed_width"] if spec.get("diagnostic_two_port")
                   or spec.get("feed_network") == "branchline" else d["branch_width"])
    # Keep the historic centerline records for existing readers.
    edges = [edge for _, sheet in sorted(feed_edges.items()) for edge in sheet]
    evaluated = {}
    for name, axis, center, crossing in (
            ("SlotX", 1, xcenter, expected_x), ("SlotY", 0, slot_center, d["feed_offset"])):
        clip_lo, clip_hi = center-d["slot_length"]/2, center+d["slot_length"]/2
        actual = [[max(lo, clip_lo), min(hi, clip_hi)]
                  for lo, hi in planar_slice_intervals(edges, axis)
                  if min(hi, clip_hi)-max(lo, clip_lo) > 1e-8]
        wanted = [crossing-trace_width/2, crossing+trace_width/2]
        half = d["slot_width"]/2
        box = [clip_lo, clip_hi, -half, half] if axis == 1 else [-half, half, clip_lo, clip_hi]
        expected = wanted+[-half, half] if axis == 1 else [-half, half]+wanted
        full = planar_rectangle_intersection(feed_edges, box, expected)
        evaluated[name] = dict(actual_intervals_mm=actual, expected_interval_mm=wanted,
                               full_rectangle=full)
    return evaluated


def hybrid_input_clearance(spec, feed_edges):
    """Check the corridor below the intended hybrid junction against native copper."""
    d = spec["dimensions_mm"]
    iw = d["hybrid_input_width"] if d["hybrid_input_length"] else d["feed_width"]
    ow = max(d["feed_width"], d["hybrid_vertical_width"])
    gap = d["hybrid_width"]-(iw+ow)/2.
    left = -d["hybrid_x"]-d["hybrid_width"]+iw/2.
    right = -d["hybrid_x"]-ow/2.
    bottom = -d["hybrid_y"]-d["hybrid_height"]
    low = max(bottom-d["hybrid_input_length"] if d["hybrid_input_length"] else -d["board_length"]/2.,
              bottom-d["output_a_detour"]-d["feed_width"]/2.)
    high = bottom-d["hybrid_horizontal_width"]/2.
    # Exclude the intended junction and the nominal trace boundaries.
    margin = 2e-7
    audit = None
    if right-left > 2*margin and high-low > 2*margin:
        box = [left+margin, right-margin, low+margin, high-margin]
        if spec["mirror_x"]:
            box[:2] = [-box[1], -box[0]]
        audit = planar_rectangle_intersection(feed_edges, box)
    return dict(parameter_clearance_mm=gap, required_clearance_mm=.3,
                native_corridor=audit, verified=gap >= .3 and (audit is None or audit["verified"]))


def verify_cp_geometry(spec, editor, state):
    # Never retain a previous pass if malformed native evidence raises below.
    state["physical_geometry_verified"] = False
    state["aperture_crossings_verified"] = False
    d, layers = spec["dimensions_mm"], spec["layers"]
    hf, hl, hu = [layers[k]["thickness_mm"] for k in ("feed", "lower", "upper")]
    zl = hf+d["lower_gap"]+hl
    zu = zl+d["upper_gap"]+hu
    bounds = {}
    for name, vertices in state["geometry_vertices_mm"].items():
        numeric = [[float(v) for v in xyz] for xyz in vertices]
        bounds[name] = [value for axis in range(3) for value in (
            min(xyz[axis] for xyz in numeric), max(xyz[axis] for xyz in numeric))]
    board_xy = [-d["board_width"]/2, d["board_width"]/2, -d["board_length"]/2, d["board_length"]/2]
    expected = {
        "FeedSubstrate": board_xy+[0, hf],
        "LowerSubstrate": board_xy+[zl-hl, zl],
        "UpperSubstrate": board_xy+[zu-hu, zu],
        "Ground": board_xy+[hf, hf],
        "Reflector": board_xy+[-d["reflector_gap"], -d["reflector_gap"]],
        "Patch": [-d["lower_side"]/2, d["lower_side"]/2]*2+[zl, zl],
        "UpperPatch": [-d["upper_side"]/2, d["upper_side"]/2]*2+[zu, zu]}
    checks = {name: all(abs(a-b) < 1e-7 for a, b in zip(bounds[name], extents))
              for name, extents in expected.items()}
    if spec.get("aperture_layout") == "separated":
        pts = []
        for a in (-1, 1):
            for b in (-1, 1):
                pts += [[-d["slot_displacement"]+a*d["slot_length"]/2, b*d["slot_width"]/2, hf],
                        [a*d["slot_width"]/2, d["slot_displacement"]+b*d["slot_length"]/2, hf]]
        if spec["mirror_x"]:
            pts = [[-x,y,z] for x,y,z in pts]
        actual = [[float(v) for v in xyz] for xyz in state["geometry_vertices_mm"]["Ground"]]
        checks["evaluated_separated_apertures"] = all(
            any(all(abs(x-y)<1e-7 for x,y in zip(p,q)) for q in actual) for p in pts)
        checks["ground_bridge_clearance"] = d["slot_displacement"]-d["slot_length"]/2-d["slot_width"]/2 >= .3
    feed_objects = ["FeedLineA", "FeedLineB"] if spec.get("diagnostic_two_port") else ["FeedLine"]
    feed_faces = [list(editor.GetFaceIDs(name)) for name in feed_objects]
    checks["connected_planar_feed_faces"] = all(len(faces) == 1 for faces in feed_faces)
    native_feed = {name: state["feed_edges_mm"][name] for name in feed_objects}
    evaluated = aperture_feed_intersections(spec, native_feed)
    for name, item in evaluated.items():
        actual, expected_crossing = item["actual_intervals_mm"], item["expected_interval_mm"]
        checks["actual_single_feed_crossing_"+name] = (
            len(actual) == 1 and all(abs(a-b) < 1e-7 for a,b in zip(actual[0], expected_crossing)))
        checks["full_aperture_feed_intersection_"+name] = item["full_rectangle"]["verified"]
    state["aperture_feed_intersections_mm"] = evaluated
    state["aperture_crossings_verified"] = all(
        checks["actual_single_feed_crossing_"+name] and checks["full_aperture_feed_intersection_"+name]
        for name in ("SlotX", "SlotY"))
    if spec.get("feed_network") == "branchline":
        state["hybrid_input_clearance"] = hybrid_input_clearance(spec, native_feed)
        checks["hybrid_input_to_output_clearance"] = state["hybrid_input_clearance"]["verified"]
    displacement = d["slot_displacement"] if spec.get("aperture_layout") == "separated" else 0
    other_feed_x = ((d["output_b_outer_x"] or d["hybrid_x"])
                    if spec.get("feed_network") == "branchline" else d["junction_offset"])
    checks["no_unintended_aperture_crossing"] = (spec.get("diagnostic_two_port") or
        other_feed_x-displacement-d["slot_length"]/2-max(d["feed_width"],d["branch_width"])/2 >= .3)
    if d["output_b_outer_x"]:
        checks["bypass_clears_slot_and_hybrid"] = (
            d["output_b_underpass"]-d["feed_width"]/2-d["slot_width"]/2 >= .3 and
            d["hybrid_y"]-d["output_b_underpass"]-
            (d["hybrid_horizontal_width"]+d["feed_width"])/2 >= .3)
    straight = d["stub_bend"]+d["stub_pitch"] if d["stub_bend"] else d["stub_length"]
    stub_w = d["feed_width"] if spec.get("diagnostic_two_port") or spec.get("feed_network")=="branchline" else d["branch_width"]
    landing = .35 if spec.get("stub_termination")=="short" else 0
    checks["orthogonal_branch_clearance"] = d["feed_offset"]-stub_w/2-straight-landing >= .3
    if spec.get("branch_transformer"):
        checks["transformer_to_stub_clearance"] = d["feed_offset"]-d["branch_transformer_width"]/2-d["stub_length"] >= .3
    if spec.get("stub_termination")=="short":
        checks["short_vias_span_feed_layer"] = all(
            abs(bounds["StubVia"+label][4])<1e-7 and abs(bounds["StubVia"+label][5]-hf)<1e-7
            for label in ("A","B"))
    state["physical_geometry_checks"] = checks
    state["evaluated_bounds_mm"] = bounds
    state["feed_face_count"] = sum(len(faces) for faces in feed_faces)
    state["physical_geometry_verified"] = all(checks.values())
    if not state["physical_geometry_verified"]:
        raise RuntimeError("Evaluated stacked CP geometry failed physical checks: "+str(checks))
