# 本地运行、调试与扩展

## 工具链

CPython 3.7+ 标准库负责规格检查、脚本生成、进程启动和结果读取。AEDT 原生 IronPython 执行建模，因此无需安装 PyAEDT，也无需设置云端 API Key。Python 解释器不携带 HFSS 求解器或许可证。

项目根目录的 `antenna.ps1` 查找 `ANTENNA_PYTHON`、Codex 附带 CPython、PATH 中真实的 Python、AEDT 附带 CPython。可以显式传 `-PythonExe`。`-AedtExe` / `AEDT_EXE` 优先于 `ANSYSEM_ROOT*` / `ANSYSEDT_ROOT*`。

Skill 默认按 [一次输入工作流](single-input-delivery.md) 连续执行到结果交付，由 AI 自动准备规格并显式传 `--solve` / `-Solve`、超时和输出目录。下述不带求解开关的命令仍是仅建模的底层工具用法，不代表默认用户流程应停在初版工程；`--prompt` 的有限解析器也不承担任意自然语言设计。调谐时优先使用已支持拓扑的预算控制器，其他拓扑由 AI 记录累计预算后逐次调用。只读检查和求解继续遵守串行规则。

从根目录运行：

```powershell
.\antenna.ps1 -Doctor
.\antenna.ps1 -Prompt "生成一个 2.45 GHz FR4 贴片天线"
.\antenna.ps1 -Spec ".\examples\patch_2450.json"
.\antenna.ps1 -Spec ".\examples\dipole_915.json" -Solve -TimeoutSeconds 3600
.\antenna.ps1 -Spec ".\examples\patch_2450.json" -DryRun
```

非 PowerShell 或需要更多选项时，以实际 Python 路径替换 `python`：

```text
python hfss-antenna-design/scripts/antenna.py doctor
python hfss-antenna-design/scripts/antenna.py build --spec examples/patch_2450.json --solve --timeout 3600
python hfss-antenna-design/scripts/antenna.py build --prompt "2.45 GHz dipole" --dry-run
python hfss-antenna-design/scripts/antenna.py inspect outputs/<run-directory>
```

实际启动命令使用参数列表，不经 shell 拼接：

```text
ansysedt.exe -ng -RunScriptAndExit <absolute-build_in_aedt.py>
```

所有实际运行都新建工程、使用唯一输出目录；显式指定的输出目录必须为空。进程隐藏运行。不会主动连接或关闭用户已打开的 HFSS 会话。超时仅终止本次创建的进程；若 AEDT 遗留子进程，按本次运行日志核对 PID 后再处理，不能批量杀掉同名进程。脚本不会自动重试或反复消耗许可证。

端口积分线和求解/扫频频率在 AEDT 2023 R1 中使用已求值的数值，避免变量表达式被解析为零。几何仍为参数化。改变馈电间隙、基板厚度、馈电边缘位置或设计频率后，应重新运行生成器更新端口线与求解设置。`f0`、`f_start`、`f_stop` 设计变量作为规格记录，不驱动求解器频率。

Y 法向端口矩形的原生 Width 沿 Z、Height 沿 X，建模助手已作轴映射。`aedt_status.json` 保存实际顶点、端口边界和 `port_geometry_verified`；尺寸不符合馈线宽度/馈电层厚度时终止求解。早期未包含此坐标检查的工程需重建，不能直接沿用其匹配结论。

有相同网格/材料的基准及两次单参数扰动解时，可以运行：

```text
python hfss-antenna-design/scripts/tune_matching.py <base-run> <perturbation-1> <perturbation-2> --max-step-mm 1 --output outputs/<campaign>/proposal.json
```

只产生下一轮规格与敏感性证据，不会把预测值写成求解结果。用 `antenna.py build --spec ... --solve` 验证新候选，并重新检查带宽、增益和方向图。

对已完成并关闭的孔径耦合工程，可以只读导出实际几何、模型图片及两块 FR4 的体损耗积分：

```text
python hfss-antenna-design/scripts/audit_project.py <solved-run> --output outputs/<new-audit-directory>
```

该脚本不重新求解、不保存源工程修改。核心生成器也尝试输出 `dielectric_loss.json`；积分失败时保存明确警告，不能虚构损耗分项。

