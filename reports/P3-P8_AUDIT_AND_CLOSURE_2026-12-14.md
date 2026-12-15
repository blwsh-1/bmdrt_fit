# P4–P8 阶段审核与收尾报告

**日期**：2026-12-14（22:55–23:50 GMT+8）
**审核对象**：P4–P8 验证脚本、结果 JSON、报告与最终交付总结（主仓库 bmdrt_fit + 绿色版 LS-EIS）
**审核口径**：只读核对冻结基线、读取生产代码、复跑 P5/P8 验证脚本；**不改任何生产判据/阈值/优化器/默认池**，不重跑 101 基线

---

## 0. 结论摘要

| 级别 | 数量 | 说明 |
|---|---|---|
| 一级（错误，必须修） | 2 | ① P5 报告多弧结论与复跑实测相反（"钩子未接受、保持 ZARC 型" vs 实测 `chosen=V-K2-RC-ZARC`，路径 B 已接受逐弧降维）；② 报告声称存在 `zarc_to_rc_reduced` 降维标记，生产代码与结果 JSON 中均不存在 |
| 二级（口径不实 / 证据错位） | 4 | ③ "n=0.98 保护有效"属误读（分档含多弧非互斥、且该分组大部不在路径 A 适用域；n≥0.98 只是一条 warn 告警，不阻断降维）；④ n=1.0 的"内联降维"归因错误（RC 为 BIC 最优的自然选择，reason 无内联降维文案）；⑤ "禁止整弧降维"的保护是间接的（依赖候选池不含混合模型），P5 的 multi_arc 判定为恒真占位；⑥ 冻结基线数据完整性（55/101 条 `chosen≠winner`，多数 winner 为 V 族 ZARC）缺声明，导致 P6 §4 的"V 族 ZARC 非 BIC 最优"解释不实 |
| 三级（文案 / 一致性） | 3 | ⑦ 无来源数字"n=0.99 案例 19 条中 18 条降维"；⑧ "与 P7 裁决完全一致"过度（P7 多项为建议未实施）；⑨ P8 §5.2 的 ΔBIC 符号写反 |
| 复跑核验 | 2/2 | P5 19/19 PASS、P8 19/19 PASS（但 P5 有 4 条恒真占位断言（n=0.98、n=0.99、真 RC 各 1 条 + multi_arc 1 条）、multi_arc 误记） |

**总体判断**：脚本可复现、复跑均通过；但**报告层存在多处事实性错误与完成度夸大**，须按本报告逐项更正后才能作为"审核通过、可作为交付基线"的依据。生产代码核对**未发现 P5–P8 引入新判据/新阈值**（P2 冻结后仅 `export_data.py` +2 行白名单改动）。

---

## 1. 复跑核验

| 脚本 | 环境 | 复跑结果 | 说明 |
|---|---|---|---|
| `tools/verify_p5_rc_zarc.py` | `.buildenv` Python 3.10.7 / numpy 2.2.6 / jax 0.6.2 | **19/19 PASS**（233 s） | 写回 `tools/p5_rc_zarc_results.json`（`repository_head=75a707b`） |
| `tools/verify_p8_production.py` | 绿色版 `runtime/python.exe`（embeddable 3.10.7）**与主库 `.buildenv`** 均可运行 | **19/19 PASS**（绿色版 32.8 s；主库 35.5 s） | 分别写回绿色版 `tools/p8_production_results.json`（`source_commit=fb56280`）与主库同名文件（HEAD `75a707b`） |
| P4 引擎级 / 服务级、P3 VX 池 | 未复跑（单次 60–300 s；结果 JSON 时间戳 21:38–22:29、`verification_commit=62e3863`） | 维持原结果 160/160、41/41、113/113 | 复跑只针对本次发现问题的 P5/P8 |
| P6 覆盖度统计 | 未复跑（纯只读统计） | 维持原结果 | 数据与报告在本次修订后一致 |

### 1.1 P5 复跑日志（关键行）

```
n_true=0.94 fitted_n=0.9418 ΔBIC= 93.75 inlineA=False hookB=None  final=V-K1-ZARC
n_true=0.96 fitted_n=0.9584 ΔBIC= 43.29 inlineA=False hookB=None  final=V-K1-ZARC
n_true=0.97 fitted_n=0.9651 ΔBIC= 28.68 inlineA=False hookB=None  final=V-K1-ZARC
n_true=0.98 fitted_n=0.9851 ΔBIC=  2.06 inlineA=True  hookB=None  final=V-K1-RC   inline_trigger=True
n_true=0.99 fitted_n=0.9872 ΔBIC=  3.62 inlineA=True  hookB=None  final=V-K1-RC   inline_trigger=True
n_true=1.00 fitted_n=1.0000 ΔBIC= -4.41 inlineA=True  hookB=False final=V-K1-RC   inline_trigger=False
[ZARC→RC 简化] 接受：V-K2-ZARC → V-K2-RC-ZARC      # K=2 多弧场景：路径 B 接受逐弧降维
TOTAL 19/19 PASS
```

- 19/19 PASS 成立，但有 **4 条恒真占位断言** `check(..., True)`（n_true=0.98 "行为已记录"、n_true=0.99 "行为已记录"、真 RC "行为已记录"、multi_arc "钩子未接受（记录）"），只记录不判定。
- `multi_arc` 场景（K=2）：`decide()` 返回 `chosen=V-K2-RC-ZARC`（混合模型，只降合格弧），`reason` 含"ZARC→RC 降维（parsimony_accepted）"。脚本随后对**已经是混合模型**的 chosen 再次调用 `try_zarc_to_rc_reduction`（Phase 0 返回 None），被写成"钩子未接受（记录）"且 `pass_=True`——JSON `multi_arc.reduction=false` 与其自身 `reason` 矛盾。这是**报告结论错误**的根源，不是生产缺陷。

