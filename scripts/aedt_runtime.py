# -*- coding: utf-8 -*-
"""Executed INSIDE AEDT's IronPython. Kept compatible with Python 2.7.

The CLI prepends CONFIG as a literal. This file does not launch another Desktop.
"""
import json
import os
import traceback
import datetime


FAR_FIELD_SETUPS = (
    ("3D", 0, 180, 1, 0, 360, 1),
    ("EH", -180, 180, 1, 0, 90, 90),
)


def run(config, desktop):
    spec = config["spec"]
    state = {"schema_version": 1, "status": "started", "stage": "initializing",
             "run_id": config.get("run_id"), "native_pid": os.getpid(),
             "project": config["project"], "design": spec["name"],
             "solve_requested": config["solve"], "validation_passed": False,
             "solved": False, "exports": {}, "warnings": []}

    def checkpoint(stage):
        state["stage"] = stage
        state["updated_utc"] = datetime.datetime.utcnow().isoformat() + "Z"
        with open(config["status"], "w") as handle:
            json.dump(state, handle, indent=2, ensure_ascii=True)

    def mm(value):
        return "%.12gmm" % value

    def ghz(value):
        return "%.12gGHz" % value

    try:
        checkpoint("new_project")
        project = desktop.NewProject()
        solution_type = "DrivenTerminal" if spec["topology"] == "cpw_slot" else "DrivenModal"
        project.InsertDesign("HFSS", spec["name"], solution_type, "")
        design = project.SetActiveDesign(spec["name"])
        editor = design.SetActiveEditor("3D Modeler")
        editor.SetModelUnits(["NAME:Units Parameter", "Units:=", "mm", "Rescale:=", False])
        boundary = design.GetModule("BoundarySetup")
        dimensions = dict(spec["dimensions_mm"])
        if spec["topology"] in ("patch", "cpw_slot", "patch_array"):
            dimensions["sub_h"] = spec["substrate"]["thickness_mm"]
        if spec["topology"] == "aperture_patch":
            dimensions["feed_sub_h"] = spec["dimensions_mm"]["feed_sub_h"]
            dimensions["patch_sub_h"] = spec["dimensions_mm"]["patch_sub_h"]
        dimensions["air_margin"] = 299.792458 / spec["band_ghz"][0] * spec["simulation"]["air_margin_lambda"]
        properties = [["NAME:" + key, "PropType:=", "VariableProp", "UserDef:=", True, "Value:=", mm(value)]
                      for key, value in sorted(dimensions.items())]
        properties.extend([
            ["NAME:f0", "PropType:=", "VariableProp", "UserDef:=", True, "Value:=", ghz(spec["frequency_ghz"])],
            ["NAME:f_start", "PropType:=", "VariableProp", "UserDef:=", True, "Value:=", ghz(spec["band_ghz"][0])],
            ["NAME:f_stop", "PropType:=", "VariableProp", "UserDef:=", True, "Value:=", ghz(spec["band_ghz"][1])]])
        design.ChangeProperty(["NAME:AllTabs", ["NAME:LocalVariableTab",
                              ["NAME:PropServers", "LocalVariables"], ["NAME:NewProps"] + properties]])

        def attrs(name, material="vacuum", solve_inside=True, color="(230 170 50)", transparency=0):
            return ["NAME:Attributes", "Name:=", name, "Flags:=", "", "Color:=", color,
                    "Transparency:=", transparency, "PartCoordinateSystem:=", "Global",
                    "UDMId:=", "", "MaterialValue:=", '"' + material + '"',
                    "SurfaceMaterialValue:=", '""', "SolveInside:=", solve_inside]

        def rectangle(name, axis, xyz, width, height):
            # HFSS's normal-Y rectangle has Width along Z and Height along X.
            # Our helper describes X/Z extents for that plane, so swap the API
            # arguments. Otherwise an edge port crosses the ground into the
            # radiator substrate while covering only part of the feed width.
            api_width, api_height = (height, width) if axis == "Y" else (width, height)
            editor.CreateRectangle(["NAME:RectangleParameters", "IsCovered:=", True,
                                    "XStart:=", xyz[0], "YStart:=", xyz[1], "ZStart:=", xyz[2],
                                    "Width:=", api_width, "Height:=", api_height, "WhichAxis:=", axis],
                                   attrs(name))

        def box(name, xyz, sizes, material="vacuum", transparency=0):
            editor.CreateBox(["NAME:BoxParameters", "XPosition:=", xyz[0], "YPosition:=", xyz[1],
                              "ZPosition:=", xyz[2], "XSize:=", sizes[0], "YSize:=", sizes[1],
                              "ZSize:=", sizes[2]], attrs(name, material, True, "(100 180 230)", transparency))

        def cylinder(name, z, height):
            editor.CreateCylinder(["NAME:CylinderParameters", "XCenter:=", "0mm", "YCenter:=", "0mm",
                                   "ZCenter:=", z, "Radius:=", "wire_radius", "Height:=", height,
                                   "WhichAxis:=", "Z", "NumSides:=", "0"],
                                  attrs(name, "pec", False))

        def pec(name, objects):
            boundary.AssignPerfectE(["NAME:" + name, "Objects:=", objects, "InfGroundPlane:=", False])

        checkpoint("geometry")
        cp_geometry = None
        array_geometry = None
        if spec["topology"] == "stacked_cp":
            cp_geometry = build_stacked_cp(spec, project, design, editor, boundary, rectangle, box, mm)
            start, end = cp_geometry["start"], cp_geometry["end"]
            state["stack_z_mm"] = cp_geometry["stack_z_mm"]
        elif spec["topology"] == "patch":
            material = "AntennaSubstrate"
            sub = spec["substrate"]
            project.GetDefinitionManager().AddMaterial([
                "NAME:" + material, "CoordinateSystemType:=", "Cartesian", "BulkOrSurfaceType:=", 1,
                ["NAME:PhysicsTypes", "set:=", ["Electromagnetic"]],
                "permittivity:=", str(sub["epsilon_r"]), "dielectric_loss_tangent:=", str(sub["loss_tangent"])])
            box("Substrate", ["-board_width/2", "-board_length/2", "0mm"],
                ["board_width", "board_length", "sub_h"], material, .55)
            rectangle("Ground", "Z", ["-board_width/2", "-board_length/2", "0mm"], "board_width", "board_length")
            rectangle("Patch", "Z", ["-patch_width/2", "-patch_length/2", "sub_h"], "patch_width", "patch_length")
            rectangle("NotchLeft", "Z", ["-feed_width/2-inset_gap", "-patch_length/2", "sub_h"],
                      "inset_gap", "inset_depth")
            rectangle("NotchRight", "Z", ["feed_width/2", "-patch_length/2", "sub_h"], "inset_gap", "inset_depth")
            editor.Subtract(["NAME:Selections", "Blank Parts:=", "Patch", "Tool Parts:=", "NotchLeft,NotchRight"],
                            ["NAME:SubtractParameters", "KeepOriginals:=", False])
            rectangle("Feed", "Z", ["-feed_width/2", "-board_length/2", "sub_h"],
                      "feed_width", "(board_length-patch_length)/2+inset_depth")
            editor.Unite(["NAME:Selections", "Selections:=", "Patch,Feed"],
                         ["NAME:UniteParameters", "KeepOriginals:=", False])
            if spec.get("metal", {}).get("model") == "copper":
                metal = spec["metal"]
                boundary.AssignFiniteCond([
                    "NAME:CopperSheets", "Objects:=", ["Ground", "Patch"],
                    "UseMaterial:=", False, "Conductivity:=", str(metal["conductivity_s_per_m"]),
                    "Permeability:=", "1", "UseThickness:=", True, "Thickness:=", mm(metal["thickness_mm"]),
                    "Roughness:=", "0um", "InfGroundPlane:=", False, "IsTwoSided:=", True])
            else:
                pec("MetalSheets", ["Ground", "Patch"])
            # The helper maps X/Z dimensions to HFSS's normal-Y convention.
            rectangle("PortSheet", "Y", ["-feed_width/2", "-board_length/2", "0mm"], "feed_width", "sub_h")
            start = ["0mm", mm(-dimensions["board_length"] / 2), "0mm"]
            end = ["0mm", mm(-dimensions["board_length"] / 2), mm(dimensions["sub_h"])]
            box("AirBox", ["-board_width/2-air_margin", "-board_length/2-air_margin", "-air_margin"],
                ["board_width+2*air_margin", "board_length+2*air_margin", "sub_h+2*air_margin"], transparency=.9)
        elif spec["topology"] == "patch_array":
            material = "AntennaSubstrate"
            sub = spec["substrate"]
            project.GetDefinitionManager().AddMaterial([
                "NAME:" + material, "CoordinateSystemType:=", "Cartesian", "BulkOrSurfaceType:=", 1,
                ["NAME:PhysicsTypes", "set:=", ["Electromagnetic"]],
                "permittivity:=", str(sub["epsilon_r"]), "dielectric_loss_tangent:=", str(sub["loss_tangent"])])
            box("Substrate", ["-board_width/2", "-board_length/2", "0mm"],
                ["board_width", "board_length", "sub_h"], material, .55)
            rectangle("Ground", "Z", ["-board_width/2", "-board_length/2", "0mm"],
                      "board_width", "board_length")
            array_geometry = build_patch_array(spec, editor, rectangle, box, mm)
            start, end = array_geometry["start"], array_geometry["end"]
            box("AirBox", ["-board_width/2-air_margin", "-board_length/2-air_margin", "-air_margin"],
                ["board_width+2*air_margin", "board_length+2*air_margin",
                 "sub_h+2*air_margin"], transparency=.9)
            state["array_geometry"] = {
                "rows": spec["array"]["rows"], "cols": spec["array"]["cols"],
                "element_centers_x_mm": spec["array"]["element_centers_x_mm"],
                "patch_bounds_mm": array_geometry["element_patch_bounds_mm"],
                "feed_path_lengths_mm": array_geometry["feed_path_lengths_mm"],
                "feed_segments": array_geometry["feed_segments"],
                "feed_path_equal": max(array_geometry["feed_path_lengths_mm"])
                - min(array_geometry["feed_path_lengths_mm"]) <= 1e-8,
                "feed_network": spec["array"]["feed_network"],
                "external_port_count": 1,
            }
            if not state["array_geometry"]["feed_path_equal"]:
                raise RuntimeError("Corporate feed electrical path geometry is not balanced")
            if spec["metal"]["model"] == "copper":
                metal = spec["metal"]
                boundary.AssignFiniteCond([
                    "NAME:ArrayCopperSheets", "Objects:=", ["ArrayCopper", "Ground"],
                    "UseMaterial:=", False, "Conductivity:=", str(metal["conductivity_s_per_m"]),
                    "Permeability:=", "1", "UseThickness:=", True, "Thickness:=", mm(metal["thickness_mm"]),
                    "Roughness:=", "0um", "InfGroundPlane:=", False, "IsTwoSided:=", True])
            else:
                pec("ArrayPEC", ["ArrayCopper", "Ground"])
        elif spec["topology"] == "aperture_patch":
            material = "AntennaSubstrate"
            sub = spec["substrate"]
            project.GetDefinitionManager().AddMaterial([
                "NAME:" + material, "CoordinateSystemType:=", "Cartesian", "BulkOrSurfaceType:=", 1,
                ["NAME:PhysicsTypes", "set:=", ["Electromagnetic"]],
                "permittivity:=", str(sub["epsilon_r"]), "dielectric_loss_tangent:=", str(sub["loss_tangent"])])
            box("FeedSubstrate", ["-board_width/2", "-board_length/2", "0mm"],
                ["board_width", "board_length", "feed_sub_h"], material, .55)
            box("RadiatorSubstrate", ["-board_width/2", "-board_length/2", "feed_sub_h"],
                ["board_width", "board_length", "patch_sub_h"], material, .55)
            rectangle("Ground", "Z", ["-board_width/2", "-board_length/2", "feed_sub_h"],
                      "board_width", "board_length")
            rectangle("GroundSlot", "Z", ["-slot_length/2", "-slot_width/2", "feed_sub_h"],
                      "slot_length", "slot_width")
            editor.Subtract(["NAME:Selections", "Blank Parts:=", "Ground", "Tool Parts:=", "GroundSlot"],
                            ["NAME:SubtractParameters", "KeepOriginals:=", False])
            rectangle("Patch", "Z", ["-patch_width/2", "-patch_length/2", "feed_sub_h+patch_sub_h"],
                      "patch_width", "patch_length")
            rectangle("FeedLine", "Z", ["-feed_width/2", "-board_length/2", "0mm"],
                      "feed_width", "board_length/2+slot_width/2+feed_stub_length")
            if "transformer_width" in dimensions:
                rectangle("FeedTransformer", "Z",
                          ["-transformer_width/2", "-slot_width/2-transformer_length", "0mm"],
                          "transformer_width", "transformer_length")
                editor.Unite(["NAME:Selections", "Selections:=", "FeedLine,FeedTransformer"],
                             ["NAME:UniteParameters", "KeepOriginals:=", False])
            if spec.get("metal", {}).get("model") == "copper":
                metal = spec["metal"]
                boundary.AssignFiniteCond([
                    "NAME:CopperSheets", "Objects:=", ["Ground", "Patch", "FeedLine"],
                    "UseMaterial:=", False, "Conductivity:=", str(metal["conductivity_s_per_m"]),
                    "Permeability:=", "1", "UseThickness:=", True, "Thickness:=", mm(metal["thickness_mm"]),
                    "Roughness:=", "0um", "InfGroundPlane:=", False, "IsTwoSided:=", True])
            else:
                pec("MetalSheets", ["Ground", "Patch", "FeedLine"])
            rectangle("PortSheet", "Y", ["-feed_width/2", "-board_length/2", "0mm"],
                      "feed_width", "feed_sub_h")
            start = ["0mm", mm(-dimensions["board_length"] / 2), "0mm"]
            end = ["0mm", mm(-dimensions["board_length"] / 2), mm(dimensions["feed_sub_h"])]
            box("AirBox", ["-board_width/2-air_margin", "-board_length/2-air_margin", "-air_margin"],
                ["board_width+2*air_margin", "board_length+2*air_margin",
                 "feed_sub_h+patch_sub_h+2*air_margin"], transparency=.9)
        elif spec["topology"] == "cpw_slot":
            cpw_port_plane_y = -dimensions["board_length"] / 2 - dimensions["cpw_feed_extension"]
            material = "AntennaSubstrate"
            sub = spec["substrate"]
            project.GetDefinitionManager().AddMaterial([
                "NAME:" + material, "CoordinateSystemType:=", "Cartesian", "BulkOrSurfaceType:=", 1,
                ["NAME:PhysicsTypes", "set:=", ["Electromagnetic"]],
                "permittivity:=", str(sub["epsilon_r"]), "dielectric_loss_tangent:=", str(sub["loss_tangent"])])
            box("Substrate", ["-board_width/2", mm(cpw_port_plane_y), "0mm"],
                ["board_width", "board_length+cpw_feed_extension", "sub_h"], material, .55)
            rectangle("Ground", "Z", ["-board_width/2", mm(cpw_port_plane_y), "sub_h"],
                      "board_width", "board_length+cpw_feed_extension")
            rectangle("SlotCut", "Z", ["-slot_width/2", "-slot_length/2", "sub_h"],
                      "slot_width", "slot_length")
            editor.Subtract(["NAME:Selections", "Blank Parts:=", "Ground", "Tool Parts:=", "SlotCut"],
                            ["NAME:SubtractParameters", "KeepOriginals:=", False])
            rectangle("CPWChannelCut", "Z",
                      ["-feed_width/2-feed_gap", mm(cpw_port_plane_y), "sub_h"],
                      "feed_width+2*feed_gap", "(board_length-slot_length)/2+cpw_feed_extension")
            editor.Subtract(["NAME:Selections", "Blank Parts:=", "Ground", "Tool Parts:=", "CPWChannelCut"],
                            ["NAME:SubtractParameters", "KeepOriginals:=", False])
            rectangle("Feed", "Z", ["-feed_width/2", mm(cpw_port_plane_y), "sub_h"],
                      "feed_width", "(board_length-slot_length)/2+feed_stub_length+cpw_feed_extension")
            if spec["metal"]["model"] == "copper":
                metal = spec["metal"]
                boundary.AssignFiniteCond([
                    "NAME:CopperSheets", "Objects:=", ["Ground", "Feed"],
                    "UseMaterial:=", False, "Conductivity:=", str(metal["conductivity_s_per_m"]),
                    "Permeability:=", "1", "UseThickness:=", True, "Thickness:=", mm(metal["thickness_mm"]),
                    "Roughness:=", "0um", "InfGroundPlane:=", False, "IsTwoSided:=", True])
            else:
                pec("MetalSheets", ["Ground", "Feed"])
            start = [mm(dimensions["feed_width"] / 2),
                     mm(-dimensions["board_length"] / 2), mm(dimensions["sub_h"])]
            end = [mm(dimensions["feed_width"] / 2 + dimensions["feed_gap"]),
                   mm(-dimensions["board_length"] / 2), mm(dimensions["sub_h"])]
            if spec["topology"] == "cpw_slot":
                box("AirBox", ["-board_width/2-air_margin", "-board_length/2", "-air_margin"],
                    ["board_width+2*air_margin", "board_length+air_margin",
                     "sub_h+2*air_margin"], transparency=.9)
                box("CPWPortDuct", ["-board_width/2-sub_h", "(-board_length/2)-cpw_feed_extension",
                                    "-3*sub_h"],
                    ["board_width+2*sub_h", "cpw_feed_extension", "sub_h+6*sub_h"], transparency=.9)
                editor.Unite(["NAME:Selections", "Selections:=", "AirBox,CPWPortDuct"],
                             ["NAME:UniteParameters", "KeepOriginals:=", False])
            else:
                box("AirBox", ["-board_width/2-air_margin", "-board_length/2-air_margin", "-air_margin"],
                    ["board_width+2*air_margin", "board_length+2*air_margin",
                     "sub_h+2*air_margin"], transparency=.9)
        elif spec["topology"] == "dipole":
            cylinder("ArmPositive", "feed_gap/2", "(total_length-feed_gap)/2")
            cylinder("ArmNegative", "-total_length/2", "(total_length-feed_gap)/2")
            rectangle("PortSheet", "Y", ["-wire_radius", "0mm", "-feed_gap/2"], "2*wire_radius", "feed_gap")
            start = ["0mm", "0mm", mm(-dimensions["feed_gap"] / 2)]
            end = ["0mm", "0mm", mm(dimensions["feed_gap"] / 2)]
            box("AirBox", ["-wire_radius-air_margin", "-wire_radius-air_margin", "-total_length/2-air_margin"],
                ["2*wire_radius+2*air_margin", "2*wire_radius+2*air_margin", "total_length+2*air_margin"], transparency=.9)
        else:
            cylinder("Rod", "feed_gap", "rod_length")
            rectangle("Ground", "Z", ["-ground_width/2", "-ground_length/2", "0mm"],
                      "ground_width", "ground_length")
            pec("GroundPEC", ["Ground"])
            rectangle("PortSheet", "Y", ["-wire_radius", "0mm", "0mm"], "2*wire_radius", "feed_gap")
            start, end = ["0mm", "0mm", "0mm"], ["0mm", "0mm", mm(dimensions["feed_gap"])]
            box("AirBox", ["-ground_width/2-air_margin", "-ground_length/2-air_margin", "-air_margin"],
                ["ground_width+2*air_margin", "ground_length+2*air_margin",
                 "rod_length+feed_gap+2*air_margin"], transparency=.9)

        checkpoint("boundaries")
        impedance = "%.12gohm" % spec["impedance_ohm"]
        if spec["topology"] == "cpw_slot":
            cpw_port_face = int(editor.GetFaceByPosition([
                "NAME:Parameters", "BodyName:=", "AirBox",
                "XPosition:=", "0mm", "YPosition:=", mm(cpw_port_plane_y),
                "ZPosition:=", mm(dimensions["sub_h"] / 2)]))
            def cpw_x_edges(object_name):
                result = []
                for edge in editor.GetEdgeIDsFromObject(object_name):
                    points = [[float(value) for value in editor.GetVertexPosition(int(vertex))]
                              for vertex in editor.GetVertexIDsFromEdge(int(edge))]
                    if (len(points) == 2
                            and all(abs(point[1] - cpw_port_plane_y) <= 1e-6 for point in points)
                            and all(abs(point[2] - dimensions["sub_h"]) <= 1e-6 for point in points)
                            and abs(points[0][0] - points[1][0]) > 1e-6):
                        result.append(int(edge))
                return result

            feed_terminal_edges = cpw_x_edges("Feed")
            ground_terminal_edges = cpw_x_edges("Ground")
            channel_half = dimensions["feed_width"] / 2 + dimensions["feed_gap"]
            left_terminal_edges = []
            right_terminal_edges = []
            for edge in ground_terminal_edges:
                points = [[float(value) for value in editor.GetVertexPosition(int(vertex))]
                          for vertex in editor.GetVertexIDsFromEdge(int(edge))]
                if max(point[0] for point in points) <= -channel_half + 1e-6:
                    left_terminal_edges.append(edge)
                elif min(point[0] for point in points) >= channel_half - 1e-6:
                    right_terminal_edges.append(edge)
            if len(feed_terminal_edges) != 1 or not left_terminal_edges or not right_terminal_edges:
                raise RuntimeError("CPW wave-port terminal edges do not cover signal and both ground rails")
            boundary.AssignWavePort([
                "NAME:Port1", "Faces:=", [cpw_port_face], "NumModes:=", 3,
                "PolarizeEField:=", False, "DoDeembed:=", False,
                "DoRenorm:=", True, "RenormValue:=", impedance,
                "UseLineModeAlignment:=", False, "UseAnalyticAlignment:=", False])
            boundary.AssignTerminal([
                "NAME:Port1_T1", "Edges:=", feed_terminal_edges,
                "ParentBndID:=", "Port1", "TerminalResistance:=", impedance])
            boundary.AssignTerminal([
                "NAME:Port1_T2", "Edges:=", left_terminal_edges,
                "ParentBndID:=", "Port1", "TerminalResistance:=", "0.000075ohm"])
            boundary.AssignTerminal([
                "NAME:Port1_T3", "Edges:=", right_terminal_edges,
                "ParentBndID:=", "Port1", "TerminalResistance:=", "0.000075ohm"])
            excitation_definitions = list(boundary.GetExcitations())
            state["cpw_excitation_definitions"] = [str(item) for item in excitation_definitions]
            if not all(any(name in str(item) for item in excitation_definitions)
                       for name in ("Port1_T1", "Port1_T2", "Port1_T3")):
                raise RuntimeError("HFSS did not register all three CPW wave-port terminals")
            state["cpw_terminals_verified"] = True
            state["cpw_terminal_roles"] = {
                "Port1_T1": "center signal",
                "Port1_T2": "left coplanar ground reference",
                "Port1_T3": "right coplanar ground reference",
            }
            state["cpw_wave_port_face_id"] = cpw_port_face
            state["cpw_deembed_distance_mm"] = 0
            state["cpw_signal_terminal_edges"] = feed_terminal_edges
            state["cpw_left_ground_terminal_edges"] = left_terminal_edges
            state["cpw_right_ground_terminal_edges"] = right_terminal_edges
            state["cpw_port_reference_impedance_ohm"] = spec["impedance_ohm"]
        else:
            boundary.AssignLumpedPort([
                "NAME:Port1", "Objects:=", ["PortSheet"], "RenormalizeAllTerminals:=", True,
                "DoDeembed:=", False,
                ["NAME:Modes", ["NAME:Mode1", "ModeNum:=", 1, "UseIntLine:=", True,
                                ["NAME:IntLine", "CoordinateSystem:=", "Global", "Start:=", start, "End:=", end],
                                "AlignmentGroup:=", 0, "CharImp:=", "Zpi", "RenormImp:=", impedance]],
                "ShowReporterFilter:=", False, "ReporterFilter:=", [True], "Impedance:=", impedance])
        if spec.get("diagnostic_two_port"):
            boundary.AssignLumpedPort([
                "NAME:Port2", "Objects:=", ["Port2Sheet"], "RenormalizeAllTerminals:=", True,
                "DoDeembed:=", False,
                ["NAME:Modes", ["NAME:Mode1", "ModeNum:=", 1, "UseIntLine:=", True,
                                ["NAME:IntLine", "CoordinateSystem:=", "Global",
                                 "Start:=", cp_geometry["port2_start"], "End:=", cp_geometry["port2_end"]],
                                "AlignmentGroup:=", 0, "CharImp:=", "Zpi", "RenormImp:=", impedance]],
                "ShowReporterFilter:=", False, "ReporterFilter:=", [True], "Impedance:=", impedance])
        if spec["topology"] == "cpw_slot":
            air_faces = [int(face) for face in editor.GetFaceIDs("AirBox")]
            radiation_faces = [face for face in air_faces if face != state["cpw_wave_port_face_id"]]
            if len(radiation_faces) < 5:
                raise RuntimeError("CPW radiation region is missing required outer faces")
            boundary.AssignRadiation(["NAME:Radiation", "Faces:=", radiation_faces,
                                      "IsFssReference:=", False, "IsForPML:=", False])
        else:
            boundary.AssignRadiation(["NAME:Radiation", "Objects:=", ["AirBox"],
                                      "IsFssReference:=", False, "IsForPML:=", False])
        checkpoint("analysis_setup")
        sim = spec["simulation"]
        for key, objects in (("surface_mesh_mm", cp_geometry["metals"] if cp_geometry else
                             (["Ground", "Feed"] if spec["topology"] == "cpw_slot" else
                              (["ArrayCopper", "Ground"] if spec["topology"] == "patch_array" else
                              (["Patch", "Ground", "FeedLine"] if spec["topology"] == "aperture_patch" else
                               (["Patch"] if spec["topology"] == "patch" else
                                 (["ArmPositive", "ArmNegative"] if spec["topology"] == "dipole" else ["Rod"])))))),
                             ("port_mesh_mm", [] if spec["topology"] == "cpw_slot" else ["PortSheet"])):
            if key in sim:
                if objects:
                    design.GetModule("MeshSetup").AssignLengthOp([
                        "NAME:" + key, "RefineInside:=", False, "Enabled:=", True, "Objects:=", objects,
                        "RestrictElem:=", False, "NumMaxElem:=", "1000000",
                        "RestrictLength:=", True, "MaxLength:=", mm(sim[key])])
        analysis = design.GetModule("AnalysisSetup")
        analysis.InsertSetup("HfssDriven", [
            "NAME:Setup1", "Frequency:=", ghz(spec["frequency_ghz"]), "MaxDeltaS:=", sim["max_delta_s"],
            "PortsOnly:=", False, "UseMatrixConv:=", False,
            "MaximumPasses:=", sim["max_passes"], "MinimumPasses:=", sim["min_passes"],
            "MinimumConvergedPasses:=", sim.get("min_converged_passes", 1),
            "PercentRefinement:=", sim.get("percent_refinement", 30),
            "IsEnabled:=", True, "BasisOrder:=", 1, "DoLambdaRefine:=", True,
            "DoMaterialLambda:=", True, "SetLambdaTarget:=", False,
            "Target:=", .3333, "UseMaxTetIncrease:=", False,
            "UseIterativeSolver:=", sim.get("linear_solver", "Direct") == "Iterative",
            "IterativeResidual:=", 1e-6])
        analysis.InsertFrequencySweep("Setup1", [
            "NAME:Sweep1", "IsEnabled:=", not sim.get("screening_only", False), "RangeType:=", "LinearCount",
            "RangeStart:=", ghz(spec["band_ghz"][0]), "RangeEnd:=", ghz(spec["band_ghz"][1]),
            "RangeCount:=", sim["sweep_points"],
            "Type:=", sim.get("sweep_type", "Interpolating"), "SaveFields:=", False, "SaveRadFields:=", False,
            "InterpTolerance:=", .5, "InterpMaxSolns:=", 250, "InterpMinSolns:=", 0,
            "InterpMinSubranges:=", 1, "InterpUseS:=", True, "InterpUsePortImped:=", False,
            "InterpUsePropConst:=", True, "ExtrapToDC:=", False])
        if "verification_band_ghz" in sim and not sim.get("screening_center_only"):
            a, b = sim["verification_band_ghz"]
            analysis.InsertFrequencySweep("Setup1", [
                "NAME:DiscreteCheck", "IsEnabled:=", True, "RangeType:=", "LinearCount",
                "RangeStart:=", ghz(a), "RangeEnd:=", ghz(b),
                "RangeCount:=", sim.get("verification_points", 3),
                "Type:=", "Discrete", "SaveFields:=", bool(cp_geometry), "SaveRadFields:=", bool(cp_geometry)])
        if cp_geometry and not sim["screening_only"]:
            a, b = sim["verification_band_ghz"]
            count = int(round((b-a)/sim["far_field_step_ghz"])) + 1
            analysis.InsertFrequencySweep("Setup1", [
                "NAME:FarFieldBand", "IsEnabled:=", True, "RangeType:=", "LinearCount",
                "RangeStart:=", ghz(a), "RangeEnd:=", ghz(b), "RangeCount:=", count,
                "Type:=", "Discrete", "SaveFields:=", True, "SaveRadFields:=", True])
        for name, ts, te, td, ps, pe, pd in FAR_FIELD_SETUPS:
            design.GetModule("RadField").InsertInfiniteSphereSetup([
                "NAME:" + name, "UseCustomRadiationSurface:=", False, "CSDefinition:=", "Theta-Phi",
                "Polarization:=", "Linear", "ThetaStart:=", str(ts) + "deg", "ThetaStop:=", str(te) + "deg",
                "ThetaStep:=", str(td) + "deg", "PhiStart:=", str(ps) + "deg",
                "PhiStop:=", str(pe) + "deg", "PhiStep:=", str(pd) + "deg", "UseLocalCS:=", False])
        state["far_field_setups"] = [list(item) for item in FAR_FIELD_SETUPS]
        editor.FitAll()
        checkpoint("validation")
        if cp_geometry:
            excitations = list(boundary.GetExcitations())
            state["excitation_definitions"] = excitations
            names = [name.split(":")[0] for name in excitations[::2]]
            state["external_port_count"] = len(names)
            expected_names = ["Port1", "Port2"] if spec.get("diagnostic_two_port") else ["Port1"]
            if sorted(names) != expected_names:
                raise RuntimeError("Unexpected external excitations in CP model: "+str(excitations))
        if spec["topology"] == "patch_array":
            excitations = list(boundary.GetExcitations())
            names = [name.split(":")[0] for name in excitations[::2]]
            state["array_geometry"]["excitation_definitions"] = [str(item) for item in excitations]
            state["array_geometry"]["external_port_count"] = len(names)
            if sorted(names) != ["Port1"]:
                raise RuntimeError("A 1x4 corporate array must expose exactly one external port")
        # Record evaluated vertices: a legal model alone does not prove that the
        # port reaches the intended conductors or that the stack was built correctly.
        audit_objects = ([] if spec["topology"] == "cpw_slot" else ["PortSheet"]) + ["AirBox"]
        if spec["topology"] == "cpw_slot":
            audit_objects.extend(["Substrate", "Ground", "Feed"])
        if spec["topology"] == "patch_array":
            audit_objects.extend(["Substrate", "Ground", "ArrayCopper"])
        if spec["topology"] == "aperture_patch":
            audit_objects.extend(["FeedSubstrate", "RadiatorSubstrate", "Ground", "Patch", "FeedLine"])
        if cp_geometry:
            audit_objects.extend(cp_geometry["audit_objects"])
        state["geometry_vertices_mm"] = {}
        for object_name in audit_objects:
            state["geometry_vertices_mm"][object_name] = [
                list(editor.GetVertexPosition(int(vertex)))
                for vertex in editor.GetVertexIDsFromObject(object_name)]
        if spec["topology"] == "cpw_slot":
            air_vertices = [[float(value) for value in vertex]
                            for vertex in state["geometry_vertices_mm"]["AirBox"]]
            air_bounds = [value for axis in range(3) for value in (
                min(vertex[axis] for vertex in air_vertices),
                max(vertex[axis] for vertex in air_vertices))]
            port_y = -dimensions["board_length"] / 2 - dimensions["cpw_feed_extension"]
            expected_air_bounds = [
                -dimensions["board_width"] / 2 - dimensions["air_margin"],
                dimensions["board_width"] / 2 + dimensions["air_margin"],
                port_y, dimensions["board_length"] / 2 + dimensions["air_margin"],
                -dimensions["air_margin"], dimensions["sub_h"] + dimensions["air_margin"]]
            state["cpw_air_region_bounds_mm"] = air_bounds
            state["cpw_air_region_expected_bounds_mm"] = expected_air_bounds
            state["cpw_air_region_verified"] = all(
                abs(actual - expected) < 1e-6
                for actual, expected in zip(air_bounds, expected_air_bounds))
            if not state["cpw_air_region_verified"]:
                raise RuntimeError("CPW air region does not preserve the port plane and specified radiation margins")
        if cp_geometry:
            feed_names = ["FeedLineA", "FeedLineB"] if spec.get("diagnostic_two_port") else ["FeedLine"]
            state["feed_edges_mm"] = {
                name: [[list(editor.GetVertexPosition(int(vertex)))
                        for vertex in editor.GetVertexIDsFromEdge(int(edge))]
                       for edge in editor.GetEdgeIDsFromObject(name)]
                for name in feed_names}
            verify_cp_geometry(spec, editor, state)
        if spec["topology"] in ("patch", "aperture_patch", "cpw_slot", "stacked_cp", "patch_array"):
            port_y = (-dimensions["board_length"] / 2 - dimensions["cpw_feed_extension"]
                      if spec["topology"] == "cpw_slot" else -dimensions["board_length"] / 2)
            if spec["topology"] == "cpw_slot":
                port_vertices = [[float(value) for value in editor.GetVertexPosition(int(vertex))]
                                 for vertex in editor.GetVertexIDsFromFace(state["cpw_wave_port_face_id"])]
                actual_port_bounds = [value for coordinate in range(3) for value in (
                    min(v[coordinate] for v in port_vertices), max(v[coordinate] for v in port_vertices))]
                expected_port_bounds = [
                    -dimensions["board_width"] / 2 - dimensions["sub_h"],
                    dimensions["board_width"] / 2 + dimensions["sub_h"],
                    port_y, port_y, -3 * dimensions["sub_h"],
                    dimensions["sub_h"] + 3 * dimensions["sub_h"]]
            else:
                port_vertices = [[float(value) for value in vertex]
                                 for vertex in state["geometry_vertices_mm"]["PortSheet"]]
                expected_port_bounds = (cp_geometry["expected_port"] if cp_geometry else
                    (array_geometry["expected_port"] if array_geometry else [
                    -dimensions["feed_width"] / 2, dimensions["feed_width"] / 2,
                    -dimensions["board_length"] / 2, -dimensions["board_length"] / 2,
                    0, dimensions["feed_sub_h"] if spec["topology"] == "aperture_patch"
                    else dimensions["sub_h"]]))
                actual_port_bounds = []
                for coordinate in range(3):
                    actual_port_bounds.extend([min(v[coordinate] for v in port_vertices),
                                               max(v[coordinate] for v in port_vertices)])
            state["port_bounds_mm"] = actual_port_bounds
            state["port_geometry_verified"] = all(
                abs(a - b) < 1e-7 for a, b in zip(actual_port_bounds, expected_port_bounds))
            if not state["port_geometry_verified"]:
                raise RuntimeError("Evaluated port does not span its required conductors and dielectric cross-section")
            if spec["topology"] == "cpw_slot":
                port_face_vertices = [[float(value) for value in editor.GetVertexPosition(int(vertex))]
                                      for vertex in editor.GetVertexIDsFromFace(state["cpw_wave_port_face_id"])]
                state["cpw_wave_port_face_vertices_mm"] = port_face_vertices
                def has_vertex(object_name, expected):
                    for vertex in state["geometry_vertices_mm"][object_name]:
                        actual = [float(value) for value in vertex]
                        if all(abs(a - b) < 1e-6 for a, b in zip(actual, expected)):
                            return True
                    return False

                feed_vertices = [[float(value) for value in vertex]
                                 for vertex in state["geometry_vertices_mm"]["Feed"]]
                feed_bounds = [value for axis in range(3) for value in (
                    min(vertex[axis] for vertex in feed_vertices),
                    max(vertex[axis] for vertex in feed_vertices))]
                expected_feed_bounds = [
                    -dimensions["feed_width"] / 2, dimensions["feed_width"] / 2,
                    port_y,
                    -dimensions["slot_length"] / 2 + dimensions["feed_stub_length"],
                    dimensions["sub_h"], dimensions["sub_h"]]
                state["feed_bounds_mm"] = feed_bounds
                state["feed_geometry_verified"] = all(
                    abs(a - b) < 1e-6 for a, b in zip(feed_bounds, expected_feed_bounds))
                ground_name = "Ground"
                slot_corners = [
                    [-dimensions["slot_width"] / 2, -dimensions["slot_length"] / 2, dimensions["sub_h"]],
                    [dimensions["slot_width"] / 2, -dimensions["slot_length"] / 2, dimensions["sub_h"]],
                    [-dimensions["slot_width"] / 2, dimensions["slot_length"] / 2, dimensions["sub_h"]],
                    [dimensions["slot_width"] / 2, dimensions["slot_length"] / 2, dimensions["sub_h"]]]
                channel_edges = [
                    [-dimensions["feed_width"] / 2 - dimensions["feed_gap"],
                     port_y, dimensions["sub_h"]],
                    [dimensions["feed_width"] / 2 + dimensions["feed_gap"],
                     port_y, dimensions["sub_h"]],
                    [-dimensions["feed_width"] / 2 - dimensions["feed_gap"],
                     -dimensions["slot_length"] / 2, dimensions["sub_h"]],
                    [dimensions["feed_width"] / 2 + dimensions["feed_gap"],
                     -dimensions["slot_length"] / 2, dimensions["sub_h"]]]
                state["slot_corners_verified"] = all(
                    has_vertex(ground_name, point) for point in slot_corners)
                state["cpw_channel_edges_verified"] = all(
                    has_vertex(ground_name, point) for point in channel_edges)

                def x_edge_intervals(object_name, y_ref, z_ref):
                    intervals = []
                    for edge in editor.GetEdgeIDsFromObject(object_name):
                        points = [[float(value) for value in editor.GetVertexPosition(int(vertex))]
                                  for vertex in editor.GetVertexIDsFromEdge(int(edge))]
                        if len(points) != 2:
                            continue
                        a, b = points
                        if (abs(a[1] - y_ref) <= 1e-6 and abs(b[1] - y_ref) <= 1e-6
                                and abs(a[2] - z_ref) <= 1e-6 and abs(b[2] - z_ref) <= 1e-6
                                and abs(a[0] - b[0]) > 1e-6):
                            intervals.append([min(a[0], b[0]), max(a[0], b[0])])
                    return intervals

                def overlap_length(left, right):
                    return sum(max(0, min(a[1], b[1]) - max(a[0], b[0]))
                               for a in left for b in right)

                def point_on_intervals(x, intervals):
                    return any(a - 1e-6 <= x <= b + 1e-6 for a, b in intervals)

                port_z = dimensions["sub_h"]
                port_x = [point[0] for point in port_face_vertices]
                port_edges = [[min(port_x), max(port_x)]]
                feed_edges = x_edge_intervals("Feed", port_y, port_z)
                ground_edges = x_edge_intervals("Ground", port_y, port_z)
                channel_half = dimensions["feed_width"] / 2 + dimensions["feed_gap"]
                left_ground = [edge for edge in ground_edges if edge[1] <= -channel_half + 1e-6]
                right_ground = [edge for edge in ground_edges if edge[0] >= channel_half - 1e-6]
                feed_contact = overlap_length(port_edges, feed_edges)
                left_ground_contact = overlap_length(port_edges, left_ground)
                right_ground_contact = overlap_length(port_edges, right_ground)
                state["cpw_wave_port_face_verified"] = (
                    len(port_face_vertices) == 4
                    and all(abs(point[1] - port_y) <= 1e-6 for point in port_face_vertices)
                    and state["port_geometry_verified"]
                    and feed_contact > 1e-6 and left_ground_contact > 1e-6
                    and right_ground_contact > 1e-6)
                state["cpw_port_contact_evidence"] = {
                    "port_x_edge_intervals_mm": port_edges,
                    "feed_x_edge_intervals_mm": feed_edges,
                    "ground_x_edge_intervals_mm": ground_edges,
                    "signal_overlap_mm": feed_contact,
                    "left_ground_overlap_mm": left_ground_contact,
                    "right_ground_overlap_mm": right_ground_contact,
                    "wave_port_face_id": state["cpw_wave_port_face_id"],
                    "wave_port_face_vertices_mm": port_face_vertices,
                }
                state["cpw_port_contacts_verified"] = all((
                    state["cpw_wave_port_face_verified"], feed_contact > 1e-6,
                    left_ground_contact > 1e-6, right_ground_contact > 1e-6))
                state["cpw_geometry_verified"] = all((
                    state["feed_geometry_verified"], state["slot_corners_verified"],
                    state["cpw_channel_edges_verified"], state["cpw_port_contacts_verified"],
                    state["port_geometry_verified"]))
                if not state["cpw_geometry_verified"]:
                    raise RuntimeError("Native CPW feed, slot, channel or port vertices failed physical geometry review")
            if spec["topology"] == "patch_array":
                def object_bounds(name):
                    vertices = [[float(value) for value in vertex]
                                for vertex in state["geometry_vertices_mm"][name]]
                    return [value for axis in range(3) for value in (
                        min(vertex[axis] for vertex in vertices),
                        max(vertex[axis] for vertex in vertices))]

                air_bounds = object_bounds("AirBox")
                expected_air_bounds = [
                    -dimensions["board_width"] / 2 - dimensions["air_margin"],
                    dimensions["board_width"] / 2 + dimensions["air_margin"],
                    -dimensions["board_length"] / 2 - dimensions["air_margin"],
                    dimensions["board_length"] / 2 + dimensions["air_margin"],
                    -dimensions["air_margin"],
                    dimensions["sub_h"] + dimensions["air_margin"]]
                copper_bounds = object_bounds("ArrayCopper")
                patch_bounds = array_geometry["element_patch_bounds_mm"]
                copper_contains_elements = all(
                    copper_bounds[0] <= bounds[0] + 1e-6
                    and copper_bounds[1] >= bounds[1] - 1e-6
                    and copper_bounds[2] <= bounds[2] + 1e-6
                    and copper_bounds[3] >= bounds[3] - 1e-6
                    and abs(copper_bounds[5] - dimensions["sub_h"]) <= 1e-6
                    for bounds in patch_bounds)
                state["array_geometry"]["air_region_bounds_mm"] = air_bounds
                state["array_geometry"]["air_region_expected_bounds_mm"] = expected_air_bounds
                state["array_geometry"]["air_region_verified"] = all(
                    abs(actual - expected) < 1e-6
                    for actual, expected in zip(air_bounds, expected_air_bounds))
                state["array_geometry"]["array_copper_bounds_mm"] = copper_bounds
                state["array_geometry"]["copper_contains_elements"] = copper_contains_elements
                state["array_geometry"]["port_geometry_verified"] = state["port_geometry_verified"]
                state["array_geometry_verified"] = all((
                    state["port_geometry_verified"],
                    state["array_geometry"]["feed_path_equal"],
                    state["array_geometry"]["air_region_verified"],
                    copper_contains_elements,
                    state["array_geometry"]["external_port_count"] == 1))
                if not state["array_geometry_verified"]:
                    raise RuntimeError("Native 1x4 element, corporate-feed, port or air-region geometry checks failed")
            if spec.get("diagnostic_two_port"):
                vertices = [[float(v) for v in xyz] for xyz in state["geometry_vertices_mm"]["Port2Sheet"]]
                actual = [value for axis in range(3) for value in (
                    min(xyz[axis] for xyz in vertices), max(xyz[axis] for xyz in vertices))]
                state["port2_bounds_mm"] = actual
                state["port2_geometry_verified"] = all(abs(a-b)<1e-7 for a,b in zip(
                    actual, cp_geometry["port2_expected"]))
                if not state["port2_geometry_verified"]:
                    raise RuntimeError("Diagnostic port2 geometry does not span intended feed and ground")
        # HFSS 2023 R1 documents 1 as valid and 0 as invalid.
        valid = int(design.ValidateDesign())
        state["validation_code"] = valid
        state["validation_passed"] = valid == 1
        project.SaveAs(config["project"], True)
        state["actual_project"] = project.GetName()
        state["actual_design"] = design.GetName()
        if not state["validation_passed"]:
            raise RuntimeError("HFSS ValidateDesign failed; inspect Desktop messages and the saved project")
        state["status"] = "built"
        checkpoint("saved")
        if config["solve"]:
            checkpoint("solving")
            design.AnalyzeAll()
            state["solved"] = True
            # S11 exports are mandatory evidence when solve is requested.
            checkpoint("exporting")
            report = design.GetModule("ReportSetup")
            sweep_solution = ("Setup1 : LastAdaptive" if sim.get("screening_center_only") else
                              ("Setup1 : DiscreteCheck" if sim.get("screening_only", False)
                               else "Setup1 : Sweep1"))
            report_type = "Terminal Solution Data" if spec["topology"] == "cpw_slot" else "Modal Solution Data"
            port_name = "Port1_T1" if spec["topology"] == "cpw_slot" else "Port1"
            s_parameter = "St" if spec["topology"] == "cpw_slot" else "S"
            s11_expression = "dB(%s(%s,%s))" % (s_parameter, port_name, port_name)
            report.CreateReport("S11", report_type, "Rectangular Plot", sweep_solution,
                                ["Domain:=", "Sweep"], ["Freq:=", ["All"]],
                                ["X Component:=", "Freq", "Y Component:=", [s11_expression]])
            s11_path = os.path.join(config["output_dir"], "s11.csv")
            report.ExportToFile("S11", s11_path, False)
            state["exports"]["s11"] = s11_path
            def modal_report(name, filename, quantities, solution=sweep_solution, frequencies=None):
                report.CreateReport(name, report_type, "Rectangular Plot", solution,
                                    ["Domain:=", "Sweep"], ["Freq:=", frequencies or ["All"]],
                                    ["X Component:=", "Freq", "Y Component:=", quantities])
                path = os.path.join(config["output_dir"], filename)
                report.ExportToFile(name, path, False)
                if not os.path.isfile(path) or os.path.getsize(path) < 20:
                    raise RuntimeError("HFSS exported no data for " + name)
                state["exports"][name] = path
            port_name = "Port1_T1" if spec["topology"] == "cpw_slot" else "Port1"
            s_prefix = "St" if spec["topology"] == "cpw_slot" else "S"
            z_prefix = "Zt" if spec["topology"] == "cpw_slot" else "Z"
            matching = ["VSWR(%s)" % port_name, "re(%s(%s,%s))" % (z_prefix, port_name, port_name),
                        "im(%s(%s,%s))" % (z_prefix, port_name, port_name),
                        "re(%s(%s,%s))" % (s_prefix, port_name, port_name),
                        "im(%s(%s,%s))" % (s_prefix, port_name, port_name)]
            modal_report("VSWR_Linear", "vswr.csv", ["VSWR(%s)" % port_name])
            modal_report("VSWR_dB", "vswr_db.csv", ["dB(VSWR(%s))" % port_name])
            modal_report("InputImpedance", "impedance.csv",
                         ["re(%s(%s,%s))" % (z_prefix, port_name, port_name),
                          "im(%s(%s,%s))" % (z_prefix, port_name, port_name)])
            modal_report("Matching_Target", "matching_target.csv", matching, "Setup1 : LastAdaptive",
                         [ghz(spec["frequency_ghz"])])
            modal_report("VSWR_dB_Target", "vswr_db_target.csv", ["dB(VSWR(%s))" % port_name],
                         "Setup1 : LastAdaptive", [ghz(spec["frequency_ghz"])])
            if "verification_band_ghz" in sim and not sim.get("screening_center_only"):
                modal_report("Matching_DiscreteCheck", "matching_discrete.csv", matching, "Setup1 : DiscreteCheck")
            if cp_geometry and not sim["screening_only"]:
                modal_report("Matching_Dense", "matching_dense.csv", matching, "Setup1 : FarFieldBand")
                modal_report("VSWR_dB_Dense", "vswr_db_dense.csv", ["dB(VSWR(%s))" % port_name],
                             "Setup1 : FarFieldBand")
            if spec.get("diagnostic_two_port"):
                quantities = [part+"(S(Port%d,Port%d))" % (i,j)
                              for i in (1,2) for j in (1,2) for part in ("re","im")]
                modal_report("TwoPortMatrix", "two_port.csv", quantities, "Setup1 : LastAdaptive")
                export_twoport_basis(spec, design, report, config["output_dir"], state, ghz)
            elif cp_geometry:
                checkpoint("exporting_cp")
                export_cp_reports(spec, design, report, config["output_dir"], state, ghz)
            if spec["topology"] == "aperture_patch":
                try:
                    calculator = design.GetModule("FieldsReporter")
                    dielectric_loss = {}
                    for object_name in ("FeedSubstrate", "RadiatorSubstrate"):
                        calculator.CalcStack("clear")
                        calculator.EnterQty("VolumeLossDensity")
                        calculator.EnterVol(object_name)
                        calculator.CalcOp("Integrate")
                        calculator.ClcEval("Setup1 : LastAdaptive",
                                           ["Freq:=", ghz(spec["frequency_ghz"]), "Phase:=", "0deg"])
                        raw_loss = list(
                            calculator.GetTopEntryValue("Setup1 : LastAdaptive",
                                                        ["Freq:=", ghz(spec["frequency_ghz"]),
                                                         "Phase:=", "0deg"]))
                        values = [float(value) for value in raw_loss]
                        if not values or any(abs(value - values[0]) > 1e-9 for value in values):
                            raise RuntimeError("Volume loss integral returned inconsistent values")
                        dielectric_loss[object_name] = {
                            "value_w": values[0], "hfss_repeated_value_count": len(values)}
                    loss_path = os.path.join(config["output_dir"], "dielectric_loss.json")
                    with open(loss_path, "w") as handle:
                        json.dump({"unit": "W", "frequency_ghz": spec["frequency_ghz"],
                                   "volume_loss_integrals": dielectric_loss}, handle, indent=2)
                    state["exports"]["dielectric_loss"] = loss_path
                except Exception as exc:
                    state["warnings"].append("Dielectric loss integration failed: " + str(exc))
            # Gain is evaluated only at the adaptive frequency (fields are not saved at sweep points).
            try:
                report.CreateReport("RealizedGain", "Far Fields", "Rectangular Plot", "Setup1 : LastAdaptive",
                                    ["Context:=", "3D"],
                                    ["Freq:=", [ghz(spec["frequency_ghz"])], "Theta:=", ["All"], "Phi:=", ["All"]],
                                    ["X Component:=", "Theta", "Y Component:=", ["dB(RealizedGainTotal)"]])
                gain_path = os.path.join(config["output_dir"], "realized_gain.csv")
                report.ExportToFile("RealizedGain", gain_path, False)
                if not os.path.isfile(gain_path) or os.path.getsize(gain_path) < 20:
                    raise RuntimeError("HFSS exported no far-field gain data")
                state["exports"]["realized_gain"] = gain_path
                report.CreateReport("RealizedGain_3D", "Far Fields", "3D Polar Plot", "Setup1 : LastAdaptive",
                                    ["Context:=", "3D"],
                                    ["Freq:=", [ghz(spec["frequency_ghz"])], "Theta:=", ["All"], "Phi:=", ["All"]],
                                    ["Phi Component:=", "Phi", "Theta Component:=", "Theta",
                                     "Mag Component:=", ["dB(RealizedGainTotal)"]])
                cuts = (("0deg", "H_Plane_Phi0"), ("90deg", "E_Plane_Phi90")) if spec["topology"] in (
                    "patch", "patch_array", "aperture_patch", "stacked_cp") else (
                    ("0deg", "Phi0_Cut"), ("90deg", "Phi90_Cut"))
                for phi, label in cuts:
                    report.CreateReport(label, "Far Fields", "Radiation Pattern", "Setup1 : LastAdaptive",
                                        ["Context:=", "EH"],
                                        ["Freq:=", [ghz(spec["frequency_ghz"])], "Theta:=", ["All"], "Phi:=", [phi]],
                                        ["Ang Component:=", "Theta", "Mag Component:=", ["dB(RealizedGainTotal)"]])
                    report.ExportToFile(label, os.path.join(config["output_dir"], label + ".csv"), False)
                report.CreateReport("Antenna_Efficiency", "Antenna Parameters", "Rectangular Plot", "Setup1 : LastAdaptive",
                                    ["Context:=", "3D"], ["Freq:=", [ghz(spec["frequency_ghz"])]],
                                    ["X Component:=", "Freq",
                                     "Y Component:=", ["RadiationEfficiency", "TotalEfficiency",
                                                       "PeakDirectivity", "PeakGain", "PeakRealizedGain",
                                                       "IncidentPower", "AcceptedPower", "RadiatedPower"]])
                efficiency_path = os.path.join(config["output_dir"], "efficiency.csv")
                report.ExportToFile("Antenna_Efficiency", efficiency_path, False)
                if not os.path.isfile(efficiency_path) or os.path.getsize(efficiency_path) < 20:
                    raise RuntimeError("HFSS exported no antenna-efficiency data")
                state["exports"]["efficiency"] = efficiency_path
                if spec["topology"] == "aperture_patch":
                    report.CreateReport("PolarizationLudwig3", "Far Fields", "Rectangular Plot",
                                        "Setup1 : LastAdaptive", ["Context:=", "EH"],
                                        ["Freq:=", [ghz(spec["frequency_ghz"])],
                                         "Theta:=", ["All"], "Phi:=", ["0deg"]],
                                        ["X Component:=", "Theta",
                                         "Y Component:=", ["dB(RealizedGainL3X)", "dB(RealizedGainL3Y)"]])
                    polarization_path = os.path.join(config["output_dir"], "polarization_ludwig3.csv")
                    report.ExportToFile("PolarizationLudwig3", polarization_path, False)
                    if not os.path.isfile(polarization_path) or os.path.getsize(polarization_path) < 20:
                        raise RuntimeError("HFSS exported no Ludwig-3 polarization data")
                    state["exports"]["polarization_ludwig3"] = polarization_path
            except Exception as exc:
                state["warnings"].append("Far-field or efficiency export failed: " + str(exc))
            try:
                design.ExportConvergence("Setup1", [], os.path.join(config["output_dir"], "convergence.txt"))
                state["exports"]["convergence"] = os.path.join(config["output_dir"], "convergence.txt")
            except Exception as exc:
                state["warnings"].append("Convergence export failed: " + str(exc))
            project.Save()
        state["status"] = "completed"
        checkpoint("completed")
        desktop.CloseProject(project.GetName())
    except Exception:
        state["status"] = "failed"
        state["error"] = traceback.format_exc()
        try:
            project.SaveAs(config["project"], True)
        except Exception:
            pass
        checkpoint(state["stage"])
        raise


if __name__ == "__main__":
    import ScriptEnv
    ScriptEnv.Initialize("Ansoft.ElectronicsDesktop")
    run(CONFIG, oDesktop)