如果原生图片导出阶段使 Desktop 异常退出，先确认日志对应的本次进程已退出，再保留失败目录；只在确认所属进程结束后归档其遗留锁文件。用新目录加 `--skip-images` 只读导出几何与损耗，结果图可用原始 CSV 绘制。物理证据会在调用渲染器前写盘，图片导出失败不应丢失已读取的几何证据。

最终固定几何后，复制规格并使用更细网格、更大空气域和不放宽的收敛设置，在新目录完整求解。两次解均须完成密集扫频与独立三频点检查，然后运行：

```text
python hfss-antenna-design/scripts/verify_numerics.py <reference-run> <refined-run> --output outputs/<campaign>/verification.json
```

脚本重新读取原始 CSV，核对材料、尺寸、目标、实际端口和远场采样一致，并保留证据 SHA-256。每套解的扫频与独立离散点反射系数幅度差不得超过 0.01。默认稳定性门限为中心复反射系数变化不超过 0.02、正前方实现增益变化不超过 0.2 dB、两个离散频带端点 S11 变化不超过 0.5 dB；这些是数值比较约定，不是误差上界或制造公差保证。若需要改变比较门限，应在运行复核前依据设计精度确定并记录理由。两套解的性能指标必须各自通过，不能用稳定性门限放宽用户要求。代码 0 代表复核通过，1 代表比较不通过，2 代表证据不足或输入不合法。

同时改变网格与空气域后若结果变化偏大，保留失败记录，继续在同网格下改变空气域、同空气域下细化网格。比较形成连续解链；不要在看到结果后放宽预先记录的门限。

当前 2.45 GHz FR4 孔径耦合算例还提供专用报告生成器，要求已通过的数值检查与无警告的原生审查。它先验证原始文件哈希，再读取实际数据写中文报告：

```text
python hfss-antenna-design/scripts/report_design.py <mesh-verification.json> --air-verification <air-verification.json> --audit <final-run>/audit/field_audit.json --output <final-run>/design_review.md
```

这个报告模板仅支持当前算例的频率、材料和验收条件，其他设计使用 `antenna.py` 的通用摘要，或按实际要求扩展报告格式。

圆极化算例可以用 `scripts/plot_cp.py <solved-run> --output <new-figure-directory>` 从封存的真实CSV绘制带内性能及已求值的馈线边界/层叠图。图表脚本需要可选的 `matplotlib`，不参与建模和数值验收；层叠截面标注为名义尺寸，馈线视图使用原生顶点。

## 文件证据与失败处理

每次运行输出：

| 文件 | 用途 |
|---|---|
| `<name>.aedt` | 原生 HFSS 工程；实际 AEDT 运行后才存在，失败工程需看状态 |
| `design_spec.json` | 规范化参数、原提示词及设计假设 |
| `build_in_aedt.py` | 含完整参数和建模器的独立原生脚本，可在 AEDT 中重新运行 |
| `manifest.json` | 使用的程序、命令参数、PID、退出码和工作流状态 |
| `aedt_status.json` | AEDT 内部执行阶段、验证结果和异常栈 |
| `aedt_process.log` / `build_in_aedt.log` | 进程输出及 AEDT 原生日志 |
| `summary.md` / `metrics.json` | 交付摘要及证据状态 |
| `s11.csv` | `--solve` 后的 S 参数 |
| `vswr.csv` / `impedance.csv` | 线性 VSWR 与复阻抗扫频 |
| `vswr_db.csv` / `vswr_db_target.csv` | HFSS 原生 dB(VSWR) 扫频及精确自适应目标频点 |
| `matching_target.csv` | 目标频率精确自适应复数 S11、Z 和线性 VSWR |
| `matching_discrete.csv` | 设置验证频带时的三个独立离散频点 |
| `realized_gain.csv` | 中心频率 `3D` 远场 1° 网格实现增益 |
| `E_Plane_Phi90.csv` / `H_Plane_Phi0.csv` | 贴片主切面总实现增益 |
| `efficiency.csv` | 辐射效率、总效率、峰值方向性/增益/实现增益；均为线性量 |
| `convergence.txt` | 可成功导出时的自适应收敛记录 |

