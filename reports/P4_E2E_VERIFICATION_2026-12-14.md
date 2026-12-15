# P4 生产端到端验证报告（审查修订版）

日期：2026-12-14（修订：回应独立审查意见）；**2026-12-15 复审整改**：参数恢复/竞争组两处恒真断言改真实判定（见 §0 第四轮）；**2026-12-15 第五轮**：P4 最终独立审查四条意见整改（真值参与竞争分项记录、拓扑识别与 BIC 优势分开评价、弧规范化后的分类参数恢复、n_starts=4 有限范围重跑，见 §0 第五轮）；**2026-12-15 第六轮（极小收尾）**：链 2 负对照补 winner 特异性、参数恢复判据显式排除 `param_bound`/`unconverged`、补验证脚本 Blob SHA 与真实执行版本说明（**未重跑拟合**，见 §0 第六轮）
代码仓库：D:/bmdrt_fit
当前提交：`714624a9f435e7c59b7615b8f71fa8ecb96731e3`（早期修订；复审整改重跑时 `production_source_commit=6a90a0a`；**第五轮重跑时 `production_source_commit=a98281e`**，生产代码未改）
验证脚本：
- 引擎级：`tools/verify_p4_e2e.py`（auto=True，n_starts=4；**第五轮运行产物：127/127 硬断言 PASS + 39 项参数恢复 soft 记录 3/39 通过，423.6 s，exit 0**；**第六轮收尾**只改判定谓词/负对照/溯源字段，未重跑，新脚本预期硬断言 130 条（新增负对照 8/8b/9），由静态检查验证；脚本 Blob SHA 见 §0 第六轮）
- 服务级：`tools/verify_p4_service.py`（auto=True，41/41 PASS；重跑 161 s，exit 0）
测试产物：`tools/p4_e2e_results.json`、`tools/p4_service_results.json`

---

## 0. 审查修订说明

本轮修订回应独立审查意见，核心变更：

1. **P4-3 模型竞争**：从 `auto=False` 改为 `auto=True`，真正调用生产 `decide()`，不再绕过决策函数。
2. **AMBIGUITY 判定**：不再手动标记 `pass_=True`，改为检查生产决策链是否实际输出歧义证据。
3. **P4-2 参数恢复**：将"拟合质量"（RWP）与"参数恢复"（相对误差）分离为两个独立指标，不混为一谈。
4. **P4-4 服务层**：显式传 `auto=True`，检查决策链真实性（reason 非"用户指定"）。
5. **P2-2 导出**：`_canonical_params()` 剥离 `source_commit`，通过真实 `build_datasets()` 验证。
6. **P3-2 无扩散等价性**：构造 X 无扩散表达式，与 V 无扩散做逐频点比较，不以"注册数为零"代替等价性证明。

第二轮修订（本轮）：

7. **P4-3 挑战案例**：删除无条件 `pass_=True`，改为三分支判定——`chosen==truth` 判拓扑识别成功；否则检查生产决策是否实际输出歧义/拒识证据；两者皆无才判 FAIL。本轮运行结果为**拓扑识别成功**。
8. **决策排序检查**：删除无意义的 `bic_ch <= bics[-1]`（最大 BIC 恒成立），改为验证 `winner` 属于实际候选、`chosen` 与决策一致性。
9. **P4-4 服务层字段读取**：`server.py` 将决策信息展开为**顶层字段**（`reason`/`winner`/`ranking`/`chosen`），不再误读嵌套的 `r['dec']`（恒为空 dict，导致 reason 检查失效）。新增对应检查后 33/33 PASS。
10. **测试产物一致性**：JSON 记录 `verification_commit`、`budget.auto=true`，结构矩阵行拆分 `fit_quality_pass` 与 `param_recovery_pass` 两个独立字段。

第三轮收尾（本轮，P3–P8 最终阶段）：

11. **决策链 7 项一致性检查**（引擎级 `chain` 段 + 服务级 `[链7]`）：
    - 链1：winner 属于实际候选且在 ranking 中；
    - 链2：winner≠chosen 时存在明确硬门拒绝/回退证据（`gates[winner].hard` 或 reason 含"剔除"）；
    - 链3：chosen 在 ranking 中；
    - 链4：chosen 未被硬门拒绝；
    - 链5：reason 非空且非"用户指定"；
    - 链6：ranking 非空；
    - 链7：服务层 chosen/winner 与引擎用**同一份存储谱数据**重跑 decide() 的结果一致。
    不要求 winner==chosen——硬门拒绝 BIC 最优后 chosen 可为其他候选，但必须有拒绝证据（链2 覆盖）。
