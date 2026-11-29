# 匹配、阻抗与方向图诊断

## 先确认报表定义

用户未指定刻度而只说“驻波比必须低于 2”时，一般使用无量纲线性 `VSWR(Port1)`。如果用户明确指向 `dB(VSWR)` 图并要求该图低于 2，则按 **dB(VSWR)<2 dB** 执行；不能以常见定义覆盖明确要求。反射系数、S11 和 VSWR 的关系为：

```text
rho = abs(S11)
S11_dB = 20 log10(rho)
VSWR = (1 + rho) / (1 - rho)
VSWR = 2  <=>  S11_dB = -9.542425 dB
dB(VSWR=2) = 6.0206 dB
dB(VSWR) < 2 dB
  <=> VSWR < 10^(2/20) = 1.2589254117941673
  <=> S11_dB < -18.814544308479654 dB
```

例如 S11 = −16.1038 dB 对应 VSWR ≈ 1.37、dB(VSWR)≈2.74 dB：满足线性 VSWR<2，但不满足用户明确指定的 dB(VSWR)<2 dB。规格用 `targets.vswr_db_max` 保留 dB 指标；`targets.vswr_max` 为线性指标，可同时提供，所有显式指标均需满足。严格 `<` 不允许把等于阈值当作通过。

单端口、实数参考阻抗 Z0=50 Ω 时同时检查：

```text
Gamma_Z = (Zin - Z0) / (Zin + Z0)
Zin = R + jX
```

R≈50 Ω 但 X 很大仍不匹配；X≈0 但 R 远离 50 Ω 也不匹配。贴片与馈电线的参考平面不同，端口看到的阻抗受馈线变换影响。不要把端口处 X=0 的任意交点直接称为目标贴片谐振，更不能通过移动参考平面或改归一化阻抗来“制造”性能达标。

## 有证据地调谐

在保持板材、参考阻抗和约束一致的条件下：

1. 对比指定频率与 S11 最低点。矩形贴片主模频率偏低时，可小幅缩短贴片有效长度；频率与长度的倒数关系只作初始修正，须重新求解。
2. 内嵌深度改变馈点电阻，同时也会改变电抗和谐振，必须与长度联合调节。`Rin ≈ Redge*cos²(pi*y/L)` 仅作方向判断；开槽、电容、有限基板与馈线会使它偏离全波结果。
3. 优先优化中心频率复数反射系数，而非只把 R 调到 50 Ω 或只找到 X=0。按用户实际刻度和门限验收；达到线性 VSWR<2 并不代表更严格的 dB(VSWR)<2 dB 已达标。
4. 每一轮保留规格、参数、收敛记录和实际结果。最终用 LastAdaptive 的精确频点和离散扫频点交叉检查，不能仅凭平滑的插值曲线验收。

对长度、内嵌深度进行局部联合修正时，用同一材料、空气域与网格配置下的有限扰动估计复数 S11 对参数的响应，限制候选步长，并用实际全波解验证。不同模型/网格的历史结果只能作起始参考，不能当作同一响应面直接外推。阈值已满足且余量充分后，转入固定几何的数值复核，不继续无界追求凹点深度。

脚本导出 `matching_target.csv`，包含精确目标频率处的线性 VSWR、Re/Im(Z) 和 Re/Im(S)；另导出 `vswr_db.csv` 和 `vswr_db_target.csv`，直接保存 HFSS 的 dB(VSWR)。`metrics.json` 优先使用该复数 S11，并核对直接导出的 dB(VSWR)，另保留扫频插值结果。`vswr_lt2_intervals_ghz` 为线性 VSWR<2 的频带；`vswr_db_matched_intervals_ghz` 为指定 dB 门限频带；`minus10db_intervals_ghz` 单独记录常见 −10 dB 带宽。用户未指定带宽时按原中心频率验收，并明确报告频带，不能宣称整个扫频区间都匹配。

## 数值可靠性

建议调谐先用 Delta S≈0.008、连续收敛 2 次，最终采用更小 Delta S、细化馈电端口/金属表面，并改变空气域检查敏感性。最终值以实际记录为准；网格细化参数不是数值误差保证。空气域按最低频率设置，至少四分之一自由空间波长。原生 Radiation 边界在斜入射时可能有残余反射，改变空气域有助于判断；必要时再验证 PML。

`simulation` 可设置 `min_converged_passes`、`surface_mesh_mm`、`port_mesh_mm`、`sweep_type`，以及 `verification_band_ghz`。后者产生起点、中点和终点共三个独立离散频点 `DiscreteCheck`。不得将插值扫频“Converged”与自适应网格“Converged”混为一谈。

