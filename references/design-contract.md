# 设计规格与物理边界

单端口叠层圆极化结构使用 `stacked_cp` 专用契约，见 [叠层圆极化](stacked-cp.md)。下述 `substrate` 与四种基本拓扑保持原有格式，不能把它们的线极化验收直接套用到圆极化模型。

脚本输入为 UTF-8 JSON，不接受 Python 表达式、可执行代码或任意脚本路径。未知键会报错，避免拼写错误被忽略。规格规范化后保存在输出目录的 `design_spec.json`。

一次输入模式中，JSON 由 AI 根据用户指令自动准备，不要求用户填写。保留完整 `source_prompt`，将补全的频率、材料、尺寸、损耗模型和默认目标的理由写入 `assumptions`；显式要求优先于默认值。预算不是天线规格字段，放在独立运行配置或台账中。需求补全、自动求解与交付规则见 [一次输入工作流](single-input-delivery.md)。

```json
{
  "schema_version": 1,
  "name": "Patch2450",
  "topology": "patch",
  "frequency_ghz": 2.45,
  "band_ghz": [2.0, 3.0],
  "impedance_ohm": 50,
  "metal": {
    "model": "copper",
    "conductivity_s_per_m": 58000000,
    "thickness_mm": 0.035
  },
  "substrate": {
    "epsilon_r": 4.4,
    "loss_tangent": 0.02,
    "thickness_mm": 1.6
  },
  "dimensions_mm": {
    "patch_width": 37.23,
    "patch_length": 28.81,
    "board_width": 60,
    "board_length": 60,
    "feed_width": 3.06,
    "inset_depth": 8.64,
    "inset_gap": 0.32
  },
  "simulation": {
    "max_passes": 20,
    "min_passes": 2,
    "min_converged_passes": 2,
    "max_delta_s": 0.02,
    "sweep_points": 101,
    "air_margin_lambda": 0.25,
    "surface_mesh_mm": 1.0,
    "port_mesh_mm": 0.3,
    "sweep_type": "Interpolating",
    "verification_band_ghz": [2.4, 2.5]
  },
  "targets": {
    "s11_db": -10,
    "match_band_s11_db": -10,
    "vswr_max": 2,
    "gain_dbi": 5,
    "match_band_ghz": [2.4, 2.5]
  },
  "assumptions": ["板材参数为用户指定的标称值。"],
  "source_prompt": "原始需求"
}
```

`name` 限 ASCII 字母开头、字母数字下划线、不超过 64 字符，用于 HFSS 设计名和文件名；中文需求完整保存在 `source_prompt`。必须显式给 `topology` 和 `frequency_ghz`。其余字段可省略。不能把 `band_ghz` 当成保证达标带宽：它是仿真扫频范围；带宽指标使用 `targets.match_band_ghz`。

`targets.vswr_max` 是中心频率处线性 VSWR 的严格上限。若只给该项而没有 `s11_db`，脚本使用等价的 S11 门限；例如 VSWR<2 对应 S11<−9.542425 dB，不擅自附加 −10 dB 要求。若同时显式提供 S11 和 VSWR，两者都需满足。

`targets.s11_db` 控制中心频点验收。需要采用不同的整带门限时，设置 `targets.match_band_s11_db`；`match_band_ghz` 声明要求满足该门限的整个频段，程序根据扫频采样及独立离散点检查，不能将有限采样结论当作连续频域的数学保证。省略 `match_band_s11_db` 时沿用 `s11_db`。

`targets.vswr_db_max` 是 `dB(VSWR(Port1))` 的严格上限，单位 dB，区别于线性 VSWR。当前用户明确要求第一张图低于 2，使用 `"targets": {"vswr_db_max": 2}`；规范化后保留这个字段，补充线性上限 1.2589254117941673，默认 S11 门限为 −18.814544308479654 dB。多个显式限制同时存在时分别验收，不擅自放宽任意一项。有效 dB 门限范围 0.01–40 dB。

| 拓扑 | 可覆盖的 `dimensions_mm` 字段 | 模型 |
|---|---|---|
| `patch` | `patch_width`, `patch_length`, `board_width`, `board_length`, `feed_width`, `inset_depth`, `inset_gap` | XY 平面矩形内嵌馈电贴片、有限地板、介质板、板边集总端口 |
| `patch_array` | 继承单贴片尺寸，并由 `array.spacing_x_mm` 定义阵元间距 | 首版仅支持沿 X 排列的 1×4 矩形贴片阵列，一个板边 50 Ω 端口、实体两级等幅同相企业馈电树、有限介质板和公共地板；详见 [阵列模型](patch-array.md) |
| `aperture_patch` | `patch_width`, `patch_length`, `board_width`, `board_length`, `feed_width`, `slot_length`, `slot_width`, `feed_stub_length`, `feed_sub_h`, `patch_sub_h`，可选 `transformer_width` 和 `transformer_length` | 单个矩形贴片、上下两块同名义参数介质、带横向耦合缝隙的有限地板、背面微带线/开路枝节、可选印制阻抗变换段、板边集总端口 |
| `cpw_slot` | `board_width`, `board_length`, `feed_width`, `feed_gap`, `slot_width`, `slot_length`, `feed_stub_length`, `cpw_feed_extension` | 单层有限介质板、带矩形开槽和CPW馈线通道的共面地、伸入槽内的中心导体枝节、均匀馈线延伸段和终端波端口 |
| `dipole` | `total_length`, `wire_radius`, `feed_gap` | Z 轴两个 PEC 圆柱臂、间隙集总端口；总长度包含馈电间隙 |
| `monopole` | `rod_length`, `wire_radius`, `feed_gap`, `ground_width`, `ground_length` | 有限矩形地板上的 Z 轴 PEC 圆柱、底部间隙馈电；杆长不含间隙 |