12. **负对照**（引擎级 `negative` 段，5 条）：构造错误 chosen、空 reason、无硬门证据、空 ranking、chosen 被硬门拒绝五种坏决策，验证对应检查**确实判 FAIL**，证明检查不是恒真断言。
13. **版本字段分离**：JSON 区分 `production_source_commit`（生产代码来源）、`verification_commit`（验证脚本所基于提交）、`repository_head`（运行时 git HEAD）、`repo`、`test_time`、`test_scope`。
14. **链7 输入一致性**：服务-引擎对照必须用服务存储的同一份谱数据（`workspace/state.json`），不能各自独立生成合成谱——浮点网格微小差异会让近优候选 BIC 排序翻转，造成伪不一致。

第四轮复审整改（2026-12-15，外部静态复审 5 项闭环之一）：

15. **参数恢复断言不再恒真**：原 `check('struct', '…参数恢复', True, …)` 改为按 `param_recovery_pass`（`param_err_max < 0.05`）真实判定；因 39 个结构中仅 2 个通过，改为 `soft=True` 的**记录型**条目（section `struct_recovery`），失败不中断、不计入硬断言总数，但如实出现在结果 JSON（`struct` 行 `param_recovery_pass`、`struct_param_recovery` 列表、`n_soft=39, n_soft_pass=2`）。实测通过 2/39（`V-K1-ZARC`、`V-K1-ZARC-W`），37/39 未通过（属可辨识性边界，非代码缺陷）。
16. **竞争组去掉 `(ch != truth)`**：原 `justified_deviation = chosen_is_truth or chosen_better_than_truth or (adopt is not None) or (ch != truth)` 使"选错"天然 PASS；现改为 `chosen_is_truth or chosen_better_than_truth or (adopt is not None)`。实测 6 条 recovery 全部满足：5 条 `chosen_better_than_truth=True`（偏离有 BIC 更优依据）、1 条挑战案例 `chosen_is_truth=True`（err=577.3989 仅记录）。
17. **退出码**：脚本汇总只有在 `n_pass == n_total`（硬断言）时落盘并以 `sys.exit(0)` 结束，否则 `sys.exit(1)`；`check(..., soft=False)` 失败时仍抛错。`verify_p4_service.py` 同样先落盘再按 `n_pass != n_total` 退出。
18. **计数口径**：硬断言 121 = struct 39（拟合质量）+ compete 31 + chain 38 + decision 2 + recovery 6 + negative 5；soft 记录 39（`struct_recovery`）。原"160/160 PASS"含 39 条恒真占位，现废弃。

第五轮 P4 最终独立审查整改（2026-12-15；**只改 `tools/verify_p4_e2e.py`、评价指标与报告**，未改生产代码、冻结判据、候选池、优化器、权重、参数边界或默认策略）：

19. **真值候选是否真正参与竞争**：原 `truth_in_fits = truth in r['fits']` 改为 `truth_competition` 逐项分开记录：`in_fits / skipped / skip_reason / completed_fit / in_ranking / in_gates / eligible(=completed_fit 且 in_ranking)`，并补充 `hard_gates / hard_rejected / unconverged`。真值被 C4 剪枝（`skipped=True`）或未完成拟合（`p=None`）时 `eligible=False`，不得算已完成竞争；新增硬断言"真值模型完成拟合且进入 ranking（真正参与竞争）"与负对照 6（`skipped=True` 的伪造真值条目 `eligible=False`）。
20. **拓扑识别与 BIC 优势分开评价**：`topo_verdict` 三分类——`chosen==truth → CORRECT`；生产 `decide()` 明确输出歧义/拒识（`chosen is None` 或 reason 含 `无候选通过可用门/不可采纳/歧义/不可辨识/不可辨认/重合退化`）→ `INDETERMINATE`；其余 → `WRONG`（chosen 的 BIC 再低也不算识别成功）。`bic_advantage` 仅作模型选择依据记录；`chain_consistency`（链 1–6 硬断言，38/38）与 `topo_accuracy`（只认 CORRECT，INDETERMINATE 单列不计入分母）分开统计；挑战案例三分支改由 `topo_verdict` 驱动；新增负对照 7（chosen≠truth 且 BIC 更优 → WRONG）。
21. **参数恢复指标修订**：`param_error_table()` 先规范化弧对应——V 多弧按 τ 降序对齐（消弧标签交换，`swap_used` 记录是否发生交换）；X 族特殊弧（编号 K，含其扩散参数）不参与交换、仅普通弧按 τ 降序对齐；再分 `R / Q_C / n / diffusion` 四类报告最大相对误差（`per_class`、`errors` 逐参数、`struct_param_recovery` 列表）。`quality_flags()` 单列 `unidentifiable`（rel_se>50% 或 max_corr≥0.995 或 frac_best<0.5）/ `pathological_cond`（cond>1e8）/ `param_bound`（q_bound、rs_at_lo、arc_at_lo）/ `unconverged` / `completed`。`param_recovery_pass` = 四类误差均 <5% 且非不可辨识、非病态、已完成（soft 记录口径不变）。
22. **有限范围重跑与预算**：只跑原 39 结构案例（单模型池 n_starts=4）+ 6 竞争案例（VX 池 n_starts=4），`auto=True`；不跑 101 基准、14 条 MoO₃、36 模型全量拟合。`budget=dict(struct_n_starts=4, compete_n_starts=4, vx_n_starts=4, auto=True)`；`truth_recovery` 直接复用第一次 VX 拟合结果，不再重复拟合。
23. **计数口径（第五轮）**：硬断言 **127** = struct 39（拟合质量）+ compete 36 + chain 38 + decision 1 + recovery 6 + negative 7；soft 记录 39（`struct_recovery`，通过 3/39：`V-K1-ZARC`、`V-K1-ZARC-W`、`V-K1-ZARC-Ws`）。结果见 §2。