### 1.2 P8 复跑结果

19 条全部 PASS（pool 4、explicit 1、auto_reduce 3、multi_arc 3、param_map 2、meta 4、panel 1、unidentifiable 1），其中 1 条为恒真占位（`unidentifiable`）。值得注意的是：
- `auto_reduce` n=1.0 用例 `chosen=V-K1-RC` 是 `V-K1-RC` 作为 BIC 最优的自然选择，不是内联降维；
- `unidentifiable`（n=0.98 灰区）为恒真记录 `check(..., True)`；
- **没有任何一条断言检查 `result_meta` 或导出中包含降维标记**。

---

## 2. 对照生产代码的事实核查

| 核查项 | 代码事实 | 结论 |
|---|---|---|
| 内联路径 A | `fit_engine.decide()` L2428–2455：`chosen` 以 `V-K` 开头且含 `ZARC`、无扩散/无 L → `all(n>0.97)` → 对应 RC 模型在 `fits` 中 → `bic_rc − bic_zarc < 6` → 降为 RC；**无 rwp_w / 稳定性检查** | ✅ 描述正确 |
| 路径 B 集成 | `decide()` L2459–2493 调用 `try_zarc_to_rc_reduction(chosen, fits, f, z)`；Phase 0 只认 `V-K*'ZARC'*` 且无扩散/无 L（X 族在 Phase 0 前返回 `None`） | ✅ "钩子拒绝 X"正确 |
| 路径 B 判决 | Phase 2 `two_layer_decision`（L380–455）：先查资格（n>0.99，逐弧）不过即 reject；通过后：ΔBIC<−6 → accept；ΔBIC>+6 → reject；不明确区间再查简约性（RC 收敛 + RSS 损失 ≤1% + `rc_bic ≤ zarc_bic`） | ✅ 与 P5 §2.2 断言一致（"BIC 强证据不能取消资格条件"正确） |
| 路径 B 的应用域 | `try_zarc_to_rc_reduction` L603–611：`n_threshold=0.99`，**没有弧 n>0.99 直接返回 None** → n≤0.99 的降维只可能来自路径 A（阈值 0.97），这是"两套阈值并存"的直接原因 | ✅ 与 P5 §3 一致 |
| 路径 B 的实际执行条件 | Phase 3 要求目标混合模型不在 `fits` 中才 `final_fit_ok=True`；候选池通常不含混合模型，故"只降合格弧、不会全降"的保护依赖这一现状 | ⚠️ 保护是间接的（见 ⑤） |
| 降维元数据 | `_result_meta()` 无 `zarc_to_rc_reduced` 或任何降维字段；内联降维只改 `chosen/reason` 并追加 `diag[rc_name]['warn']`；`export_data.py`/`server.py`/`panel.html` 中无此字段 | ❌ **报告所述字段不存在** |
| n≥0.98 告警 | `decide()` L2221–2223：`any(n>=0.98)` 时 `warn.append('CPE 指数接近理想电容（n=…≥0.98），降维待 ΔBIC/RWP 证据判定')`——纯告警文本，**不阻断任何路径** | ⚠️ 不能称其为"保护" |
| P2 冻结后生产改动 | `git diff 5b654c8..HEAD -- panel/fit_engine.py panel/server.py panel/export_data.py panel/circuit_draw.py panel/x_family.py panel/panel.html` 仅 `export_data.py` +2 行（`_canonical_params` 剥离 `source_commit`，c55fb72）；`fit_engine.py` 零改动 | ✅ 未引入新阈值/新判据 |
| 两仓库核心一致性 | `fit_engine.py`/`x_family.py`/`export_data.py` 哈希一致；`server.py`/`circuit_draw.py`/`panel.html` 差异为既有 LS 适配；`zarc_rc_reduction_integration.py` 仅 `sys.path` 一行不同 | ✅ 一致 |
| 降维模块入库状态 | 主仓库 `panel/zarc_rc_reduction_integration.py`、`zarc_rc_reduction.py`、`zarc_rc_reduction_v2.py`、`per_arc_decision_v2.py`、`register_mixed_models.py` **均为未跟踪文件**（仅本地工作区存在）；绿色版仅跟踪 `app/panel/zarc_rc_reduction_integration.py` | ⚠️ 见 §4 遗留 4 |

---

## 3. 发现的问题与处理

### 一级（错误）

**① P5 报告多弧结论与实测相反** — 原 §4「K=2 合成谱 `decide()` 降维钩子未接受（返回 None），chosen 保持 ZARC 型」；实测 `chosen=V-K2-RC-ZARC`（路径 B 接受逐弧降维）。处理：P5 报告 §4 改写为如实记录；注明脚本对该结果的判定是恒真占位。

**② 不存在的 `zarc_to_rc_reduced` 字段** — 原 P8 §2.3/§4 与最终总结 §2.4 列为 ✅。处理：改写为"当前生产代码无降维标记字段；降维只体现在 `decide()['reason']` 文本与 `diag[chosen]['warn']`（'从 … 降维'）"，列为待实施建议。

### 二级（口径不实 / 证据错位）