## 方向图、增益与损耗

固定设置：

| 名称 | Phi | Theta |
|---|---|---|
| 3D | 0–360°，1° | 0–180°，1° |
| EH | 0–90°，90° | −180–180°，1° |

当前贴片位于 XY 平面、长度沿 Y，E 面是 Phi=90° 的 YZ 面，H 面是 Phi=0° 的 XZ 面。其他拓扑或坐标改变后必须重新判定 E/H 面，不应沿用标签。总实现增益两面分别建立具名报表，不把两条不明曲线直接说成主极化与交叉极化。`GainTheta`、`GainPhi` 是球坐标分量；交叉极化判定需约定极化基和观察方向。

截断截图、缺图例、自动径向缩放或归一化曲线不足以判断旁瓣、前后比或交叉极化。检查完整 3D 和 ±180° 切面，并报告峰值方向、正/反向增益。脚本导出中心频率辐射效率、总效率、方向性、增益和实现增益。

```text
Gain = Directivity * RadiationEfficiency
RealizedGain = Gain * (1 - abs(S11)^2)
TotalEfficiency = RadiationEfficiency * (1 - abs(S11)^2)
```

以上为单端口、相同实数参考阻抗下的功率关系。实现增益约 3.5 dBi 不一定是匹配引起：例如 S11=−12 dB 时失配损耗约 0.28 dB，完全匹配最多收回这些失配损失。FR4 介质损耗、有限地板绕射、馈线损耗和方向性应分别核对；不能承诺只调匹配就获得几 dB 增益。

支持 `metal.model=copper`：双面光滑有限电导率薄层，默认 σ=5.8×10⁷ S/m、厚度 0.035 mm。它计入导体表面损耗，但没有实体铜箔侧壁、表面粗糙度、连接器和公差。FR4 参数仍为标称常数，不能替代板厂数据。若增益或带宽另有硬指标，先明确该指标再决定是否换低损耗板、增大地板或改拓扑，保留原设计供比较。
# Aperture-Coupled Single Patch

For `aperture_patch`, tune the patch length primarily for resonance, aperture length/width for coupling strength and bandwidth, and the feed open-stub length for input susceptance. Keep the 50-ohm port reference plane and board envelope fixed during comparisons. Do not tune by changing port renormalization.

The model consists of a bottom microstrip feed substrate, a finite slotted ground, a top radiator substrate, one top patch, one open-ended feed stub, and a single edge lumped port. The two FR4 layers share nominal dielectric properties unless the schema is extended; they have separate thicknesses. The broadside cross-polarization target uses Ludwig-3 Y co-polarization and X cross-polarization at theta=0, phi=0. The theta=1 result is supplementary, not a substitute or a full-sphere polarization mask.

Report center-frequency matching from LastAdaptive complex S11 and Z. Evaluate `match_band_s11_db` separately from the center-frequency target. Broadside gain is the 3D theta=0 sample; front-to-back is the theta=0 versus theta=180 total realized gain. Treat bandwidth crossings as interpolated estimates and verify representative edge frequencies with a discrete sweep.

Before tuning, inspect the evaluated port vertices. In AEDT 2023 R1 a normal-Y rectangle uses Width along Z and Height along X. Swapping these parameters can create a valid HFSS model whose source crosses the ground into the radiation substrate. Model validation and adaptive convergence do not detect this physical modeling error. The runtime records and verifies the actual port bounds before solving.

Select an initial aperture shorter than its loaded half-wave resonance; a free-space 0.30-lambda slot is not a generally valid coupling prescription in a dielectric-loaded stack. Patch length, aperture length, and stub length are separate tuning variables. Once actual converged single-parameter perturbations exist, use `scripts/tune_matching.py` to propose a bounded complex-S11 correction. A linear prediction is only a candidate and must receive a new full-wave solution. The helper rejects runs with different materials, mesh settings, port geometry, or unverified port bounds.

If aperture length has weak measured sensitivity and the coupling junction presents a low resistance, use a physical printed matching section rather than extrapolating the aperture length beyond its useful range. Estimate the junction load with a transmission-line model, synthesize an initial quarter-wave impedance transformer with `Zt=sqrt(Z0*Rload)`, then include its copper, dielectric, steps and full geometry in HFSS. This analytical load estimate is diagnostic only; final acceptance always uses the original physical edge port and its unchanged reference impedance. `transformer_width` and `transformer_length` implement a wider section ending just before the aperture.
