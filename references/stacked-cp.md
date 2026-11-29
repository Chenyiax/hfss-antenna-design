# 单端口孔径耦合叠层圆极化单元

`topology="stacked_cp"` 使用一个外部 Port1、连通的印制馈电网络、正交耦合槽、上下两张贴片、独立薄介质板、空气间隔、四个介质支撑及有限背反射板。`feed_network` 支持 `t_split` 和实体 `branchline` 混合耦合器；后者有实际终端电阻、焊盘和接地过孔，其耗散必须计入效率。上下叠层贴片组成一个单元。馈电振幅和相位由真实铜结构及其负载决定，不能用两个理想端口代替单端口要求。

实现文件为 `stacked_cp.py`、`stacked_cp_runtime.py`、`cp_results.py`。与普通线极化孔径耦合模板分别维护，避免改变已验证旧例的定义。

## 从要求到结构

1. 固定外形上限、材料和物理输入参考面，记录每条阈值的频带、角度、分量及严格/非严格不等号。
2. 先检查驱动谐振与叠层谐振，再调槽耦合、枝节和输入匹配；相位长度与两路耦合强度决定轴比。匹配、极化、方向图会互相影响，每次重新求解。
3. 两路从T节点到正交槽的中心线长度差初值为 `2*feed_offset`。这个几何量不是已验证的90°相位差，必须用实际远场检查。`mirror_x` 镜像整个实体馈电布局，反转结构手性；是否获得RHCP/LHCP取决于求解结果。
4. 开路枝节必须在另一条馈线之前终止，至少保留0.3mm几何间隙。交叉形成的第二连接会使预期的相位网络失效，HFSS内建验证仍可能通过。
5. `phase_extra` 保留为0；非零值在规格入口拒绝，避免宣称未实现的相位弯折功能可用。

## 输入规格

参考 `examples/stacked_cp_2450.json`。该文件是筛选起点，不是达标设计。

`examples/stacked_cp_2450_optimized.json` 保存经过实际全波优化的单端口分离槽、实体branchline和叠层尺寸，适合同一2.45GHz要求的复现起点。它包含全部中心/全带目标及最终数值设置；更改频段、材料或外形后须重新设计和求解，不能继承旧例的验收结论。

- `layers.feed/lower/upper` 各自接受 `epsilon_r`、`loss_tangent`、`thickness_mm`，以及可选 `name/source`。
- `layers.support` 使用独立介质常数和损耗；高度由实际间隔决定，支撑与介质板不重叠。
- `limits.width_mm/length_mm/height_mm` 约束含反射板、支撑和铜层余量的外形。
- `dimensions_mm` 包含上下贴片边长、可选对角方形切口、上下空气间隔、反射板间隔、槽尺寸、输入线宽、分支线宽、分支偏移、枝节和变换段尺寸。它们是设计变量，不是性能预测。
- `simulation.verification_points` 为5至101的奇数，定义独立离散验证频点。最终 `far_field_step_ghz` 默认0.005，增加保存场的离散频带扫频。
- `simulation.screening_only=true` 只用于淘汰候选；最终设为false，收敛门限恢复到用户要求。
- `simulation.screening_center_only=true` 仅计算中心自适应解，必须显式同时启用筛选标记。输出明确保留全带未验证状态，适用于先解决主要物理失配的阶段。
- `stub_bend>0` 时，开路枝节先直行到该长度，再向远离另一馈线的方向折弯；`stub_length` 是总中心线长度。折弯必须在槽外并保持对输入分支的间隙。
- 分离槽与branchline组合时，核验每个槽范围内实际馈线边界的交区恰好等于本设计馈线宽度，且只能有一次。branchline跨过另一槽形成第二个耦合点会明显恶化轴比，即使HFSS内建几何验证和自适应收敛通过也必须拒绝。`output_b_outer_x` 与 `output_b_underpass` 可定义从另一槽外侧绕行的实体输出B回线。
- branchline 允许用 `hybrid_horizontal_width`、`hybrid_vertical_width`、`hybrid_width`、`hybrid_height` 调整耦合和带宽；`hybrid_input_width` 与 `hybrid_input_length` 定义到混合器输入端的实体单节微带匹配段。传输线综合公式只用作全波前的受约束初值。

## 圆极化验收

中心指标：`rhcp_gain_dbi`、`axial_ratio_db_max`、`radiation_efficiency_min`、`front_to_back_db`、`vswr_db_max`。

全带指标：`band_rhcp_gain_dbi`、`band_axial_ratio_db_max`、`band_radiation_efficiency_min`、`band_front_to_back_db`、`band_vswr_db_max`；频带使用 `match_band_ghz`。只约束全带圆极化而未给匹配频带时，圆极化全带指标使用 `simulation.verification_band_ghz`，不能因此跳过检查。分数效率0.85代表85%。RHCP数值是相对于各向同性源的该圆极化分量实现增益，报告可标注dBic。

`band_vswr_db_max` 自动转换为全带S11约束，但保留原生dB(VSWR)表达式独立检查。中心与全带门限独立，不能因更严格中心要求把全带要求也改变。