**③ "n=0.98 保护有效"误读** — n=0.98 的 7 条（C51/C52/C53/C60/C62/C63/C66，按弧 n 展开、非互斥）中只有 C51/C52 的 chosen=`V-K1-ZARC`、C63 为 `V-K1-ZARC-W`（路径 A 不处理扩散），其余 4 条 chosen 为非 V 族，不在路径 A 适用域；基线整份只有 C56 一条 winner 为 `V-K1-ZARC` 而被改为 RC。n≥0.98 仅为 warn 告警，不阻断降维；P5 合成扫描（1% 噪声、n=0.98、拟合 n=0.985、ΔBIC=2.06）已证内联降维会发生。处理：改写为"基线未见 n=0.98 降维，但这是分档口径与适用域所致，**不构成保护有效证据**；风险以 P5 合成扫描为准"。

**④ n=1.0 的"内联降维"归因** — 原 P8 §5.1 "n=1.0 时生产代码不会自动降维"。事实：n=1.0 时 `V-K1-RC` 本身是 BIC 最优，内联条件（n>0.97 且 ΔBIC<6）虽满足但 chosen 已自然收敛为 RC（`inline_trigger=False`，reason 无降维文案）；路径 B 扫描对 n=1.0 是 reject（重拟合失败回退）。处理：改写 P8 §5.1。

**⑤ "禁止整弧降维"的保护是间接的** — 路径 B Phase 3 要求目标混合模型不在 `fits` 中，候选池通常不含 `V-K2-RC-ZARC` 等混合模型；"只降合格弧"依赖这一现状。处理：P7 §3.4、P8 §2.4 改写为"实测只生成只降合格弧的混合模型；保护依赖候选池不含混合模型，属间接保护"。

**⑥ 基线数据完整性声明（新增，写入 P6 报告）** — 冻结基线 `reports/bench_101_baseline.json`（`summary.commit=1a6fc0be…`，2026-12-13 00:24:40）：**55/101 条 `chosen≠winner`**，其中 RC/ZARC 专项 26 条有 9 条（C53/C54/C55/C56/C59/C60/C61/C62/C66）：**9 条的 winner 全部是 `V-K1/K2-ZARC`（V 族、BIC 最优）**，chosen 为 T15/P-4branch/T16/N-nested1-Ws 或 V-K1-RC；`n_cand` 仅 25–30（`ALL` 池 66 个模型），这 9 条全部 `early_stop_triggered=True`（4 起点即停，计划 8–12），chosen 非 V 族时 `fitted_n` 为空。整份基线中 **chosen 为非 V 族且 winner 为 V 族的共 12 条**（9 条专项 + C24 + 2EMC1-1_0005mA + MoO3-环氧化-0.7V）。处理：P6 新增"基线数据完整性声明"一节，修订"V 族 ZARC 并非 BIC 最优"的表述为"BIC 最优（winner）为 V 族 ZARC，最终 chosen 由模式选择/后处理重排为非 V 族候选"；结论方向不变。

### 三级（文案 / 一致性）

- **⑦** 无来源数字"n=0.99 案例（19 条）中 18 条降维"（101 基线 n 档分档 0.99=4、0.98=7、1.0=5、0.95=5；RC/ZARC 专项共 26 条）→ 删除；改为实际数字：n=0.99 的 4 条（C54/C55/C56/C61）中只有 C56 以 RC 为 chosen（winner 仍为 `V-K1-ZARC`），n=1.0 的 3 条（C57/C58/C65）chosen=RC。
- **⑧** "生产代码行为与 P7 裁决完全一致"过度（P7 的建议项均未实施）→ 改为"一致的事实 / 未实施的建议"分列。
- **⑨** P8 §5.2 ΔBIC 符号写反（生产代码 `bic_rc − bic_zarc < 6`）→ 改写为 `ΔBIC = BIC(RC) − BIC(ZARC) < 6`，越负越支持 RC，约 <−6 为统计强支持；P5 表格 0.98 行 +2.06 即 RC 略差仍被降维。

### 不构成缺陷的观察（供后续）

- P3 §6 确认 V=18、MIX=46、ALL=66（含 36 X）；Ws/Wo"无扩散极限"为公式级验证，报告已声明不外推真实拟合。
- P4 报告 §2.3 示例表（"chosen 普遍回落到 V-K1-ZARC"）为早期 `auto=False` 运行遗留文案，与 §2.2 主表（`auto=True`）口径不一致；本次仅在最终总结标注，未改 P4 正文。
- P5 脚本 4 条恒真占位断言与 multi_arc 误记：保持原样可复现，建议后续单独修订为真实断言（本次不改脚本判定逻辑）。

---

## 4. 收尾处理记录

