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

### 遗留（需后续决策，本次不动生产代码）

1. **降维标记字段**：在 `result_meta` 显式记录降维（`reduced_from` 等）属生产代码改动，需单独立项评审。
2. **路径 A 增 rwp_w 上限 / 多起点一致性**（P7 建议，未实施）。
3. **P5 脚本 4 条恒真占位断言与 multi_arc 误记**改为真实断言（不影响评分结论，但影响"19/19"作为证据的强度）。
4. **主库降维模块未入库**（`zarc_rc_reduction_integration.py` 等 5 个文件）：他人克隆主库后 `decide()` 的 `from zarc_rc_reduction_integration import …` 会 ImportError 并被 `except` 吞掉（打印"跳过（异常）"→ 路径 B 静默失效）。建议单独立项纳入版本控制。

---

## 5. 复现

```bash
cd D:/bmdrt_fit
.buildenv/Scripts/python.exe tools/verify_p5_rc_zarc.py      # 19/19 PASS（~4 min）
cd "LS拟合绿色版"
./runtime/python.exe tools/verify_p8_production.py            # 19/19 PASS（~35 s）
```

**审核时间**：2026-12-14 22:55–23:50（GMT+8）  
**收尾状态**：修订已同步至主库与绿色版并推送（提交 SHA 见下表 §4.1）
**审核范围**：只读核对 + P5/P8 复跑 + 报告修订；未改动 `panel/` 生产代码、判据、阈值、默认池；未重跑 101 基线 / 14 条 MoO₃。