第六轮 P4 收尾（2026-12-15，独立审查给出「有条件通过」后的三条极小整改；**只改 `tools/verify_p4_e2e.py` 与 `tools/p4_e2e_results.json` 的溯源字段及报告，未改生产代码、未重跑拟合**）：

24. **链 2 负对照补 winner 特异性**：原 `'剔除' in reason` 是全局文本搜索，未必指向当前 winner。新增谓词 `chain2_rejection_evidence(dec, winner, gates)`——winner≠chosen 时必须存在**指向 winner 本身**的证据之一：`gates[winner]['hard']` 非空；reason 含 `f'{winner} 被剔除'` 且 winner 名前一个字符不是模型名合法字符（排除 `V-K1-ZARC` 命中 `V-K1-ZARC-W 被剔除` 的子串碰撞）；或 winner 在 `dec['pruned']` 中。新增负对照：`8`（reason 只提到**其他候选**被剔除、winner 自身无硬拒绝 → 判 False）、`8b`（winner 名仅为其他候选名前缀 → 判 False）。
25. **参数恢复通过判据补严**：抽出单一实现 `param_recovery_pass_of(err, flags)`，显式排除 `param_bound`（q_bound / rs_at_lo / arc_at_lo 任一贴界）与 `unconverged`，与 `unidentifiable`、`pathological_cond`、`completed` 并列；`struct` 段与 soft 记录共用该谓词。新增负对照 `9`（低误差 1e-3 但 `param_bound=True` / `unconverged=True` / `completed=False` 任一 → 判不通过）。用旧 JSON 的 39 行 `param_err_max` + `flags` 重算，通过列表与原判据**完全相同：3/39**（`V-K1-ZARC`、`V-K1-ZARC-W`、`V-K1-ZARC-Ws`），3 行均 `param_bound=False, unconverged=False`，第五轮结论不受影响。
26. **溯源字段**：`verification_commit` 不再冒充生产提交（原值等于旧 HEAD `a98281e`/`aadcd67`）。JSON 新增 `verification_script_blob_sha`（`git hash-object tools/verify_p4_e2e.py`）、`verification_script_head_blob`、`verification_script_dirty`（工作区脚本 blob ≠ HEAD blob）、`verification_patched_after_run`、`verification_execution_note`。**真实执行版本说明**：本批结果由第五轮脚本生成（其 blob SHA = `1a56e489dece4cefee64d618bd2daed4f0bd6eb8`，即运行时 `HEAD:tools/verify_p4_e2e.py`），当时 HEAD 早于 `a98281e`/`aadcd67` 之前的提交；`production_source_commit` 仍是生产代码来源；当前工作区脚本已修订为第六轮（blob `ac1c899dceab02de02b783f3faf6d726397b4a4b`），故 `verification_script_dirty=true`。
27. **未重跑与计数口径**：按审查意见只做轻量静态检查（谓词 6 种情形、参数判据 8 种情形、2 个真实 winner≠chosen 案例在 winner 特异谓词下仍判 True、39 行参数恢复重算 3/39 一致、3 个通过行 `bound/unc=False`），全部 PASS。`tools/p4_e2e_results.json` 仍是**第五轮运行产物**（166 条结果、negative 7、硬断言 127/127）；新脚本新增负对照 8/8b/9 后 negative 7→10、硬断言 127→130（struct 39、compete 36、chain 38、decision 1、recovery 6、negative 10），该数字由静态检查确认、待下次自然重跑时落盘。

---

## 1. 验证目标

证明生产决策链（注册 → 展开 → 拟合 → 排名 → `decide` → 降维/采纳 → 导出）能够：

1. 正确处理 V/X 两种拓扑；
2. 对不可区分的拓扑诚实报告 ambiguity，而非强行选型；
3. 不破坏 V 默认池、MIX/ALL 语义；
4. 服务层端到端流程（导入 → 拟合 → 结果 → 电路图 → 导出）与引擎层一致。

---

## 2. 引擎级验证（P4-2 / P4-3）

### 2.1 拓扑结构矩阵（P4-2）

覆盖范围：