尺寸单位统一为 mm；频率字段统一为 GHz。`substrate` 用于贴片和 `cpw_slot`。孔径耦合贴片的 `substrate.thickness_mm` 是馈电层厚度，`substrate.radiator_thickness_mm` 是地板上方的辐射层厚度；两层使用规格内相同的介电常数和损耗角正切。默认 `metal={"model":"pec"}`；贴片与 `cpw_slot` 支持 `"model":"copper"` 的光滑有限电导率薄层，默认 σ=5.8×10⁷ S/m、厚度 0.035 mm。PEC 模式不接受厚度或电导率。

`patch_array` 需要有限电导率铜，`targets.radiation_efficiency_min` 使用 0–1 的线性效率门限。当前阵列契约拒绝非 1×4 行列数、非企业馈电、非等幅权重和非零扫描相位。闭环可覆盖 `dimensions_mm.inset_depth`、`dimensions_mm.inset_gap`、`array.transformer_length_mm`、`array.line_width_50_ohm_mm`、`array.line_width_70_71_ohm_mm` 和 `array.root_trunk_width_mm`；归一化器仍检查槽口、线宽顺序、变换段长度和板内边界。几何路径等长不是阵元幅相的仿真结果；没有逐阵元复电流证据时，幅相指标保持未验证。

`cpw_slot` 的 `slot_width` 沿 X、`slot_length` 沿 Y，槽位于地板中心。CPW中心导体沿 +Y 从板边馈入，末端由 `feed_stub_length` 控制并应停在槽内；地板中的馈线通道宽度为 `feed_width+2*feed_gap`，且延伸到矩形槽的近端边缘。馈线与开槽地板位于介质同一面。`cpw_feed_extension` 默认12 mm，且必须不少于5倍介质厚度；中心导体、介质与共面地一起延伸到紧凑终端波端口面。S、VSWR和阻抗报告均参考此物理端口面，AEDT隐式去嵌关闭。使用 `DrivenTerminal`；中心信号、左地和右地分别定义为三个连续端子 `Port1_T1/T2/T3`，两个地端子采用低阻参考；目标反射采用实际激励的中心信号终端 `St(Port1_T1,Port1_T1)`，不得改用左右地之间的混合模共模。不能将截面上分离的左右地边段伪装成一个不连续端子。50 Ω仅为终端S参数重归一化参考阻抗；`feed_width` 的默认初值不是已综合证明的50 Ω CPW。端口面、三端子接触、原生日志及VSWR/S一致性必须检查；输入阻抗由复S11和50 Ω参考推导，同时另列HFSS原生`Zt`对角量，若不一致需明确标注且不得宣称独立阻抗交叉验证通过。此模型不包括连接器/同轴过渡。

CPW空气域不是沿馈电轴居中的：馈线侧的Y向边界由波端口面决定，辐射侧距板边为 `air_margin`；X和Z方向各侧也须满足所设边距。端口导管与空气盒合并后，必须通过AEDT原生顶点验证预期边界 `x=±(board_width/2+air_margin)`、`y_min=−board_length/2−cpw_feed_extension`、`y_max=board_length/2+air_margin`、`z=[−air_margin, sub_h+air_margin]`。空气域边界不仅要满足HFSS模型合法性，还要防止起点/长度组合造成空气余量重复计算或不足。

孔径耦合贴片用居中横向地板槽，微带线沿 +Y 穿越槽中心，并以可调开路枝节结束；该参数化模板不表示连接器、罩体或制造公差。

可同时给出 `transformer_width` 和 `transformer_length`，在槽输入侧增加一段与馈线连为一体的加宽铜微带变换段，结束位置为 Y=−slot_width/2。其宽度必须大于馈线宽度，长度必须容纳在板边与槽之间。它改变实际匹配网络，包含实际材料损耗；不会改变端口的 50 Ω参考阻抗、几何参考平面或去嵌设置。省略这两个字段时为等宽馈线。