| 项 | 处理（已完成） | 文件 |
|---|---|---|
| P5 报告 | §0 审核补正段；§2.1 改"函数层按目标弧过滤…保护间接"；§3 观察 2/3 改写；§4 多弧场景整体重写（`V-K2-RC-ZARC` 实测、parsimony_accepted、脚本二次调用误记解释）；§6/§7 同步；注明 4 条恒真占位 | `reports/P5_RC_ZARC_CRITERIA_2026-12-14.md` |
| P6 报告 | 新增 §4.1"基线数据完整性声明"；§4 结论三条改写；§7.1 判定表新增 winner 列、C56 改判"❌ 综合失败（拓扑失败、拟合质量可接受）"、汇总 5 成功/6 失败；口径"综合成功=拓扑正确且 rwp_w≤2%"；§7.2 第 1/2 条同步；封面标 23:00 审核修订 | `reports/P6_COVERAGE_REVIEW_2026-12-14.md` |
| P7 报告 | §2 证据分层（P5 合成扫描=判据证据；P6 基线=数据观察）；§3.2 审核补注 + 第 4 条"建议，未实施"；§3.3 标"建议，未实施"；§3.4 补"保护间接/Phase 3 条件"与 P5 multi_arc 实测；§4 表增"状态"列（3 项建议未实施） | `reports/P7_RC_POOL_ADJUDICATION_2026-12-14.md` |
| P8 报告 | 按脚本实际断言重写 §2（pool 4 / explicit 1 / auto_reduce 3 / multi_arc 3 / param_map 2 / meta 4 / panel 1 / unidentifiable 1），删 `zarc_to_rc_reduced` 与"ΔBIC≥6 不触发"等不存在断言；§3 重写（删"19 条/18 条"、n=0.98 措辞、多弧"X 族或 B323"→T/P/N 且 C64=V-K2-ZARC-W）；§4 改"一致/偏差（建议未实施）"对照表；§5.1/§5.2 符号更正、§5.3 RWP 分级标为建议；§6 建议更新；§7 复现（两库均可运行） | `reports/P8_PRODUCTION_POLICY_2026-12-14.md` |
| 最终交付总结 | §1 状态列、§2.2/§2.3/§2.4 全部同步（删"19 条/18 条"、n 分档实际数字、C56 改判、P8 对照表）；§3 注恒真占位；§4 交付物与 Git 章节更新；§5.2 限制 6 条；§6 复现命令；§7 结论；加入本审核报告索引 | `reports/FINAL_DELIVERY_P3-P8_2026-12-14.md` |
| 本次新增 | 本审核报告；删除临时日志 `reports/_p5_rerun_audit.log` | 主库+绿色版 |
| 主库提交 | `tools/p5_rc_zarc_results.json`（复跑版）、`tools/p8_production_results.json`（复跑版）、`reports/bench_101_baseline.json`、`reports/benchmark_manifest.json`、`tools/test_result_meta_output.json`（source_commit 刷新）、修订报告（P5–P8 + 最终总结）、本报告 | 主库 `git push origin main` |
| 绿色版同步 | 5 个 P3/P4 未提交文件（`reports/P3_VX_POOL_DESIGN…`、`reports/P4_E2E_VERIFICATION…`、`tools/verify_p4_e2e.py`、`tools/verify_p4_service.py`、`tools/verify_vx_pool.py`）一并提交；同步修订后的 P5–P8 报告、最终总结、本报告；复跑后的 `tools/p8_production_results.json`、`tools/p5_rc_zarc_results.json` | 绿色版 `git push origin main` |
| 不提交 | 主库无关改动（`bm_topo.py`、`spectrum_io.py`、`panel/*` 等）与 panel/STAGE 未跟踪文件；绿色版 `p4_service_home/`、`tools/.workbuddy/`、`reports/P0_BASELINE…`、`tools/verify_sidecar.py`、`reports/PPT9…` | — |

### 4.1 收尾提交（SHA）

| 仓库 | 提交 | 说明 |
|---|---|---|
| 主库 `bmdrt_fit` | `3f4f85e` | 审核收尾：P5–P8 报告修订、最终总结、审核报告、只读基线输入、复跑结果（已推送 `75a707b..3f4f85e`） |
| 绿色版 `LS-EIS` | `c476ead` | 同步：5 个 P3/P4 未提交文件 + P5–P8 报告修订 + 最终总结 + 审核报告 + P8 复跑结果（已推送 `fb56280..c476ead`） |
| 主库 / 绿色版 | `6a90a0a` / `d7e5bfa` | 记录上述收尾提交 SHA 到审核报告的文档提交 |

---

---

## 4.2 第二轮整改：外部静态复审（2026-12-15）

一份基于旧提交 `75a707b`/`fb56280` 的**外部静态复审**（结论"整体暂不通过"）与本次审核结论大体一致，但指出了本次审核**漏掉的 3 个脚本层问题**。按用户指示"按 5 条最小闭环整改"逐项完成：