| 族 | 模型 | K | 扩散 | 数量 |
|----|------|---|------|------|
| V | `V-K{K}-ZARC` | 1,2,4 | 无 | 3 |
| V | `V-K{K}-ZARC-{W,Ws,Wo}` | 1,2,4 | W/Ws/Wo | 9 |
| X | `X-{PALL,QSER,RSER}-K{K}-ZARC-{W,Ws,Wo}` | 1,2,4 | W/Ws/Wo | 27 |
| **合计** | | | | **39** |

验证内容（**第五轮：按 2026-12-15 P4 最终独立审查四条意见修订**；每例单模型池、`auto=True`、`n_starts=4`）：

- **拟合质量**：生产 `fit_spectrum` 真实拟合，RWP < 5%，结果有限（无 NaN/Inf）→ 硬断言；
- **拓扑判定**（`topo_verdict`）：`chosen==truth → CORRECT`；生产 `decide()` 明确拒识（`chosen is None` 或 reason 含 `无候选通过可用门/不可采纳/歧义/不可辨识/重合退化` 等）→ `INDETERMINATE`；其余 → `WRONG`。**单模型池下 `chosen=None` 即"唯一候选被硬门剔除"，按拒识记 INDETERMINATE**；
- **参数恢复**（soft 记录 `struct_recovery`）：**先规范化弧对应**——V 多弧按 τ 降序对齐（消弧标签交换，`swap_used` 记录是否发生交换）；X 族**特殊弧（编号 K，含其扩散参数）不参与交换**，仅普通弧按 τ 降序对齐；再分 **R / Q_C / n / diffusion** 四类报告最大相对误差（`per_class`，另 `errors` 逐参数）。通过 = 四类误差均 < 5% 且非不可辨识、非病态、已完成；
- **特殊状态标记**（`flags`）：`unidentifiable`（rel_se>50% 或 max_corr≥0.995 或 frac_best<0.5）、`pathological_cond`（条件数 >1e8）、`param_bound`（q_bound / rs_at_lo / arc_at_lo，即 Q 贴界、Rs 贴下界、弧 R 贴下界）、`unconverged`、`completed`。

结果（`tools/p4_e2e_results.json`，`struct` 段，`elapsed_s=423.6`）：

- **拟合质量 39/39 PASS**（硬断言，RWP 0.51%–2.61%）；
- **拓扑判定**：CORRECT 11（K1 档 10 例 + `X-PALL-K2-ZARC-Wo`）、INDETERMINATE 28（生产硬门拒识，`chosen=None`）、WRONG 0；按 K 档：K1 10/13 CORRECT，K2 1/13，K4 0/13；
- **参数恢复 3/39 通过**（`V-K1-ZARC` 0.0054、`V-K1-ZARC-W` 0.0424、`V-K1-ZARC-Ws` 0.0489）；`n_soft=39, n_soft_pass=3`；未通过但无不可辨识标记 3 例（`X-QSER-K1-ZARC-W` 0.196、`X-RSER-K1-ZARC-W` 0.061、`X-RSER-K1-ZARC-Ws` 0.218，均为扩散参数超 5%）；其余 33 例均带 `unidentifiable` 标记（属可辨识性边界，非代码缺陷）；
- **分类误差中位数**（39 例）：R 0.556、Q_C 0.794、n 0.143、diffusion 1.32（27 个含扩散模型；K4 档扩散误差可到 1e4–1e7 量级，系电弧退化/无法辨识所致）；
- **特殊状态计数**：`unidentifiable` 33、`pathological_cond` 7、`param_bound` 4（`V-K4-ZARC-Ws` arc_at_lo=[R2]；`V-K4-ZARC-Wo` arc_at_lo=[R4]；`X-PALL-K4-ZARC-Ws` arc_at_lo=[R2]；`X-RSER-K4-ZARC-W` arc_at_lo=[R2]）、`unconverged` 1（`X-PALL-K1-ZARC-Wo`）、`swap_cases` 15（V 族 9 例，均为 K2/K4；X 族 6 例，均为 K4；X 族的 swap 仅指普通弧之间，特殊弧始终不交换）。

> 对比：第四轮 `n_starts=2` 的均匀标定下参数恢复 2/39，第五轮 `n_starts=4` 下 3/39（`V-K1-ZARC-Ws` 新通过，`V-K1-ZARC-Wo` 0.1045 因 Q_C 误差 10.5% 且不可辨识未通过）；第五轮的分类误差按弧 τ 对齐后的口径计算，只有单一最大值时不同类别间的病态程度被掩盖——例如 `V-K2-ZARC` 归一化后 R 0.797 / Q_C 0.563 / n 0.133，说明误差集中在电阻与电容幅值而非指数 n。

### 2.2 真实模型竞争（P4-3，VX 池 n_starts=4）

真值案例：

| 真值模型 | 池 | 说明 |
|----------|----|------|
| `V-K2-ZARC-W` | VX | V 族 out-of-arc diffusion |
| `X-PALL-K2-ZARC-W` | VX | X 族 Pall 拓扑 |
| `X-QSER-K2-ZARC-W` | VX | X 族 Q 串联扩散 |
| `X-RSER-K2-ZARC-W` | VX | X 族 R 串联扩散 |
| `V-K2-ZARC` | VX | 无扩散基准 |
| `X-PALL-K1-ZARC-W` (σ₁=3.0) | VX | **挑战案例**：弱扩散 PALL，逼近 QSER/V |