初始尺寸：`lambda0_mm = 299.792458 / f_GHz`。贴片宽度使用半波矩形贴片估算，长度包含有效介电常数和边缘延长修正；微带线宽通过准静态阻抗公式反解。内嵌深度初始取贴片长度的 0.30，孔径槽和开路枝节长度采用波长比例初值，均需全波调谐。偶极子总长初始取 `0.47 lambda0`；单极子杆长初始取 `0.235 lambda0`。这些是建模起点，不是性能保证。

默认值：扫频为中心频率的 0.8–1.2 倍；端口 50 Ω；贴片板材 `epsilon_r=4.4`、`tan_delta=0.02`、厚度 1.6 mm；20 个最大自适应 pass；收敛门限 `Delta S=0.02`；连续收敛 1 次；扫频 101 点。高精度调谐应显式指定较严格设置，而非把默认值当成误差保证。`surface_mesh_mm` 和 `port_mesh_mm` 可选；`verification_band_ghz` 可选，产生端点和中点共三个离散验证点。省略某字段时，应在给用户的交付说明中说明相关假设。板材商标不能替代用户确认的频率相关介电参数。

`simulation.linear_solver` 支持 `Direct`（默认）和 `Iterative`；迭代线性求解器残差为 1e−6。`percent_refinement` 默认 30，范围 10–50。线性求解残差不替代自适应 Delta S 收敛。资源不足时可以选择迭代线性求解器，并用实际结果和数值复核证明精度。

`simulation.screening_only=true` 要求 `verification_band_ghz`，禁用密集扫频，只求解三个真实离散频点及自适应中心频率远场。此时 `s11.csv` 来自离散解，`acceptance=screening_only`；即使三个点均满足门限，也不能据此宣称连续带宽达标。最终交付须设回 false，运行完整扫频与数值稳定性复核。

孔径耦合模型若同时提供 `substrate` 厚度和对应的 `dimensions_mm.feed_sub_h / patch_sub_h`，两处必须一致，避免按一个厚度综合、却按另一厚度建模。

离线 `--prompt` 只识别一种模板、一个带单位频率和已知基板名称。涉及尺寸、性能指标、频带、多频/圆极化/阵列/孔径耦合等，使用 skill 将需求写成规格；超出上述模型能力时扩展原生建模器，不要删掉需求来套模板。

结果判定：

- `validation_passed` 只说明 HFSS 内建模型检查通过。
- `solved` 和 CSV 导出只说明产生了解；最大迭代次数耗尽也可能产生解。
- `metrics.json` 的 `sampled_targets` 检查中心频率 S11、可选线性 VSWR 上限、匹配频带及峰值实现增益。有 `matching_target.csv` 时，中心值使用 LastAdaptive 的精确复数 S11；否则标记为扫频插值。频带交点由 dB 样本线性插值得到。
- `targets.broadside_gain_dbi` 使用 Theta=0° 的总实现增益；`targets.front_to_back_db` 使用 Theta=0° 与 180° 的总实现增益差，另报告正前方相对整个后半球最大后瓣的差。孔径耦合贴片的 `targets.cross_pol_isolation_db` 使用 Ludwig-3 `dB(RealizedGainL3Y) - dB(RealizedGainL3X)` 在目标频率、Theta=0°、Phi=0°评估，单位 dB；1° 近轴值单独报告，不是全空间交叉极化上限。HFSS 导出重复 Theta 列时，逐行确认两条分量对应相同角度。
- S 参数必须是 `dB(S(Port1,Port1))`；其他端口或 S21 等不能替代。非有限值或损坏的 S11 行会拒绝读取，不能静默丢掉后跨越插值。增益只采用与目标频率匹配的 dB 实现增益行。
- `convergence` 仅在识别出单频 `Setup1` 的官方收敛记录，且目标值与规格一致时自动判定 `converged` 或 `not_converged`；缺少或不能识别的记录为 `unverified`。不能单凭 `AnalyzeAll()` 返回就宣称收敛。
- 增益来自中心频率 `LastAdaptive` 的 `3D` 球面 1° 网格采样最大值；不覆盖扫频全带，也不是方向约束指标。`EH` 采用用户指定的 Phi=0/90°、Theta=−180–180°、步长 1°。
- `acceptance` 在目标与收敛均通过时为 `passed_sampled_model`，仅适用于当前简化模型及采样分辨率；目标不满足或未收敛为 `failed`，缺失必需指标为 `unverified`，满足采样目标但缺少收敛证据时为 `pending_convergence_review`。
- 金属默认为 PEC；贴片铜薄层可计入表面导体损耗。粗糙度、同轴连接器、巴伦、外壳、工艺容差及色散材料需要单独建模。偶极子默认没有实体巴伦。

`inspect` 读取失败会撤销旧的通过指标，将 `metrics.json` 更新为 `invalid_exports / unverified` 并返回退出码 2，避免下游误用过期结果。

HFSS 项目使用现代原生扩展名 `.aedt`。若用户说“hfss 文件”，默认交付可由 HFSS 打开的 `.aedt`；不要把脚本、JSON 或任意文本改扩展名充当工程，也不要把 `.aedt` 改名为旧版 `.hfss`。