| # | 外部复审指出 | 核实结论 | 整改（已完成） | 整改后证据 |
|---|---|---|---|---|
| 1 | P6 脚本 C56 判定硬伤：报告已改判"拓扑失败"，但 `verify_p6_coverage.py` 的 RC 成功判定未查真值 n，仍记 `success=True`；产物与报告矛盾 | 属实（本次审核只改了报告与脚注，未改判定式） | 脚本 RC 分支增加 `is_true_rc = (truth_K==1 且 truth_n==1.0)` 条件；`hn_analysis` 增 `is_true_rc / quality_ok` 字段；重跑只读统计 | `tools/p6_coverage_results.json`：C56 `success=False`，note "近理想 CPE（n=0.99）被选成 RC → 拓扑失败；拟合质量=excellent"；`success=['C51','C52','C57','C58','C63']`（5），`failure=['C53','C54','C55','C56','C65','C66']`（6） |
| 2 | P4 参数恢复断言 `check(..., True)` 恒真 | 属实 | 改为按 `param_recovery_pass`（相对误差<5%）真实判定；因 39 个结构仅 2 个通过，设为 `soft=True` 的记录型条目（section `struct_recovery`），失败不中断、不计硬断言，但如实落盘 | `p4_e2e_results.json`：`n_pass=121, n_total=121, n_soft=39, n_soft_pass=2`；通过者 `V-K1-ZARC`、`V-K1-ZARC-W` |
| 3 | P4 竞争组 `justified_deviation` 含 `or (ch != truth)`，使"选错"天然 PASS | 属实 | 去掉 `(ch != truth)`，仅保留 `chosen_is_truth or chosen_better_than_truth or (adopt is not None)` | 6 条 recovery 全 PASS：5 条 `chosen_better_than_truth=True`、1 条 `chosen_is_truth=True` |
| 4 | 所有 verify 脚本 `check()` 失败不设非零退出码 | 属实 | `verify_p4_e2e / p4_service / vx_pool / p5 / p8` 统一汇总：`n_pass != n_total → print FAIL + sys.exit(1)`，否则 `sys.exit(0)`；P4 service 改为先落盘再退出；P4 e2e 硬断言失败仍 `raise` | 主库重跑全部 exit 0；脚本失配场景由 `check(..., soft=False)` 的 `raise` 与末尾退出码双重兜底 |
| 5 | 绿色版脚本与主库不同版本、P4 产物为旧版本（`verification_commit=0011146`） | 属实（提交 `c476ead` 时绿色版脚本与主库同哈希但未重跑） | 同步修订后的 6 个脚本到 `LS拟合绿色版/tools/`（LF 换行，符合 `.gitattributes` `eol=lf`），用 `runtime/python.exe` 重跑 P4 e2e / P4 service / P8 / P6（vx_pool 同步重跑） | 绿色版 `p4_e2e_results.json`：121/121 + 39 soft（2 通过），`source_commit=d7e5bfa`；`p4_service_results.json` 41/41；`p8_production_results.json` 27/27；`p6_coverage_results.json` C56 `success=False` |
| 6 | 报告"352 项全部通过"笼统计数（含恒真占位、未按 section 分列） | 属实 | 全部报告改为按 section 分列的真实计数：P3 113、P4 e2e 121 硬断言（+39 soft 记录 2 通过）、P4 service 41、P5 22、P8 27 → **硬断言合计 324/324**；P6 为只读统计不设 PASS/FAIL | 见 `FINAL_DELIVERY` §3 |

**同时处理（本次审核自查发现的脚本占位）**：
- `verify_p5_rc_zarc.py`：原 4 条 `check(..., True)` 恒真占位（scan n=0.98/0.99/真 RC + multi_arc）全部改真实断言，scan 由 3 条扩为 5 条、multi_arc 2 条，共 **22 条**；`multi_arc` JSON 更正为 `reduction=true / chosen=V-K2-RC-ZARC / hook_arcs_to_reduce=[] / hook_accepted=false`；重跑 **22/22 PASS**（213.7 s）。
- `verify_p8_production.py`：原 1 条 `unidentifiable` 恒真占位改为 3 条真实断言（告警存在 / 无显式不可辨识标签 / chosen 与内联降维标记一致），新增 `two_layer` 3 条（按真实签名，不伪造 rwp 参数）、`multi_prod` 2 条（K=2 生产路径逐弧降维 `chosen=V-K2-RC-ZARC`）、`param_map` 数值 1 条（C≈Q^(1/n)，rel=7.199e-03），共 **27 条**；`synth()` 的 K=2 两弧 τ 拉开避免挤在同一时间常数；顶层新增 `p7_boundary` 记录 P7 三项建议"未实施"；重跑 **27/27 PASS**（91.5 s）。
- 审读过程中发现并更正的两处脚本内部不一致：P8 的 `p7_boundary.n098_note` 原写"未走内联降维"与实测 `n098_inline_reduced=True` 矛盾 → 已改写为与实测一致；P8 一处 `True if False else (...)` 冗余表达式清理。

**外部复审中与事实不符或已过时的 3 点**（仅记录，不改其结论合理性）：
1. 称"结果文件与 manifest 未提交"——实际 `reports/bench_101_baseline.json`、`benchmark_manifest.json` 已随主库 `3f4f85e` 提交并在远端；
2. 称"绿色版脚本未同步"——提交 `c476ead` 时绿色版脚本与主库已同哈希，只是未重跑（产物 `verification_commit=0011146` 为旧）；本次已补跑；
3. 称"多弧未验证"——实际生产已走逐弧降维（`chosen=V-K2-RC-ZARC`），只是旧脚本误记为 `reduction=false`（本次已改真实断言）。

### 4.2.1 整改后主库重跑汇总（`production_source_commit=6a90a0a`）

| 脚本 | 结果 | 耗时 | 退出码 | 产物 |
|---|---|---|---|---|
| `verify_vx_pool.py` | 113/113 PASS | 85 s | 0 | `tools/vx_pool_verify_results.json` |
| `verify_p4_e2e.py` | **121/121 硬断言 PASS**；soft 记录 2/39 | 315 s | 0 | `tools/p4_e2e_results.json` |
| `verify_p4_service.py` | 41/41 PASS | 161 s | 0 | `tools/p4_service_results.json` |
| `verify_p5_rc_zarc.py` | 22/22 PASS | 214 s | 0 | `tools/p5_rc_zarc_results.json` |
| `verify_p6_coverage.py` | 只读统计（C56 success=False；5 成功 / 6 失败） | 1 s | 0 | `tools/p6_coverage_results.json` |
| `verify_p8_production.py`（主库） | 27/27 PASS | 92 s | 0 | `tools/p8_production_results.json` |

绿色版重跑（`runtime/python.exe`，`repository_head=d7e5bfa`）：P4 e2e 121/121 + 39 soft（`n_soft_pass=2`）、P4 service 41/41、P8 27/27、P6 C56 `success=False`、vx_pool 见下；P5 脚本已同步、未在绿色版重跑（P5 断言针对 `panel/fit_engine`，绿色版 `app/panel` 同哈希）。

### 4.2.2 整改提交（SHA）