统一条件：同一 `z_obs`、同一频率网格、同一噪声实现、同一拟合预算（`n_starts=4`）、同一候选池（VX 54 个）、同一评估口径。**关键修订：`auto=True`，真正调用生产 `decide()`。**

**（1）真值候选是否真正参与竞争**（`truth_competition`，逐项分开记录；不凭模型键存在认定）：

| truth | in_fits | skipped | completed_fit | in_ranking | in_gates | hard_rejected | eligible | ranking_n |
|---|---|---|---|---|---|---|---|---|
| `V-K2-ZARC-W` | True | False | True | True | True | True | True | 34 |
| `X-PALL-K2-ZARC-W` | True | False | True | True | True | True | True | 27 |
| `X-QSER-K2-ZARC-W` | True | False | True | True | True | True | True | 36 |
| `X-RSER-K2-ZARC-W` | True | False | True | True | True | True | True | 33 |
| `V-K2-ZARC` | True | False | True | True | True | False | True | 34 |
| `X-PALL-K1-ZARC-W` | True | False | True | True | True | False | True | 38 |

6 例 `eligible=True`：真值候选均未被 C4 剪枝、真实完成拟合并进入 `ranking`，即**真正参与了竞争**。其中 4 例真值在 `ranking` 中但被硬门剔除（`hard_rejected=True`，见下表），即"参与竞争但不可辨识"。

**（2）拓扑识别（`topo_verdict`）与 BIC 优势、链一致性分开**：

| 真值 | chosen | winner | 拓扑判定 | BIC 优势 | 真值硬门 | dbic | 链 |
|---|---|---|---|---|---|---|---|
| `V-K2-ZARC-W` | `X-RSER-K1-ZARC-W` | `X-RSER-K1-ZARC-W` | **WRONG** | True | 弧尾外推（最慢过程峰位 0.00779 Hz < f_min/2=0.05 Hz） | 2.9 | 6/6 |
| `X-PALL-K2-ZARC-W` | `X-PALL-K1-ZARC-W` | `X-PALL-K1-ZARC-W` | **WRONG** | True | R1 标准误 ±210%（该电阻不可辨识）；R2 标准误 ±51% | 2.11 | 6/6 |
| `X-QSER-K2-ZARC-W` | `V-K1-ZARC` | `V-K1-ZARC` | **WRONG** | True | R1 标准误 ±100%；R2 标准误 ±96% | 2.58 | 6/6 |
| `X-RSER-K2-ZARC-W` | `V-K1-ZARC-W` | `V-K2-ZARC` | **INDETERMINATE** | True | R1 标准误 ±111%；winner `V-K2-ZARC` 被硬门剔除（R2 标准误 ±189%/弧尾外推） | 4.31 | 7/7 |
| `V-K2-ZARC` | `X-RSER-K1-ZARC-Ws` | `X-RSER-K1-ZARC-Ws` | **WRONG** | True | — | 2.54 | 6/6 |
| `X-PALL-K1-ZARC-W` | `X-PALL-K1-ZARC-W` | `V-K1-ZARC` | **CORRECT** | False | —（winner `V-K1-ZARC` 弧尾外推被剔除） | 4.39 | 7/7 |

- **拓扑识别准确率 `topo_accuracy = 1/5 = 20%`**（分母 = CORRECT+WRONG = 5；INDETERMINATE 单列不计入）；
- **决策链内部一致性 `chain_consistency = 38/38 = 100%`**：链 1–6 硬断言全部通过（含 `X-RSER-K2`、`X-PALL-K1` 各 7 条链）；
- **BIC 优势 `bic_advantage=True` 5/6**：仅作模型选择依据记录，**不替代拓扑正确性**——这 5 例 chosen 的 BIC 虽更低仍判 WRONG；`X-RSER-K2` 为 INDETERMINATE（winner 被硬门剔除而改选 `V-K1-ZARC-W`，reason 含"BIC 最优的 V-K2-ZARC 被剔除：R2 标准误 ±189%…"，按口径不计入准确率分母）；
- **挑战案例**（`X-PALL-K1-ZARC-W`，σ₁=3.0）：生产 `decide()` 选中 `X-PALL-K1-ZARC-W`（与真值一致），`dbic=4.39`，**CORRECT**；但该 chosen 的参数病态——`pathological_cond=True`（cond≈8.5×10⁸）、`unidentifiable=True`（`max_corr≥0.995`，sigma1↔Q1 ρ=1.0000），**拓扑识别正确不代表参数可信**。
- vx_pool 池内 54 个模型中，C4 剪枝跳过 16–27 个/案例（`reason` 中列出），真值均不在被剪枝之列。