`--dry-run` 仅生成脚本，不能交付为最终工程。命令退出码 0 代表请求的生成流程完成；并不代表性能指标或收敛通过。退出码 1 为 AEDT 执行/导出失败；2 为规格、环境或输入错误。

检查失败先读 `aedt_status.json` 的 `stage` 和 `error`，再看进程日志及 AEDT 自身生成的日志。`stage=not_started` 通常是启动、许可证或 Python 初始化问题。异常时尽量保存部分工程供诊断；不能只看文件存在就宣称成功。保留已生成的规格、脚本与日志。

长时间求解可只读查看原生进度，无需连接Desktop：

```text
python hfss-antenna-design/scripts/progress.py outputs/<run>
python hfss-antenna-design/scripts/progress.py outputs/<run> --watch --interval 20
```

`AnalyzeAll()` 内部运行时，`aedt_status.json` 可能长时间保持 `solving/solved=false`，只有全部扫频结束才更新。进度脚本同时读取原生收敛记录、profile频点和最近结果文件时间；这些是进度线索，不能单独证明停止、收敛或达标。profile中的最后频点不一定等于当前正在求解的频点。不要仅因状态文件未更新就重启求解。

## 拓扑扩展

`patch_array` 的首版实现是单端口 1×4 等幅同相企业馈电贴片阵列。规格、几何门槛及当前明确不支持的阵列能力见 [1×4 阵列](patch-array.md)。它使用通用 AEDT 运行和结果读取链路；实际求解前必须核对 `array_geometry_verified`，不能把等长路径或阵因子当成幅相和辐射性能证据。闭环调谐可以在规格约束内覆盖嵌入深度、槽隙、变换段长度、根馈线宽度和两种支路线宽；每个候选写入新的输出目录并保留原始复阻抗、离散频点、效率和方向图证据。

已增加 `stacked_cp`，独立层材料、实体双分支单端口馈电、叠层贴片、背反射板和支撑通过专用模块创建。其指标、原始导出和筛选/最终求解区别见 [叠层圆极化](stacked-cp.md)。参考示例并非达标凭证，仍需真实求解和优化。

`cpw_slot` 使用独立规格分支构造有限地板、矩形槽、延伸至槽内的中心馈线及 CPW 板边馈电截面。按 `cpw_feed_extension` 将均匀 CPW、地和介质延伸至紧凑端口面；默认长度为12mm且至少5倍介质厚度。所有 S/VSWR/阻抗报告参考该物理端口面，AEDT 隐式去嵌关闭。使用 `DrivenTerminal` 和 Terminal Wave Port；信号、左共面地、右共面地为三个独立连续端子，左右地端子各自低阻参考；单端反射按实际信号激励 `St(Port1_T1,Port1_T1)` 导出，不以左右地混合模共模代替。紧凑端口导管与辐射空气域相接，波端口面之外的外表面设置 Radiation。Y 向馈线侧空气边界位于波端口面，辐射侧边界距板边为一个 `air_margin`；X/Z 方向各侧按一个 `air_margin` 设置。AEDT 合并端口导管后须检查 `cpw_air_region_bounds_mm` 与 `cpw_air_region_expected_bounds_mm` 一致且 `cpw_air_region_verified=true`。使用本机 AEDT 2023 R1 的 `AssignWavePort` 接口，端口终端数按截面导体定义，不把 Lumped Port 的模式数概念移植过来。检查 `port_geometry_verified`、`cpw_wave_port_face_verified`、`cpw_port_contacts_verified`、`cpw_terminals_verified`、实际终端列表、端口模式信息和 HFSS 警告；同时确认复 S 与线性 VSWR一致。输入阻抗由复S和50 Ω参考推导，原生`Zt`另列并比较；若二者不一致，保留差异并注明尚未通过独立阻抗核验。端口、空气域或结果表达式任一项未通过时，该轮数据不得用于优化。初始规格见 `examples/cpw_slot_2400.json`。模型未包含同轴连接器过渡；馈线本征阻抗仍须通过端口场/阻抗结果判断。

内置拓扑是可靠的起点，并非通用电磁结构生成器。遇到阵列、开槽、PIFA、喇叭或圆极化：