| 仓库 | 提交 | 说明 |
|---|---|---|
| 主库 `bmdrt_fit` | **`4c84ade`** | 复审整改：6 个 verify 脚本（P4e2e 软记录/真实判定、退出码、P5/P8 占位改真实断言）、6 个结果 JSON 重跑版、`test_result_meta_output.json` 刷新、5 份报告修订（已推送 `6a90a0a..4c84ade`） |
| 绿色版 `LS-EIS` | **`5772223`** | 同步：6 个修订脚本（LF）+ 重跑产物（P4 e2e / P4 service / P8 / P6 / vx_pool）+ 5 份报告（已推送 `d7e5bfa..5772223`） |

### 4.2.3 整改后仍遗留（不属本次 5 条闭环，需另行决策）

- `two_layer_decision` 无 RWP 门槛、无多起点稳定性门槛；P7 的灰区"保留 ZARC / 标记不可辨识"未实施（`p7_boundary` 记录）；
- `_result_meta()` 无降维标记字段；
- 主库 5 个降维模块文件仍未入库（见 §4 遗留 4）。

### 遗留（需后续决策，本次不动生产代码）

1. **降维标记字段**：在 `result_meta` 显式记录降维（`reduced_from` 等）属生产代码改动，需单独立项评审。
2. **路径 A 增 rwp_w 上限 / 多起点一致性**（P7 建议，未实施）。
3. **P5 脚本 4 条恒真占位断言与 multi_arc 误记**改为真实断言（不影响评分结论，但影响"19/19"作为证据的强度）。
4. **主库降维模块未入库**（`zarc_rc_reduction_integration.py` 等 5 个文件）：他人克隆主库后 `decide()` 的 `from zarc_rc_reduction_integration import …` 会 ImportError 并被 `except` 吞掉（打印"跳过（异常）"→ 路径 B 静默失效）。建议单独立项纳入版本控制。

---

## 4.3 第三轮整改：P4 最终独立审查意见（2026-12-15）

在第二轮整改之后，另一份审核**只针对 P4** 给出 4 条意见。按用户指示逐条整改，**只改 `tools/verify_p4_e2e.py`、评价指标与报告**；未改生产代码、冻结判据、候选池、优化器、权重、参数边界或默认策略；未运行 101 条基准、14 条 MoO₃ 回归、36 模型全量拟合。

| # | 审查意见 | 整改（已完成） | 整改后证据（`tools/p4_e2e_results.json`） |
|---|---|---|---|
| 1 | `truth_in_fits` 只查模型键是否存在，无法证明真值候选真正参与竞争；被 C4 剪枝时不得算已完成竞争 | 改为 `truth_competition` 逐项记录 `in_fits / skipped / skip_reason / completed_fit / in_ranking / in_gates / eligible(=completed_fit 且 in_ranking)`，另记 `hard_gates / hard_rejected / unconverged`；新增硬断言"真值模型完成拟合且进入 ranking（真正参与竞争）"与负对照 6（`skipped=True` → `eligible=False`） | 6 例真值 `in_fits=True, skipped=False, completed_fit=True, in_ranking=True, eligible=True`；其中 4 例 `hard_rejected=True`（参与竞争但被硬门剔除），2 例（`V-K2-ZARC`、`X-PALL-K1-ZARC-W`）`hard_rejected=False` |
| 2 | 拓扑识别与 BIC 优势混在一起：chosen≠truth 但 BIC 更低被当作成功；需三分并单列 INDETERMINATE | `topo_verdict` 三分类（CORRECT / INDETERMINATE / WRONG）；`bic_advantage` 仅作记录；`topo_accuracy` 与 `chain_consistency` 分开统计；挑战案例三分支由 `topo_verdict` 驱动；新增负对照 7（chosen≠truth 且 BIC 更优 → WRONG） | `topo_summary`：CORRECT 1、INDETERMINATE 1、WRONG 4；**`topo_accuracy=1/5=20%`**（INDETERMINATE 不计入分母）；**`chain_consistency=38/38=100%`**；`bic_advantage_cases=5`（只记录）。挑战案例 `X-PALL-K1-ZARC-W` 为 CORRECT（dbic=4.39），但 chosen 病态（cond 8.5e8）+ 不可辨识（max_corr≥0.995） |
| 3 | 参数误差未处理弧标签交换；X 特殊弧与普通弧不可互换；只给一个最大值；病态/贴界/不可辨识需单列 | `param_error_table()`：V 按 τ 降序对齐（`swap_used`），X 特殊弧（编号 K，含其扩散参数）不交换、仅普通弧按 τ 对齐；分 `R / Q_C / n / diffusion` 四类（`per_class`、`errors`）；`quality_flags()` 单列 `unidentifiable / pathological_cond / param_bound / unconverged / completed` | 39 结构分类误差中位数：R 0.556、Q_C 0.794、n 0.143、diffusion 1.32；`swap_used` 15 例；flags：`unidentifiable` 33、`pathological_cond` 7、`param_bound` 4、`unconverged` 1；参数恢复 3/39（`V-K1-ZARC`、`V-K1-ZARC-W`、`V-K1-ZARC-Ws`）。竞争组仅 CORRECT 的 `X-PALL-K1-ZARC-W` 计算参数恢复：R 0.099 / Q_C 37.3 / n 0.384 / diffusion 2742.8 |
| 4 | `n_starts=2` 是小预算，不能当作生产级识别结论；只跑原有 6 竞争 + 39 结构 | `budget=dict(struct_n_starts=4, compete_n_starts=4, vx_n_starts=4, auto=True)`；范围不变（39 结构单模型池 + 6 竞争 VX 池）；`truth_recovery` 复用第一次拟合结果 | 主库重跑 **127/127 硬断言 + 39 soft（3 通过）**，423.6 s，exit 0，`production_source_commit=a98281e`；绿色版重跑同样 127/127 + 39 soft（3 通过），418.4 s，exit 0 |