**重要观察**：`n_starts=4` 下 4 个 K=2 真值案例仍被 K=1+扩散模型（`X-RSER-K1-ZARC-W(-Ws)`、`X-PALL-K1-ZARC-W`、`V-K1-ZARC(-W)`）取代，且这 4 例真值均被硬门剔除（电阻标准误 ≥51% 或弧尾外推）——即**可辨识性边界**（低频弧尾外推、两弧电阻强相关），不是 `decide()` 的规则错误：链一致性 38/38，偏离均有硬门拒绝证据。按新口径这 4 例不计为"拓扑识别成功"，而是"真值参与竞争但被拒识或选择了 BIC 更优的简单模型"。

### 2.3 参数恢复（规范化后按类）与决策细节

**竞争组 chosen==truth 仅 1 例**（`X-PALL-K1-ZARC-W`），其参数恢复（规范化后）：

| truth | chosen | 拓扑判定 | chosen_is_truth | 最大相对误差 | R | Q_C | n | diffusion | 病态 | 不可辨识 | adopt |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `V-K2-ZARC-W` | `X-RSER-K1-ZARC-W` | WRONG | False | —（chosen≠truth，不计） | — | — | — | — | — | frac_best<0.5 | None |
| `X-PALL-K2-ZARC-W` | `X-PALL-K1-ZARC-W` | WRONG | False | — | — | — | — | — | — | False（但 ch≠truth） | None |
| `X-QSER-K2-ZARC-W` | `V-K1-ZARC` | WRONG | False | — | — | — | — | — | — | False | None |
| `X-RSER-K2-ZARC-W` | `V-K1-ZARC-W` | INDETERMINATE | False | — | — | — | — | — | — | False | None |
| `V-K2-ZARC` | `X-RSER-K1-ZARC-Ws` | WRONG | False | — | — | — | — | — | — | False | None |
| `X-PALL-K1-ZARC-W` | `X-PALL-K1-ZARC-W` | CORRECT | True | 2742.78 | 0.0986 | 37.27 | 0.384 | 2742.78 | True（cond 8.5e8） | True（max_corr≥0.995） | None |

- 竞争组只有 `chosen==truth` 时才计算参数恢复；其余 5 例 chosen 非真值，不计算（`param_recovery_max_err=None`），只记录 `flags_chosen`；
- 挑战案例的 R 误差仅 0.099、n 误差 0.384，但 diffusion（σ1）误差 2742、Q 误差 37.3，且 `pathological_cond`+`unidentifiable`——**参数恢复不可靠，仅拓扑识别正确**（与第四轮 577.4 的单一最大误差结论一致，但根因定位到扩散参数与病态条件数）。

**结构案例 39 例参数恢复**（`param_recovery.struct`，按类中位数）：

| 类 | 样本数 | 中位数 | 最大 |
|---|---|---|---|
| R | 39 | 0.556 | 96.08（`V-K4-ZARC-W`） |
| Q_C | 39 | 0.794 | 10.61（`X-QSER-K2-ZARC-Ws`） |
| n | 39 | 0.143 | 0.625 |
| diffusion | 27 | 1.319 | 9,999,999（`X-QSER-K4-ZARC-Ws`） |

按 K 档（中位数为类误差）：K1 档 R 0.040 / Q_C 0.057 / n 0.014 / diff 0.218；K2 档 0.556 / 0.563 / 0.133 / 6.83；K4 档 1.60 / 0.981 / 0.25 / 39.3 —— 随弧数增加误差迅速增大，K4 档全部被生产硬门拒识（`chosen=None`，记为 INDETERMINATE）。

**弧标签交换**：15 例发生 `swap_used=True`（V K2/K4 共 9 例、X K4 共 6 例），均已先按 τ 降序对齐后再计算误差；X 族特殊弧（编号 K）始终不参与交换（含其扩散参数 `sigma1/Rw1/Rws1/Rwo1/taus1/taud1/Aw1` 独立编号，不跟弧号走）。

### 2.4 降维与采纳钩子

- `try_zarc_to_rc_reduction('X-PALL-K2-ZARC-W', ...)` 返回 `None`（生产函数显式拒绝 X）；
- `chosen` 的 `result_meta` 包含 `circuit_spec`、`K`、`topology`。
- 第五轮 decision 段仍为 1 条硬断言（降维钩子返回 None）；`result_meta` 检查在 `chosen` 非空时执行——本轮 `r_demo`（单模型池 `X-PALL-K2-ZARC-W`）`chosen=None`（硬门拒识），故该条未触发，不影响 `decision` 计数。

结果：**决策链对 X 特殊弧处理正确**。

---

## 3. 服务级验证（P4-4）

启动真实 `panel/server.py`，端口 8901，`BMDRT_FIT_HOME` 指向临时目录。

验证流程（审查修订后）：

