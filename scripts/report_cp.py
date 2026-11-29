#!/usr/bin/env python
"""Write a CP engineering report only from passing, hash-verified numerical checks."""
import argparse
import json
from pathlib import Path
from verify_numerics import compare, load_evidence
from specification import SpecError


def verification(path):
    v = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if (v.get("status") != "passed" or v.get("both_target_sets_pass") is not True
            or v.get("numerical_stability_pass") is not True):
        raise SpecError("Passing target and numerical evidence required: "+str(path))
    limits = v.get("limits")
    if not isinstance(limits, dict) or any(key not in limits for key in (
            "complex_s11_absolute", "broadside_gain_db", "band_edge_s11_db", "axial_ratio_db")):
        raise SpecError("Recorded comparison limits required: "+str(path))
    current = compare(v["reference"], v["check"],
                      gamma_limit=limits["complex_s11_absolute"],
                      gain_limit_db=limits["broadside_gain_db"],
                      edge_limit_db=limits["band_edge_s11_db"],
                      ar_limit_db=limits["axial_ratio_db"])
    if (current["status"] != "passed" or current["both_target_sets_pass"] is not True
            or current["numerical_stability_pass"] is not True):
        raise SpecError("Numerical verification no longer passes: "+str(path))
    for label in ("reference", "check"):
        root = Path(current[label])
        expected_hashes = v["evidence_sha256"][label]
        if not isinstance(expected_hashes, dict) or not expected_hashes:
            raise SpecError("Recorded evidence hashes required: "+str(path))
        for name, expected in expected_hashes.items():
            if current["evidence_sha256"][label].get(name) != expected:
                raise SpecError("Evidence changed after numerical verification: "+str(root/name))
    return current


