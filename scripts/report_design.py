#!/usr/bin/env python
"""Write the Chinese review for this project's validated 2.45-GHz FR4 aperture example."""
import argparse
import hashlib
import json
from pathlib import Path

from results import frequency_column, numeric_rows, read_csv
from specification import SpecError


def link(label, path):
    return "[%s](<%s>)" % (label, Path(path).resolve().as_posix())


def read_verification(path):
    evidence = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if evidence.get("status") != "passed":
        raise SpecError("Engineering review requires passed numerical verification")
    for role in ("reference", "check"):
        root = Path(evidence[role])
        for name, digest in evidence["evidence_sha256"][role].items():
            if hashlib.sha256((root / name).read_bytes()).hexdigest() != digest:
                raise SpecError("Verification evidence changed: " + str(root / name))
    return evidence


def write_review(verification, audit, output, air_verification=None):
    verification, audit, output = map(lambda p: Path(p).resolve(), (verification, audit, output))
    evidence = read_verification(verification)
    air_evidence = read_verification(air_verification) if air_verification else None
    if air_evidence and Path(air_evidence["check"]).resolve() != Path(evidence["reference"]).resolve():
        raise SpecError("Air and mesh verification must form a connected solution chain")
    if output.exists():
        raise SpecError("Review output already exists")
    root = Path(evidence["check"])
    spec = json.loads((root / "design_spec.json").read_text(encoding="utf-8-sig"))
    audit_data = json.loads(audit.read_text(encoding="utf-8-sig"))
    if (spec["topology"] != "aperture_patch" or audit_data.get("warnings")
            or Path(audit_data["project"]).resolve() != root / (spec["name"] + ".aedt")):
        raise SpecError("A warning-free native audit of the verified aperture project is required")
    m = evidence["metrics"]["check"]
    reference = evidence["metrics"]["reference"]
    d, sim, targets = spec["dimensions_mm"], spec["simulation"], spec["targets"]
    expected = {"vswr_db_max": 2, "broadside_gain_dbi": 5, "front_to_back_db": 15,
                "cross_pol_isolation_db": 15, "match_band_ghz": [2.4, 2.5], "match_band_s11_db": -10}
    if (spec["frequency_ghz"] != 2.45 or spec["substrate"]["epsilon_r"] != 4.4
            or spec["substrate"]["loss_tangent"] != .02 or spec["metal"]["model"] != "copper"
            or spec["metal"]["thickness_mm"] != .035
            or spec["metal"]["conductivity_s_per_m"] != 5.8e7
            or any(targets.get(key) != value for key, value in expected.items())
            or spec["band_ghz"] != [2.3, 2.65] or sim["sweep_points"] != 141):
        raise SpecError("This review format is scoped to the project's 2.45-GHz FR4 acceptance example")
    rows = read_csv(root / "s11.csv")
    fi, scale = frequency_column(rows)
    gi = next(i for i, h in enumerate(rows[0]) if "dB(S(Port1,Port1))" in h)
    band = targets["match_band_ghz"]
    points = [(f * scale, db) for f, db in numeric_rows(rows, fi, [gi], strict=True)
              if band[0] - 1e-9 <= f * scale <= band[1] + 1e-9]
    if len(points) < 3:
        raise SpecError("Missing target-band sweep evidence")
    worst = max(points, key=lambda point: point[1])
    z = m["matching_at_target"]
    intervals = m["match_band_intervals_ghz"]
    covering = next((a, b) for a, b in intervals if a <= band[0] and b >= band[1])
    details = m["convergence_details"]
    difference = evidence["differences"]
    loss = audit_data["dielectric_loss_w"]
    feed_loss = loss["FeedSubstrate"]["value_w"]
    radiator_loss = loss["RadiatorSubstrate"]["value_w"]
    power = m["power_balance"]
    pmin, pmax, pymin, pymax, pzmin, pzmax = json.loads(
        (root / "aedt_status.json").read_text(encoding="utf-8-sig"))["port_bounds_mm"]
    lines = [
        "# 2.45 GHz 孔径耦合单贴片天线：设计与验收",
        "",
        "状态：标称材料模型已由本机 HFSS 2023 R1 实际求解，通过模型检查、实际端口坐标检查、"
        "全部约定性能指标和固定几何的独立数值复核。结果适用于本报告记录的模型。",
        "",
        "工程：" + link(spec["name"] + ".aedt", root / (spec["name"] + ".aedt")) + "。"
        "保存或迁移时须同时保留旁边的 `" + spec["name"] + ".aedtresults/`，以保留已求解数据。",
        "",
        "## 性能验收",
        "",
        "| 项目 | 要求 | 严格复核工程结果 |",
        "|---|---|---|",
        "| 2.45 GHz 原生 dB(VSWR) | <2 dB | %.6f dB |" % m["native_vswr_db_at_target"],
        "| 2.45 GHz 线性 VSWR | <1.2589254118 | %.9f |" % m["vswr_linear_at_target"],
        "| 2.45 GHz S11 | <−18.8145443 dB | %.6f dB |" % m["s11_at_target_db"],
        "| 2.40–2.50 GHz S11 | 全带≤−10 dB | %d 个带内扫频样本均通过；最差 %.6f dB（%.4f GHz） |" %
        (len(points), worst[1], worst[0]),
        "| 2.45 GHz 正前方总实现增益 | ≥5 dBi | %.6f dBi |" % m["broadside_realized_gain_dbi"],
        "| 2.45 GHz 轴向前后比 | ≥15 dB | %.6f dB |" % m["broadside_front_to_back_db"],
        "| 正前方 Ludwig-3 极化隔离 | ≥15 dB | %.6f dB |" % m["cross_pol_isolation_db"],
        "",
        "正前方实现增益相对 5 dBi 要求的标称仿真余量为 %.4f dB。"
        "该余量尚未覆盖材料和制造公差，实物增益是否达标需要容差分析和测量确认。" %
        (m["broadside_realized_gain_dbi"] - targets["broadside_gain_dbi"]),
        "",
        "−10 dB 带宽交点由 2.5 MHz 输出步长的扫频插值得到，约 %.6f–%.6f GHz（%.3f MHz）。"
        "额外的三个离散频点为实际频域解；扫频采样不构成任意采样间隔内的数学保证。" %
        (covering[0], covering[1], (covering[1] - covering[0]) * 1000),
        "",
        "| 独立离散频点 | S11 |",
        "|---|---:|",
    ]
    lines.extend("| %.4f GHz | %.6f dB |" % (item["frequency_ghz"], item["s11_db"])
                 for item in m["discrete_verification"])
    lines.extend([
        "",
        "中心端口阻抗为 %.6f %+.6fj Ω，复 S11 为 %.9f %+.9fj。"
        "复阻抗、复 S11、线性 VSWR 与原生 dB(VSWR) 已交叉核对。" %
        (z["resistance_ohm"], z["reactance_ohm"], z["s_real"], z["s_imag"]),
        "",
        "极化验收方向为 Theta=0°、Phi=0°，Ludwig-3 Y 为共极化、X 为交叉极化；"
        "Theta=1° 的补充隔离为 %.3f dB。该方向的高隔离值与理想对称模型有关，不代表全空间极化隔离。" %
        m["near_axis_cross_pol_isolation_db"],
        "",
        "轴向前后比使用 Theta=0° 与 180°。正前方相对整个后半球最大辐射值的差为 %.3f dB，"
        "最大后半球辐射位于 Theta=%.0f°、Phi=%.0f°。"
        "因此，15 dB 的验收结论适用于轴向定义。" %
        (m["broadside_to_peak_rear_db"], m["peak_rear_direction_deg"]["theta"],
         m["peak_rear_direction_deg"]["phi"]),
        "",
        "E/H 面半功率波束宽度约 %.2f° / %.2f°；全空间峰值实现增益 %.4f dBi，"
        "峰值偏离正前方 %.0f°。" %
        (m["principal_planes"]["E_phi90"]["hpbw_deg"],
         m["principal_planes"]["H_phi0"]["hpbw_deg"],
         m["peak_sampled_realized_gain_dbi"], m["peak_gain_direction_deg"]["theta"]),
        "",
        "## 物理结构",
        "",
        "单个矩形辐射贴片，双层 FR4，横向开槽地板、背面微带馈线与开路枝节，"
        "在槽输入侧增加真实印制微带阻抗变换段。板内只有一个辐射贴片。",
        "",
        "| 参数 | 数值 |",
        "|---|---:|",
        "| 板宽 × 板长 | %.6f × %.6f mm |" % (d["board_width"], d["board_length"]),
        "| 贴片宽 × 长 | %.6f × %.6f mm |" % (d["patch_width"], d["patch_length"]),
        "| 馈电层 / 辐射层厚度 | %.6f / %.6f mm |" % (d["feed_sub_h"], d["patch_sub_h"]),
        "| 槽长 × 宽 | %.6f × %.6f mm |" % (d["slot_length"], d["slot_width"]),
        "| 50 Ω 馈线宽度 | %.9f mm |" % d["feed_width"],
        "| 开路枝节长度 | %.9f mm |" % d["feed_stub_length"],
        "| 印制变换段宽 × 长 | %.9f × %.9f mm |" % (d["transformer_width"], d["transformer_length"]),
        "",
        "两块介质均使用 εr=4.4、tanδ=0.02；铜为 35 μm 光滑有限电导率薄层，σ=5.8×10⁷ S/m。"
        "端口固定为 50 Ω，保持原物理参考平面且不去嵌。实际端口范围："
        "X=[%.9f, %.9f] mm，Y=[%.6f, %.6f] mm，Z=[%.6f, %.6f] mm。" %
        (pmin, pmax, pymin, pymax, pzmin, pzmax),
        "",
        "本次重新设计修正了旧版 Y 法向矩形端口的宽高轴映射。随后先改善辐射效率，"
        "再依据实际复 S11 的单参数扰动，联合调整印制变换段宽度与开路枝节。"
        "初始传输线估算和局部线性预测只用于提出候选，所有验收均采用实际全波解。",
        "",
        "## 功率与数值复核",
        "",
        "辐射效率 %.4f%%，总效率 %.4f%%。在入射功率 1 W 归一化下，接受 %.6f W、"
        "辐射 %.6f W、总耗散 %.6f W。HFSS 体积分得到馈电层介质损耗 %.6f W、"
        "辐射层介质损耗 %.6f W；其余 %.6f W 为导体损耗与数值功率差额，"
        "未将该差额冒充独立导体积分。" %
        (m["radiation_efficiency_percent"], m["total_efficiency_percent"], power["accepted_w"],
         power["radiated_w"], power["dissipated_w"], feed_loss, radiator_loss,
         power["dissipated_w"] - feed_loss - radiator_loss),
        "",
        "严格复核使用表面网格 %.3f mm、端口网格 %.3f mm、空气域间距 %.2fλ，"
        "自适应门限 %.6f。实际 %d 轮，最终 ΔS=%.7f，连续收敛 %d 次。"
        "参考工程中心 S11=%.6f dB、正前方增益=%.6f dBi。" %
        (sim["surface_mesh_mm"], sim["port_mesh_mm"], sim["air_margin_lambda"],
         sim["max_delta_s"], details["completed_passes"], details["current_delta_s"],
         details["current_consecutive_passes"], reference["s11_at_target_db"],
         reference["broadside_realized_gain_dbi"]),
        "",
        "| 固定几何的比较项 | 实际变化 | 预先确定的门限 |",
        "|---|---:|---:|",
        "| 中心复 S11 绝对差 | %.9f | %.3f |" %
        (difference["complex_s11_absolute"], evidence["limits"]["complex_s11_absolute"]),
        "| 正前方实现增益差 | %+.6f dB | ±%.3f dB |" %
        (difference["broadside_gain_db"], evidence["limits"]["broadside_gain_db"]),
    ])
    lines.extend("| %.4f GHz 离散 S11 差 | %+.6f dB | ±%.3f dB |" %
                 (item["frequency_ghz"], item["difference_db"], evidence["limits"]["band_edge_s11_db"])
                 for item in difference["band_edges"])
    if air_evidence:
        ad = air_evidence["differences"]
        lines.extend([
            "",
            "另以相同网格单独比较空气域扩展：",
            "",
            "| 空气域检查项 | 实际变化 |",
            "|---|---:|",
            "| 中心复 S11 绝对差 | %.9f |" % ad["complex_s11_absolute"],
            "| 正前方实现增益差 | %+.6f dB |" % ad["broadside_gain_db"],
        ])
        lines.extend("| %.4f GHz 离散 S11 差 | %+.6f dB |" %
                     (item["frequency_ghz"], item["difference_db"]) for item in ad["band_edges"])
        lines.extend([
            "",
            "初次同时改变网格和空气域的检查出现约 0.29 dB 增益变化，未通过原先的 0.2 dB 门限。"
            "保留该失败记录后，继续独立检查空气域与网格；本报告引用的两项后续检查均按原门限验收。",
            "",
            "空气域独立证据：" + link("verification_air.json", air_verification) + "。",
        ])
    lines.extend([
        "",
        "两套工程各自满足全部指标。比较门限用于判断数值稳定性，不构成误差上界或制造公差保证。"
        "固定远场为 `3D`：Phi 0–360°/1°、Theta 0–180°/1°；"
        "`EH`：Phi 0–90°/90°、Theta −180–180°/1°。",
        "",
        "结果采用标称、无色散 FR4 与光滑铜。连接器、焊接、粗糙度、外壳、介质离散性和制造公差"
        "尚未建模；本报告交付的是仿真达标工程，实物结果需要制作和测量确认。",
        "",
        "## 原始证据",
        "",
        "- " + link("验收与数值稳定性（含原始文件 SHA-256）", verification),
        "- " + link("规范化设计规格", root / "design_spec.json"),
        "- " + link("实际端口与模型验证", root / "aedt_status.json"),
        "- " + link("精确中心频点复阻抗与复 S11", root / "matching_target.csv"),
        "- " + link("独立离散验证点", root / "matching_discrete.csv"),
        "- " + link("原始扫频 CSV", root / "s11.csv"),
        "- " + link("自适应收敛记录", root / "convergence.txt"),
        "- " + link("只读原生几何、损耗与图像审查", audit),
    ])
    for image in ("geometry.png", "S11.png", "VSWR_dB.png", "RealizedGain_3D.png"):
        path = audit.parent / image
        if path.is_file():
            lines.append("- " + link(image, path))
    figure_names = ("matching_comparison.png", "radiation_cuts.png", "radiation_3d.png")
    for image in figure_names:
        path = root / "figures" / image
        if path.is_file():
            lines.append("- " + link("原始 CSV 绘制：" + image, path))
    if not audit_data.get("images_requested", True):
        lines.extend([
            "",
            "本次原生图片导出未完成，后续只读审查跳过图形渲染并成功导出实际几何与损耗。"
            "上列结果图由原始 HFSS CSV 绘制；可编辑的 HFSS 原生报表保留在工程内部。",
        ])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("verification")
    parser.add_argument("--audit", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--air-verification")
    args = parser.parse_args()
    try:
        print(write_review(args.verification, args.audit, args.output, args.air_verification))
    except (OSError, ValueError, KeyError, StopIteration) as exc:
        parser.exit(2, str(exc) + "\n")


if __name__ == "__main__":
    main()
