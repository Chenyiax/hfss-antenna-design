# 盲测与有预算的设计闭环

本模式衡量通用性并控制求解成本，不保证任意需求在预算内有可行解。自然语言规格仍由AI理解；调度器只接受确认后的JSON。核心脚本只用标准库。

## 工具和测试隔离

- `campaign.py`：固定需求、材料和拓扑，有界参数搜索、阶段预算、最终独立验证。
- `benchmark.py`：封存任务、隔离发题、独立评分、重新读取原始证据、分组汇总。
- `benchmark_agent.py`：使用本地已登录Codex CLI的新临时会话进行快速需求测试；不启动HFSS。
- `calibrate_budget.py`：从manifest的实际运行时间估算初始预算；超时作为删失下界，不当作完成样本。

`benchmarks/suites/v1.json` 是历史封存版，保留其原承诺，不再修改。当前基准为 `benchmarks/suites/v2.json`，包含20条快速测试和6个真实求解任务；`v2.commitment.json`保存SHA-256承诺。v2求解任务包含控制器可直接消费的筛选、最终解、复核时长、求解次数和显式参数边界。原有三个例子为开发案例，不计盲测。创建者已见评分规则；只有未见规则的全新独立代理会话才能进入盲测统计。用某个结果修改skill后，该任务转为开发用，另外创建保留集，不覆盖旧承诺。

发题目录仅包含skill、提示词、预算和答复格式，不含判分规则或参考尺寸。独立代理不得读取原工作区或评分文件。目前是**逻辑目录隔离和会话记录，不是操作系统强制读隔离**。严格防泄漏需在仅能访问发题目录的账户/容器中执行；独立会话声明不能替代这种隔离证明。

## 预算和搜索

配置见项目根 `benchmarks/configs/development_patch1800.json`，与天线规格分开；不能把campaign配置传给 `antenna.py --spec`。

- `total_seconds`从初始化起累计墙钟时间；人工等待、暂停均计入，续跑不重置。先准备好再init。
- `max_solves`计入所有启动尝试，包括失败、超时、筛选、最终解和独立验证。
- `per_solve_seconds`为单次原生AEDT上限；`screen_seconds`、`final_seconds`、`verification_seconds`既是阶段估计也是阶段原生运行上限。启动、导出及终止清理另有少量开销，不是操作系统硬实时保证。
- `reserve_solves`至少3，为完整参考解、细网格和大空气域检查预留次数；同步预留 `final_seconds+2*verification_seconds` 时间。预算不足时拒绝新筛选。
- `stagnation_candidates`、`min_improvement`控制停滞；参数清单规定可调尺寸上下界、步长与最小步长。

当前自动搜索支持patch、aperture_patch、stacked_cp，采用有界坐标搜索：每次改变一个参数，避免重复几何，无改善则减半步长；只有实际收敛证据才能更新最佳候选。排序先看缺失证据数、失败硬约束数，再看最大/总归一化违约；不能用更高增益抵消匹配失败。属于局部搜索，不证明全局不可行。

板尺寸、端口及层厚不在当前自动调参范围；新拓扑仍须扩展。已有 `tune_cp.py`、`tune_matching.py` 可用于独立诊断，但尚未自动接入坐标控制器，不宣称已实现完整工程师推理。

筛选不是全带验收。性能通过后恢复原始完整设置，以固定几何参考R建立R→细网格M、R→大空气域A，交付R；沿用既定Γ/增益/带边S11/轴比门限。终态为complete才表示两项独立验证通过。

## 启动、暂停、恢复

在项目根运行，python替换成实际解释器：

```powershell
python hfss-antenna-design/scripts/campaign.py init --config benchmarks/configs/development_patch1800.json --output outputs/my_campaign
python hfss-antenna-design/scripts/campaign.py run outputs/my_campaign --aedt-exe "D:/Program Files/AnsysEM/v231/Win64/ansysedt.exe"
python hfss-antenna-design/scripts/campaign.py status outputs/my_campaign
```

`--max-new-jobs 1`只执行一个新作业然后检查点暂停。创建campaign目录内的 `PAUSE` 文件会在当前求解结束后暂停；删除该文件后用同一run命令恢复。不中断用户HFSS会话。中断后核验旧launcher PID；仍活跃时不重复启动。原生运行由RunGuard跨任务串行化。

每30秒输出原生阶段、收敛和预算，同时更新 `progress.json`。`campaign_state.json`记录启动原因、请求哈希、PID、超时和结果；`campaign_summary.json`为交付结论。

终态区分complete、targets_not_met、verification_failed、budget_exhausted、per_run_budget_exhausted、stalled、evidence_invalid、environment_blocked。预算耗尽或局部停滞不等于不可行；退出码0也不等于达标。失败不无限重试。终态不在原配置上增加预算；新任务使用新目录并关联前次消耗。

```powershell
python hfss-antenna-design/scripts/calibrate_budget.py outputs/<run1> outputs/<run2> --output outputs/<new-calibration.json>
```

没有完成样本时不编造估计。默认建议为已完成最大耗时加30%启发式余量，不能作为运行时间保证。

## 独立发题与评分

```powershell
python hfss-antenna-design/scripts/benchmark.py stage --suite benchmarks/suites/v2.json --seal benchmarks/suites/v2.commitment.json --case S01 --skill-root hfss-antenna-design --output outputs/blind_S01_candidate --track candidate
```

独立设计者仅读取发题目录，提交response.json。求解任务按指定预算建立campaign；回复包括原始spec和campaign_directory。评分器核对原始CSV、几何、收敛、每项硬指标、预算账本及同一参考工程的网格/空气域比较。

```powershell
python hfss-antenna-design/scripts/benchmark.py grade --suite benchmarks/suites/v2.json --seal benchmarks/suites/v2.commitment.json --case S01 --response outputs/blind_S01_candidate/response.json --receipt outputs/blind_S01_candidate/stage_receipt.json --output outputs/blind_S01_candidate/grade.json
```

快速测试可以自动调用全新Codex会话并保留完整日志：

```powershell
python hfss-antenna-design/scripts/benchmark_agent.py --suite benchmarks/suites/v2.json --seal benchmarks/suites/v2.commitment.json --cases F01 F02 F09 F18 --skill-root hfss-antenna-design --track candidate --output outputs/fast_candidate_new --agent-timeout 600
```

基线用 `--track baseline --skill-root benchmarks/baselines/before_budget_loop_20261112.zip`，不能拿当前文件冒充旧版。比较保持任务、预算和执行环境一致。快速需求识别与真实电磁成功率分组报告；待测任务不当作成功或失败。代理调用失败要单独记录，不能虚构完整盲测成绩。