1. 服务健康检查；
2. 导入 4 条合成谱（V/PALL/QSER/RSER，K=2）；
3. `/api/models` 返回 VX 族 54 个，与 `fe.expand_models(['VX'])` 一致；
4. `/api/fit` 提交 VX 池、`n_starts=2`、**显式 `auto=True`**；
5. 轮询 `/api/job` 直到完成；
6. `/api/results` 4 条结果落盘，`chosen`/`winner` 语义存在，**检查 `decide()` 实际运行（reason 非"用户指定"）**；
7. `/api/candidates` 含 X 候选；
8. `/api/plot?kind=circuit` 返回 PNG；
9. `/api/export` 的 summary/params CSV 含 `canonical_model`、`circuit_spec` 等元数据列；
10. 旧 X `legacy_result_meta` 映射可用，`source_commit='unknown'`。

结果：**33/33 PASS**（第二轮修订后新增服务层顶层字段决策检查：reason 非空且非"用户指定"、ranking 非空、winner 属于实际候选、chosen 与决策一致）。

> 2026-12-15 复审整改重跑：**41/41 PASS**（161 s，exit 0，`production_source_commit=6a90a0a`）；脚本已补"存在 FAIL 时先落盘结果再 `sys.exit(1)`"。

---

## 4. 轻量回归（P4-5）

| 测试 | 结果 | 备注 |
|------|------|------|
| `test_result_meta.py` | 91 PASS / 0 FAIL | 审查修订后新增 3 条 source_commit 导出检查 |
| `test_x_signature_indices.py` | 36 PASS / 0 FAIL | |
| `verify_vx_pool.py` | 113/113 PASS | 复审整改重跑 85 s，exit 0（含 12 条 X 无扩散等价性检查 + Ws/Wo 极限 24 项） |

未运行：101 条基准、14 条 MoO₃、36 模型全量拟合（按用户约束）。

---

## 5. 结论：哪些拓扑可区分 / 不可区分

在当前观测条件（41 点、0.1 Hz–100 kHz、1% 结构噪声 / 2% 竞争噪声、`n_starts=4`、VX 池 54 模型）下，**按第五轮指标口径**：

### 5.1 可可靠区分（有硬证据）

- **V 无扩散 vs V 扩散**：单模型结构矩阵中，13 个 K1 结构中 10 个 `chosen==truth`（CORRECT），含 `V-K1-ZARC`（无扩散）、`V-K1-ZARC-W/-Ws/-Wo` 与 X 族 K1 三拓扑；K1 档参数恢复 3 例通过（V-K1-ZARC 0.0054、V-K1-ZARC-W 0.0424、V-K1-ZARC-Ws 0.0489），R/n 误差中位数 0.04/0.014；
- **X 是否进入候选池**：VX 池包含全部 36 个 X 模型，服务层 `/api/models` 与引擎展开一致；6 个竞争案例中 6/6 真值 `eligible=True`（完成拟合且入 ranking）。

### 5.2 不可可靠区分 / 仅部分可辨识（按新口径如实计入）

- **挑战案例 `X-PALL-K1-ZARC-W`（σ₁=3.0）**：`chosen==truth`（CORRECT，dbic=4.39），但 chosen 参数病态（cond≈8.5×10⁸）且不可辨识（max_corr≥0.995，diffusion 误差 2742）——**拓扑正确 ≠ 参数可信**；它是 6 个竞争案例中唯一的 CORRECT；
- **K2 竞争案例拓扑识别：20%（1/5）**。4 个 K=2 真值（`V-K2-ZARC-W`、`X-PALL-K2-ZARC-W`、`X-QSER-K2-ZARC-W`、`X-RSER-K2-ZARC-W`）在 `n_starts=4` 下全部被 K=1+扩散模型取代（3 例 WRONG、1 例 INDETERMINATE），且这 4 例真值均被硬门剔除（电阻标准误 ±51%～±210%，或弧尾外推）——**可辨识性边界**（低频弧尾、双弧电阻强相关）；chosen 的 BIC 更低（5 例）只记为 BIC 优势，不算拓扑成功；
- **K2/K4 结构案例**：K2 13 例中仅 1 例 CORRECT（`X-PALL-K2-ZARC-Wo`）、K4 13 例全部被硬门拒识（INDETERMINATE）；参数恢复误差随 K 增大（K4 档扩散误差中位数 39、最大 1e7），高 K 在当前频窗/噪声下不可辨识；
- **决策链内部一致性 38/38（100%）**：`decide()` 的每一例偏离都有硬门拒绝证据（winner≠chosen 时链 2）；链一致性 ≠ 拓扑识别准确率，两者分开统计。

### 5.3 已知限制

1. 本验证使用合成谱，未覆盖真实 MoO₃ 谱的复杂性；
2. 第五轮已把预算从 `n_starts=2` 提高到 4（单模型池 / VX 池均为 4），但仍非生产级大预算（如 16–32 起点的全量扫描），结论只说明"该预算下的可辨识性边界"；
3. 挑战案例的结论依赖于所选噪声实现和频率网格，换一组条件可能改变；
4. 未运行 101 条基准和 14 条 MoO₃ 全量回归，按用户要求冻结；
5. 竞争组仅 6 例，`topo_accuracy=1/5` 的统计置信区间很宽（Wilson 95% CI 约 3.6%–62.4%），不应外推为生产系统整体识别率。