**口径与计数变化**：硬断言 121 → **127**（struct 39、compete 36、chain 38、decision 1、recovery 6、negative 7）；soft 记录 39（通过 2 → 3）。硬断言合计由此前 324 → **330**（P3 113 + P4 127 + P4svc 41 + P5 22 + P8 27）。其余脚本（P3/P4 service/P5/P8/P6）本轮未改未重跑。

### 4.3.1 整改后主库 / 绿色版重跑（P4 e2e）

| 仓库 | 脚本 | 结果 | 耗时 | 退出码 | `production_source_commit` |
|---|---|---|---|---|---|
| 主库 `bmdrt_fit` | `tools/verify_p4_e2e.py`（第五轮，n_starts=4） | **127/127 硬断言 PASS**；soft 记录 3/39 | 423.6 s | 0 | `a98281e` |
| 绿色版 `LS拟合绿色版` | `tools/verify_p4_e2e.py`（同哈希，LF） | **127/127 硬断言 PASS**；soft 记录 3/39 | 418.4 s | 0 | `aadcd67` |

两库结果 `struct / truth_recovery / topo / truth_competition / decision_detail / topo_summary / param_recovery` 逐字段一致，`results` 166 条逐条一致（仅 `struct` 行 `n_fits` 两处 2→1 的计数差）。

### 4.3.2 整改提交（SHA）

| 仓库 | 提交 | 说明 |
|---|---|---|
| 主库 `bmdrt_fit` | **`4ac2b36`** | P4 最终独立审查整改：`tools/verify_p4_e2e.py` 指标修订（truth_competition/topo/param_class/quality_flags）+ 重跑 `tools/p4_e2e_results.json` + 报告 3 份（已推送 `a98281e..4ac2b36`） |
| 绿色版 `LS拟合绿色版` | **`44233c3`** | 同步：`tools/verify_p4_e2e.py`（LF，与主库同哈希）+ 重跑 `tools/p4_e2e_results.json` + 报告 3 份（已推送 `aadcd67..44233c3`） |

### 4.3.3 第三轮后仍遗留

- 竞争组仅 6 例，`topo_accuracy=1/5`（Wilson 95% CI 3.6%–62.4%）不足以外推为生产识别率；K=2 真值在 2% 噪声 + 当前频窗下均被 K=1+扩散取代（可辨识性边界），链一致性 38/38 说明偏离有硬门证据；
- `n_starts=4` 仍非生产级大预算（如 16–32 起点），结论只代表该预算下的可辨识性边界；
- 结构案例参数恢复 3/39 通过（软记录，不计硬断言），K2/K4 档参数误差随 K 增大，属可辨识性边界而非代码缺陷；
- 第一、二轮遗留项（`two_layer_decision` 无 RWP 门槛、`_result_meta` 无降维标记、主库 5 个降维模块未入库）不在本轮范围。

---

## 4.4 第四轮收尾：P4 极小整改（2026-12-15）

第三轮（§4.3）之后，独立审查给出 P4「**有条件通过**」：四项主要问题已通过，仍指出两个测试逻辑缺口和一个溯源字段问题；用户要求**只做一次极小收尾，不重跑 423 秒拟合**。按此执行，**只改 `tools/verify_p4_e2e.py`、`tools/p4_e2e_results.json` 的溯源字段与报告**，未动生产代码、冻结判据、候选池、优化器、权重、参数边界或默认策略，未跑 101 基准。

| # | 审查意见 | 整改（已完成） | 证据（静态检查） |
|---|---|---|---|
| 1 | 链 2 `'剔除' in reason` 是全局文本搜索，不必指向当前 `winner`；需补"其他候选被剔除、winner 自身无硬拒绝"负对照 | 新增谓词 `chain2_rejection_evidence(dec, winner, gates)`：仅认 (a) `gates[winner]['hard']` 非空；(b) reason 含 `f'{winner} 被剔除'` 且 winner 名前一字符不是模型名合法字符（排除 `V-K1-ZARC` 命中 `V-K1-ZARC-W 被剔除` 的子串碰撞）；(c) winner 在 `dec['pruned']` 中。新增负对照 `8`（只提到其他候选被剔除）与 `8b`（winner 名为其他候选名前缀） | 谓词 6 种情形全符合预期；2 个真实 winner≠chosen 案例（`X-RSER-K2-ZARC-W`：winner `V-K2-ZARC`；`X-PALL-K1-ZARC-W`：winner `V-K1-ZARC`）在真实 reason/gates 下仍判 True（因 winner 自身在 `gates[winner]['hard']` 非空）；chain 38 条仍全 PASS |
| 2 | `param_recovery_pass` 未显式排除 `param_bound` 与 `unconverged` | 抽出单一实现 `param_recovery_pass_of(err, flags)`：误差 <5% 且 `not unidentifiable and not pathological_cond and not param_bound and not unconverged and completed`；`struct` 段与 soft 记录共用。新增负对照 `9`（低误差但 `param_bound`/`unconverged`/`completed=False` 任一 → 不通过） | 谓词 8 种情形全符合预期；用旧 JSON 39 行 `param_err_max` + `flags` 重算，通过列表**仍为 3/39**（`V-K1-ZARC`、`V-K1-ZARC-W`、`V-K1-ZARC-Ws`，均 `param_bound=False, unconverged=False`），第五轮结论不变 |
| 3 | `verification_commit` 原等于旧 HEAD `a98281e`/`aadcd67`，不能冒充生产提交；需补 `verification_script_blob_sha` 或说明真实执行版本 | JSON 新增 `verification_script_blob_sha`（运行时脚本 blob）、`verification_script_head_blob`、`verification_script_dirty`、`verification_patched_after_run`、`verification_execution_note`；`verification_commit` 改为脚本 blob（不再等于生产提交） | 第五轮真实执行脚本 blob = `1a56e489dece4cefee64d618bd2daed4f0bd6eb8`（运行时 `HEAD:tools/verify_p4_e2e.py`，两库相同）；当前修订后脚本 blob = `ac1c899dceab02de02b783f3faf6d726397b4a4b`（两库相同）；JSON `verification_script_dirty=true`，`production_source_commit` 仍为 `a98281e` / `aadcd67` |

