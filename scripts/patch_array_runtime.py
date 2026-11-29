# -*- coding: utf-8 -*-
"""Native AEDT geometry helper for a one-row, four-element patch array."""


def build_patch_array(spec, editor, rectangle, box, mm):
    dims = spec["dimensions_mm"]
    array = spec["array"]
    sub_h = spec["substrate"]["thickness_mm"]
    patch_names = []
    metal_names = []
    patch_bounds = []
    for index, center_x in enumerate(array["element_centers_x_mm"]):
        name = "ArrayCopper" if index == 0 else "Patch%d" % (index + 1)
        rectangle(name, "Z",
                  [mm(center_x - dims["patch_width"] / 2),
                   mm(array["patch_center_y_mm"] - dims["patch_length"] / 2), mm(sub_h)],
                  mm(dims["patch_width"]), mm(dims["patch_length"]))
        patch_names.append(name)
        patch_bounds.append([
            center_x - dims["patch_width"] / 2,
            center_x + dims["patch_width"] / 2,
            array["patch_center_y_mm"] - dims["patch_length"] / 2,
            array["patch_center_y_mm"] + dims["patch_length"] / 2,
        ])
        notch_left = "Patch%dNotchL" % (index + 1)
        notch_right = "Patch%dNotchR" % (index + 1)
        patch_bottom = array["patch_center_y_mm"] - dims["patch_length"] / 2
        rectangle(notch_left, "Z",
                  [mm(center_x - dims["feed_width"] / 2 - dims["inset_gap"]),
                   mm(patch_bottom), mm(sub_h)],
                  mm(dims["inset_gap"]), mm(dims["inset_depth"]))
        rectangle(notch_right, "Z",
                  [mm(center_x + dims["feed_width"] / 2),
                   mm(patch_bottom), mm(sub_h)],
                  mm(dims["inset_gap"]), mm(dims["inset_depth"]))
        editor.Subtract(["NAME:Selections", "Blank Parts:=", name,
                         "Tool Parts:=", notch_left + "," + notch_right],
                        ["NAME:SubtractParameters", "KeepOriginals:=", False])
        metal_names.append(name)

    widths = {
        "50": array["line_width_50_ohm_mm"],
        "70": array["line_width_70_71_ohm_mm"],
    }
    for segment in feed_segments(spec):
        x1, y1 = segment["start"]
        x2, y2 = segment["end"]
        width = segment.get("width_mm") or widths[
            "70" if segment["impedance_ohm"] > 60 else "50"]
        if abs(y2 - y1) < 1e-8:
            x_start, y_start = min(x1, x2), y1 - width / 2
            w, h = abs(x2 - x1), width
        elif abs(x2 - x1) < 1e-8:
            x_start, y_start = x1 - width / 2, min(y1, y2)
            w, h = width, abs(y2 - y1)
        else:
            raise RuntimeError("Corporate feed segments must be orthogonal")
        if w <= 0 or h <= 0:
            raise RuntimeError("Corporate feed contains a zero-length conductor segment")
        name = "Feed_" + segment["name"]
        rectangle(name, "Z", [mm(x_start), mm(y_start), mm(sub_h)], mm(w), mm(h))
        metal_names.append(name)

    editor.Unite(["NAME:Selections", "Selections:=", ",".join(metal_names)],
                 ["NAME:UniteParameters", "KeepOriginals:=", False])
    board_bottom = -dims["board_length"] / 2
    rectangle("PortSheet", "Y",
              [mm(-dims["feed_width"] / 2), mm(board_bottom), "0mm"],
              mm(dims["feed_width"]), mm(sub_h))
    box = {
        "start": ["0mm", mm(board_bottom), "0mm"],
        "end": ["0mm", mm(board_bottom), mm(sub_h)],
        "expected_port": [
            -dims["feed_width"] / 2, dims["feed_width"] / 2,
            board_bottom, board_bottom, 0, sub_h,
        ],
        "metals": ["ArrayCopper", "Ground"],
        "audit_objects": ["Substrate", "Ground", "ArrayCopper", "PortSheet", "AirBox"],
        "element_patch_bounds_mm": patch_bounds,
        "feed_path_lengths_mm": path_lengths(spec),
        "feed_segments": feed_segments(spec),
    }
    return box