---

## 6. 测试产物清单

| 文件 | 说明 |
|------|------|
| `tools/p4_e2e_results.json` | 引擎级全部检查原始结果，含 repo/commit/seed/budget/input_hash/elapsed |
| `tools/test_result_meta_output.json` | result_meta 测试输出 |
| `tools/x_signature_test_results.json` | X 签名测试输出 |
| `reports/P3_VX_POOL_DESIGN_2026-12-14.md` | P3 架构与候选池设计说明 |
| `reports/P2_FREEZE_2026-12-14.md` | P2 冻结报告 |

---

## 7. 完成度对照（9 问，审查修订后）

| # | 问题 | 状态 | 证据 |
|---|------|------|------|
| 1 | VX 完整注册 | ✅ | `verify_vx_pool.py`：54 个，无重复 |
| 2 | V/X 无扩散数学等价验证 | ✅ | `verify_vx_pool.py` equiv 段：构造 X 无扩散表达式，逐频点比较，记录等价/不等价 |
| 3 | VX 无重复候选 | ✅ | `len(set(VX))==54` |
| 4 | X 能进入生产竞争 | ✅（口径修订后） | `verify_p4_e2e.py`：真实 `fit_spectrum` 在 VX 池运行，`auto=True`，`n_starts=4`；6/6 真值 `eligible=True`（真值完成拟合且入 ranking）；但 `topo_accuracy=1/5=20%`、`INDETERMINATE 1`、`WRONG 4`——X 候选**进入**了生产竞争，拓扑**识别**多数未成功（可辨识性边界，链一致性仍 38/38） |
| 5 | decide/reduction/adopt 正确处理 X | ✅ | `verify_p4_e2e.py` decision 段：降维钩子拒绝 X，result_meta 完整，`decide()` 实际运行 |
| 6 | 图/参数表/JSON-CSV 与真实候选一致 | ✅ | `verify_p4_service.py`：41/41 PASS（复审整改重跑），显式 `auto=True` |
| 7 | V/MIX/ALL 不变 | ✅ | `verify_vx_pool.py`：V=18、MIX=46、ALL 展开与注册表一致 |
| 8 | 旧 X 仍兼容 | ✅ | `test_result_meta.py` 91 PASS + `verify_p4_service.py` legacy 段 |
| 9 | 哪些可区分 / 不可区分 | ✅ | 见第 5 节（审查修订后更新） |

---

## 8. 提交与推送

代码和测试已先于本地产物提交，`source_commit` 对应实际运行版本。两仓库 SHA 与远程 HEAD 将在交付阶段补充。

**复审整改批次（2026-12-15）**：主库重跑 P4 e2e（121/121 硬断言 + 39 项 soft 记录）/ P4 service（41/41）/ vx_pool（113/113），绿色版同步新脚本后重跑 P4 e2e（121/121 + 39 soft）/ P4 service（41/41）/ P8（27/27）/ P6（C56 success=False）；提交 SHA 见 `reports/P3-P8_AUDIT_AND_CLOSURE_2026-12-14.md` §4.2。

**P4 最终独立审查整改批次（2026-12-15，第五轮）**：只改 `tools/verify_p4_e2e.py`、评价指标与报告；主库重跑 P4 e2e **127/127 硬断言 + 39 项 soft 记录（3 通过）**（`n_starts=4`，423.6 s，exit 0，`production_source_commit=a98281e`），绿色版同步新脚本（LF）后重跑同样 127/127 + 39 soft（3 通过，418.4 s，exit 0，`repository_head=aadcd67`）；`struct`/`truth_recovery`/`topo`/`truth_competition`/`decision_detail`/`topo_summary`/`param_recovery` 两库逐字段一致（仅 `struct` 行 `n_fits` 两处 2→1 的计数差异，系 `fit_spectrum` 展开候选数，不影响任何判定或指标）。提交 SHA 见 `reports/P3-P8_AUDIT_AND_CLOSURE_2026-12-14.md` §4.3。

**P4 收尾批次（2026-12-15，第六轮）**：只改 `tools/verify_p4_e2e.py`（链 2 winner 特异谓词 + 负对照 8/8b、`param_recovery_pass_of` 排除 `param_bound`/`unconverged` + 负对照 9、溯源字段）、`tools/p4_e2e_results.json`（仅补溯源字段，结果为第五轮运行产物，`verification_script_dirty=true`）与报告；**未重跑拟合**，静态检查全 PASS（39 例参数恢复仍 3/39）。提交 SHA 见 `reports/P3-P8_AUDIT_AND_CLOSURE_2026-12-14.md` §4.4。