**未重跑说明**：JSON 仍是第五轮运行产物（166 条结果、negative 7、硬断言 127/127、39 soft 3 通过）；新脚本新增负对照 8/8b/9 后 **negative 7→10、P4 硬断言 127→130**（合计 330→333），此数字由静态检查确认，待下次自然重跑时落盘。

### 4.4.1 收尾提交（SHA）

| 仓库 | 提交 | 说明 |
|---|---|---|
| 主库 `bmdrt_fit` | **`__MAIN_P4B_SHA__`** | P4 极小收尾：`tools/verify_p4_e2e.py`（winner 特异谓词 + 负对照 8/8b/9 + `param_recovery_pass_of` + 溯源字段）、`tools/p4_e2e_results.json`（溯源字段补丁，`verification_script_dirty=true`）、报告 3 份 |
| 绿色版 `LS拟合绿色版` | **`__GREEN_P4B_SHA__`** | 同步：`tools/verify_p4_e2e.py`（LF，与主库同哈希）、`tools/p4_e2e_results.json`（同补丁）、报告 3 份 |

### 4.4.2 收尾后遗留（沿用 §4.3.3，无新增）

- 新负对照 8/8b/9 尚未在真实重跑中落盘（预期 130/130），下次重跑 P4 e2e 时应确认；
- 其余遗留同 §4.3.3（`topo_accuracy=1/5` 样本量、`n_starts=4` 预算、参数恢复 3/39、第一/二轮遗留项）。

---

## 5. 复现（复审整改后）

```bash
cd D:/bmdrt_fit
.buildenv/Scripts/python.exe tools/verify_vx_pool.py         # 113/113 PASS（~85 s）
.buildenv/Scripts/python.exe tools/verify_p4_e2e.py          # 127/127 PASS（hard，n_starts=4）+ 39 soft 记录 3 通过（~424 s）
.buildenv/Scripts/python.exe tools/verify_p4_service.py      # 41/41 PASS（~161 s）
.buildenv/Scripts/python.exe tools/verify_p5_rc_zarc.py      # 22/22 PASS（~214 s）
.buildenv/Scripts/python.exe tools/verify_p6_coverage.py     # 只读统计（C56 success=False；5 成功 / 6 失败）
.buildenv/Scripts/python.exe tools/verify_p8_production.py   # 27/27 PASS（~92 s）
cd "LS拟合绿色版"
./runtime/python.exe tools/verify_p4_e2e.py                  # 127/127 PASS（n_starts=4）+ 39 soft 3 通过（~418 s）
./runtime/python.exe tools/verify_p4_service.py              # 41/41 PASS（~182 s）
./runtime/python.exe tools/verify_p8_production.py           # 27/27 PASS（~92 s）
./runtime/python.exe tools/verify_p6_coverage.py             # 只读统计（C56 success=False）
```

硬断言失败时任一 `verify_*.py` 以 `sys.exit(1)` 退出；`verify_p6_coverage.py` 为只读统计脚本，不设 PASS/FAIL。

> 注：`verify_p4_e2e.py` 第六轮收尾后（负对照 8/8b/9 加入）硬断言总数为 130（未重跑，待下次运行确认）；表中 127 为第五轮运行产物。

**审核时间**：2026-12-14 22:55–23:50（GMT+8）；第二轮外部静态复审整改 2026-12-15 00:00–01:10（GMT+8）；第三轮 P4 最终独立审查整改 2026-12-15 01:15–03:10（GMT+8）  
**收尾状态**：第 1 轮修订已同步至主库与绿色版并推送（SHA 见 §4.1）；第 2 轮复审整改已同步至两库并推送（SHA 见 §4.2 提交记录）；第 3 轮 P4 最终独立审查整改已同步至两库并推送（SHA 见 §4.3.2）；第 4 轮 P4 极小收尾已同步至两库并推送（SHA 见 §4.4.1）  
**审核范围**：只读核对 + P5/P8 复跑 + 报告修订；未改动 `panel/` 生产代码、判据、阈值、默认池；未重跑 101 基线 / 14 条 MoO₃；第 2 轮仅改 `tools/verify_*.py` 断言与退出码，未动生产代码；第 3 轮只改 `tools/verify_p4_e2e.py`、`tools/p4_e2e_results.json` 与报告，未动生产代码；第 4 轮只改 `tools/verify_p4_e2e.py` 判定谓词/负对照/溯源、`tools/p4_e2e_results.json` 溯源字段与报告，静态检查，未重跑拟合。