def render(mesh_path, air_path):
    mesh, air = verification(mesh_path), verification(air_path)
    if (not mesh.get("refined_mesh_constraints") or mesh.get("air_domain_enlarged")
            or not air.get("air_domain_enlarged") or air.get("refined_mesh_constraints")):
        raise SpecError("Separate mesh and enlarged-air-domain checks required")
    mesh_roots = {Path(mesh[label]).resolve() for label in ("reference", "check")}
    air_roots = {Path(air[label]).resolve() for label in ("reference", "check")}
    shared_roots = mesh_roots & air_roots
    if len(shared_roots) != 1:
        raise SpecError("Numerical checks must share one unambiguous delivery project")
    root, s, state, m, hashes = load_evidence(shared_roots.pop())
    if s["topology"] != "stacked_cp" or m["acceptance"] != "passed_sampled_model":
        raise SpecError("Report requires a passed stacked_cp project")
    if not state.get("physical_geometry_verified") or not state.get("aperture_crossings_verified"):
        raise SpecError("Actual evaluated stack and feed connectivity evidence required")
    center = m["circular_polarization"]["target"][0]
    dense = m["circular_polarization"]["dense"]
    t = s["targets"]
    cp_band = t.get("match_band_ghz", s["simulation"]["verification_band_ghz"])
    band = [sample for samples in m["circular_polarization"].values() for sample in samples
            if cp_band[0]-1e-9 <= sample["frequency_ghz"] <= cp_band[1]+1e-9]
    lines = ["# 单端口叠层圆极化天线工程验收", "",
             "结论：名义材料与所列模型范围内，全部指定采样指标、自适应收敛及两项独立数值稳定性检查通过。",
             "有限频率与角度采样不构成连续域的数学保证；本报告不是实物测试报告。", "",
             "## 性能", "", "| 指标 | 中心频率实际值 | 中心要求 | 全带采样最差值 | 全带要求 |",
             "|---|---:|---:|---:|---:|",
             "| 原生dB(VSWR) / dB | %.6f | <%.6g | %.6f | <%.6g |" % (
                 m["native_vswr_db_at_target"], t["vswr_db_max"],
                 m["band_vswr_db_sampled_max"], t["band_vswr_db_max"]),
             "| 正前方RHCP实现增益 / dBic | %.6f | ≥%.6g | %.6f | ≥%.6g |" % (
                 center["rhcp"], t["rhcp_gain_dbi"], min(x["rhcp"] for x in band), t["band_rhcp_gain_dbi"]),
             "| 正前方轴比 / dB | %.6f | ≤%.6g | %.6f | ≤%.6g |" % (
                 center["axial_db"], t["axial_ratio_db_max"], max(x["axial_db"] for x in band),
                 t["band_axial_ratio_db_max"]),
             "| 辐射效率 / %% | %.4f | ≥%.6g | %.4f | ≥%.6g |" % (
                 100*center["rad_eff"], 100*t["radiation_efficiency_min"],
                 100*min(x["rad_eff"] for x in band), 100*t["band_radiation_efficiency_min"]),
             "| 轴向前后比 / dB | %.6f | ≥%.6g | %.6f | ≥%.6g |" % (
                 center["front_to_back_db"], t["front_to_back_db"],
                 min(x["front_to_back_db"] for x in band), t["band_front_to_back_db"]), "",
             "正前方：全局Theta=0°、Phi=0°。轴向后方：Theta=180°；前后比采用总实现增益。",
             "RHCP、LHCP功率分解及轴比已用复电场交叉检查。", "",
             "输入阻抗：%.6f %+.6fj Ω；复S11：%.9f %+.9fj。" % (
                 m["matching_at_target"]["resistance_ohm"], m["matching_at_target"]["reactance_ohm"],
                 m["matching_at_target"]["s_real"], m["matching_at_target"]["s_imag"]),
             "S11扫频%d点；独立验证%d点；全带保存场%d点，间隔%.6gGHz。" % (
                 m["sample_count"], s["simulation"]["verification_points"], len(dense),
                 s["simulation"]["far_field_step_ghz"]), ""]
    if "broadside_to_peak_rear_db" in m:
        lines += ["中心正前方相对整个后半球最大辐射：%.6fdB，单独报告，不替代轴向指标。" %
                  m["broadside_to_peak_rear_db"], ""]
    lines += ["全带场数据最差频点：RHCP增益 %.6gGHz，轴比 %.6gGHz，辐射效率 %.6gGHz，轴向前后比 %.6gGHz。" % (
        min(band, key=lambda x: x["rhcp"])["frequency_ghz"],
        max(band, key=lambda x: x["axial_db"])["frequency_ghz"],
        min(band, key=lambda x: x["rad_eff"])["frequency_ghz"],
        min(band, key=lambda x: x["front_to_back_db"])["frequency_ghz"]), ""]
    lines += ["## 几何、材料与收敛", "", "HFSS模型验证、真实端口坐标、各层实际高度与单面连通馈线检查均通过。",
              "输入端口50Ω、无去嵌；一个外部激励，正交耦合和相位差由实体馈线实现。", "",
              "```json", json.dumps(dict(dimensions_mm=s["dimensions_mm"], layers=s["layers"],
                                        limits=s["limits"], metal=s["metal"],
                                        convergence=m["convergence_details"]),
                                   ensure_ascii=False, indent=2), "```", "",
              "3D：Phi 0–360°/1°，Theta 0–180°/1°；EH：Phi 0–90°/90°，Theta −180–180°/1°。", "",
              "## 数值复核", "",
              "网格复核："+str(Path(mesh_path).resolve()), "空气域复核："+str(Path(air_path).resolve()),
              "两套检查均保持几何、材料、输入参考面和性能要求固定，原始证据SHA-256已经重新核验。",
              "交付工程同时参与两项独立比较；完整槽交区与输入馈线净距已经按原生铜片边界离线复核。",
              "网格稳定性门限："+json.dumps(mesh["limits"], ensure_ascii=False),
              "空气域稳定性门限："+json.dumps(air["limits"], ensure_ascii=False), ""]
    if all("differences" in result for result in (mesh, air)):
        lines += ["| 独立检查 | 中心复S11差的模 | 中心总增益差 / dB | 最大带边S11差 / dB | 最大RHCP差 / dB | 最大轴比差 / dB |",
                  "|---|---:|---:|---:|---:|---:|"]
        for label, result in (("细网格", mesh), ("扩大空气域", air)):
            delta = result["differences"]
            cp = delta["circular_polarization"]
            lines.append("| %s | %.6f | %.6f | %.6f | %.6f | %.6f |" % (
                label, delta["complex_s11_absolute"], delta["broadside_gain_db"],
                max(abs(x["difference_db"]) for x in delta["band_edges"]),
                max(abs(x["rhcp_gain_db"]) for x in cp),
                max(abs(x["axial_ratio_db"]) for x in cp)))
        lines += [""]
    lines += [
              "## 模型适用范围", "",
              "光滑有限电导率铜、固定名义介质参数、实际支撑和有限反射板。尚未验证连接器、焊接、铜粗糙度、"
              "材料色散、批次变化和制造公差。制造与实测性能需另行验证。", "",
              "原生工程："+str(root/(s["name"]+".aedt")),
              "保留同目录.aedtresults求解数据；工程包含可编辑参数和原生报表。", ""]
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mesh_verification")
    p.add_argument("--air-verification", required=True)
    p.add_argument("--output", required=True)
    args = p.parse_args()
    try:
        target = Path(args.output)
        if target.exists():
            raise SpecError("Report already exists")
        text = render(args.mesh_verification, args.air_verification)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(str(target.resolve()))
    except (OSError, ValueError, KeyError) as exc:
        p.exit(2, str(exc)+"\n")


if __name__ == "__main__":
    main()