1. 在规格中明确坐标、材料、馈电和边界，保留用户原需求。
2. 扩展 `specification.py` 的拓扑、尺寸验证和初始综合方法，给 `aedt_runtime.py` 增加对应建模分支；更新 `design-contract.md`。
3. 使用用户指定 AEDT 版本的官方手册核对新增 API。运行独立示例并验证端口、相交、材料和自适应设置，不能只检查脚本语法。
4. 若用户要求“达标”，求解后根据证据迭代。每轮保留独立目录，控制单次求解超时和迭代次数。不要把样本指标、经验尺寸或未收敛结果描述为优化完成。

## 结果归属与串行运行

`antenna.py` 与 `inspect_quantities.py` 在执行 AEDT 时持有工作区的操作系统互斥文件锁，启动前还检查命令行中指向本工作区的 `-RunScriptAndExit` 进程。锁不会关闭或接管用户的交互会话；发现遗留脚本进程时拒绝新启动，先核实归属。

新 manifest 保存独立 `run_id`、启动/结束 UTC 时间、launcher/native PID、规格和脚本哈希。原生状态保存相同运行标识、实际项目名/设计名和阶段时间。进程正常退出后，`evidence_manifest.json` 封存原始工程、规格、状态、CSV 和收敛记录的 SHA-256。读取和优化检查这些封存文件，哈希不符或有 `result_quarantine.json` 的候选会被拒绝。旧工程没有这些记录，只能报告为未封存的历史证据；圆极化最终验收须重新建立身份明确的解。

可使用以下命令建立只读历史清单，并显式标记需要隔离的目录。隔离只新增标记文件，不移动、删除或改写原始结果：

```text
python hfss-antenna-design/scripts/audit_provenance.py --output outputs/<audit>/inventory.json --quarantine <candidate-directory-name>
```

清单记录原始哈希、文件时间戳、进程 ID、项目/设计路径、验证状态和原生日志事件。若怀疑重叠求解，比较日志启动/停止时间以及当前进程父子关系；只终止有 manifest、命令行和创建时间共同证明属于本轮的进程。不能批量终止所有同名 AEDT/HFSS 进程。无法恢复可信归属时，保留原文件，在新目录串行重建复算。

圆极化数值稳定性对比允许独立检查使用另一密集场频率步长，但两套数据必须各自覆盖目标全带、各自通过全部指标，并在两个带边和中心具有共同实际解点；共同密集频点逐个比较RHCP增益与轴比。输出保存全部共同频率与差值，不将不同频率的数据作一一对应或跨频插值。若为了资源控制选用10MHz检查网格，应在检查规格中事先记录；最终参考解可保留5MHz场数据与401点匹配扫频。

叠层圆极化验收报告：

```text
python hfss-antenna-design/scripts/report_cp.py <mesh-verification.json> --air-verification <air-verification.json> --output outputs/<delivery>/design_review.md
```

报告生成时重新计算两项比较并重新检查全部原始证据、运行身份和完整槽交区，隔离或修改过的数据不能继续沿用旧通过状态。各目录必须来自不同的非空运行标识；复制一个已求解目录不算独立复算。网格与空气域比较的共同工程是交付节点；两条比较没有共同节点时拒绝生成报告。

## API 来源

本实现核对过随 AEDT 2023 R1 安装的官方 `HFSSScriptingGuide.pdf`。本机位置：

```text
D:\Program Files\AnsysEM\v231\Win64\Help\HFSS\HFSSScriptingGuide.pdf
```

关键章节：`ValidateDesign`（9-152，返回 1 为通过，0 为失败）；`AssignLumpedPort`（14-92 起）；`AssignRadiation`（14-119）；`InsertFrequencySweep`（16-40）；`InsertSetup`（16-47 起）；`InsertInfiniteSphereSetup`（20-41 起）。不同版本须以实际模型验证和示例结果为准。

AEDT 2023 R1 的报表类型使用 `Antenna Parameters`，其中分类名才是 `Antenna Params`；把分类名当报表类型会生成没有数据的报表。脚本使用 `GetAvailableReportTypes()` / `GetAllQuantities()` 核对过该版本。部分导出接口在没有数据时只记警告而不抛异常，必须检查导出的文件实际存在且非空。

可选的静态比较图脚本需要 `matplotlib`，核心生成/分析脚本仍只使用标准库：

```text
python hfss-antenna-design/scripts/plot_comparison.py <baseline-output> <final-output> <figure-output>
```