HFSS 2023 R1使用 `dB(AxialRatioValue)`，原生脚本手册含此表达式。导出 `rETheta/rEPhi` 的实部与虚部，独立按椭圆长短轴复核；同时核对RHCP与LHCP功率和是否等于总实现增益。轴比好但旋向错误仍然失败。

所有圆极化指标在全局Theta=0°、Phi=0°检查。轴向前后比使用总实现增益在Theta=0°与180°之差。另从完整3D数据报告后半球最强辐射，不把轴向指标泛化为后半球抑制。

`cp_target.csv` 使用中心LastAdaptive；`cp_band.csv` 使用独立离散频点；`cp_dense.csv` 使用最终密集频带场数据。对应 `cp_back_*` 和 `cp_efficiency_*` 必须具有相同频点。丢失、重复或非有限值使证据无效。中心要求按实际频率判断：三个数据集各自的中心样本都必须满足中心要求，以及该频率适用的全带要求；不能因为数据来自band/dense就只检查较宽松的全带门限。

有限采样只能支持指定采样分辨率下的结论。对最差点及快速变化区增加实际求解频点，并在报告说明分辨率。网格加密和空气域扩大时，匹配、RHCP增益和轴比均需复核；旧线极化专用报告或只比较总增益的检查不能单独完成圆极化验收。

`tune_cp.py <base> <single-parameter-probes...> --output <new-proposal.json>` 从真实收敛解建立有界局部敏感性，联合复S11、指定旋向Stokes残差、增益和效率提出新参数。提案不是求解结果；每个扰动必须只改变一个尺寸，材料、数值设置与目标保持一致。默认步长不超过实际扰动量，物理约束失败时缩小步长。缺少独立证据、频率不一致或未收敛时拒绝提出候选。

馈电问题可先使用 `diagnostic_two_port=true` 建立单独天线负载模型。原生脚本分别以1W激励两个端口，导出 `diagnostic_port1_fields.csv` / `diagnostic_port2_fields.csv` 并在状态中保存源设置，最后恢复单源设置。`diagnose_cp_feed.py <diagnostic-run> --system <single-port-run> --output <new-json>` 用复电场基底诊断幅相，仅为近似分解；实体馈线额外辐射与非预期耦合会破坏此近似，不能把分解结果当作最终解。

拓扑正确且已有可信复阻抗时，`match_branchline_input.py <run> --output <new-proposal.json>` 反算入口传输线负载，提出实体单节匹配段的有界尺寸修改。保留原端口位置及50Ω参考阻抗。它采用准静态、无损传输线近似，不包括弯折和阶跃寄生；下一轮必须真实全波求解，必要时改用真实扰动敏感性进一步修正。给定负载无法用一节线匹配时脚本明确拒绝。

最终运行可加 `--require-targets`，只有全部采样目标与收敛通过才返回0；未通过返回3。它不能替代网格和空气域复核。圆极化数值复核预先使用轴比差≤.2dB、RHCP增益差≤.2dB，以及通用Γ/边缘S11稳定门限；每套解仍须分别满足原要求。

用 `verify_numerics.py` 分别生成固定空气域的细网格比较、固定网格约束的扩大空气域比较。若采用参考R→细网格M、参考R→大空气域A的两条比较，交付共同受两项比较支持的R；若要交付M，空气域比较也必须包含M。`report_cp.py` 在生成报告时重新读取所有参与工程、重新计算比较，不能只信任先前的通过标志或已写入的指标摘要。

实际槽检查须覆盖有限槽宽的整个矩形区域。保存的原生 `feed_edges_mm` 可离线重验完整交区，要求只有预期馈线穿过，不能仅检查槽中心线。branchline输入匹配段和输出A绕行线之间须保持至少0.3mm净距，并用实际铜片边界检查间隔内没有额外连通铜片。旧工程的中心线检查通过标志不能替代这项复核。

材料起点采用Rogers RT/duroid 5880名义εr=2.2、tanδ=0.0009及标准板厚；数据表的损耗测试频率与本设计不同，当前是固定参数名义模型。PTFE支撑使用明确的名义假设。制造前应确认实际板材、支撑批次和工艺，不把名义仿真宣称为实测保证。

## 诊断数据与功率审查

`diagnostic_two_port=true` 仅允许中心筛选，强制保留 `diagnostic_only` 状态。它用于分析天线负载的反射、互耦和匹配变换段，不能代表实际单端口馈电网络的圆极化、效率或增益。诊断规格的单源功率还包含另一个匹配端口流出的功率；不要用单端口 `1-|S11|²` 代替双端口接受功率。

`efficiency.csv` 中未包裹 `dB(...)` 的 `PeakDirectivity/PeakGain/PeakRealizedGain` 是线性功率比，换算 dBi 使用 `10 log10`。不要把原始线性值直接标成 dBi。

效率异常时先核验原始功率和结果归属，再用 `inspect_quantities.py --loss` 对关闭的工程只读导出表面/体损耗。集成后的量可能在每个网格位置重复返回同一个值，必须确认全部有限且相同，保存重复次数与原生寄存器文件，只取一个积分值，不能对重复列表求和。各分项之和需与 `AcceptedPower-RadiatedPower` 交叉核对；仅导出成功不代表功率闭合已通过。
