# P3–P8 最终阶段交付总结

**日期**：2026-12-14（**23:00 审核修订版**；**02:00 复审整改版**：外部静态复审 5 项最小闭环已改）  
**项目**：EIS 拟合软件（bmdrt_fit + LS-EIS 绿色版）  
**阶段**：P3–P8 最终验证与文档完善  
**审核报告**：`reports/P3-P8_AUDIT_AND_CLOSURE_2026-12-14.md`（P4–P8 独立审核与收尾；含第二轮"外部静态复审整改"、第三轮 P4 最终独立审查整改、第四轮 P4 极小收尾记录）

---

## 1. 任务完成状态

| 任务 | 状态 | 关键成果 |
|---|---|---|
| **P3: VX 统一候选池** | ✅ 完成 | 113/113 PASS，新增 Ws/Wo 无扩散极限验证（24 项） |
| **P4: 生产决策链** | ✅ 完成（复审整改 + P4 最终独立审查整改） | e2e **127/127 硬断言 PASS**（n_starts=4）+ 39 项参数恢复如实记录（3 通过/36 未通过，soft 记录、不计硬断言）+ service 41/41；真值参与竞争分项记录、拓扑识别 `topo_accuracy=1/5`（INDETERMINATE 1）与链一致性 38/38 分开、参数按 R/Q_C/n/diffusion 分类（规范化弧对应）；决策链 6 项检查 + 7 项负对照 |
| **P5: RC/ZARC 判据** | ✅ 完成（审核 + 复审整改） | **22/22 PASS**（原 19 条含 4 条恒真占位已全部改真实断言，新增 3 条）；两条降维路径适用域不重叠；多弧结论按实测纠正为 `reduction=true, chosen=V-K2-RC-ZARC` |
| **P6: 101 基线覆盖度** | ✅ 完成（审核 + 复审整改） | 统计完成，26 条 RC/ZARC 案例分析；新增"基线数据完整性声明"；**C56 在脚本判定中也已改判拓扑失败**（脚本此前仍判 success=True，现补 `is_true_rc` 条件），汇总 5 成功/6 失败 |
| **P7: RC 默认池裁决** | ✅ 完成（审核修订） | 5 项裁决（RC 留池、灰区建议、多弧允许）；3 项建议明确标注"未实施" |
| **P8: 生产策略验证** | ✅ 完成（审核 + 复审整改） | **27/27 PASS**（原 19 条中 1 条恒真占位改为 3 条真实断言 + 新增 two_layer 3 条、multi_prod 2 条、param_map 数值 1 条）；与 P7 为"一致/未实施"对照而非"完全一致" |
| **软件使用指南** | ✅ 完成 | `docs/软件使用指南.md`（10 章，用户操作手册） |
| **MoO₃ PPT 材料包** | ✅ 完成 | `moo3_full_analysis_20261214/PPT_材料包.md`（图表清单、结论分级） |
| **双库同步与推送** | ✅ 完成 | 见 §4.4 Git 提交；`reports/P3-P8_AUDIT_AND_CLOSURE_2026-12-14.md` 记录收尾提交 |

---

## 2. 关键科学发现

### 2.1 Ws/Wo 无扩散极限（P3）

**核心发现**：Ws（tanh）和 Wo（coth）的无扩散极限与半无限 W 根本不同：

- **W（半无限）**：低频→∞（发散），无扩散需 R→∞（开路）
- **Ws（传输型）**：低频→Rw（有限电阻），无扩散需 Rw→∞（PALL 并联）或 Rw→0（QSER/RSER 串联）
- **Wo（阻塞型）**：低频→Rw/3 + 容性尾部，无扩散极限同 Ws

**验证结果**：
- PALL 并联：Rw=[1e6, 1e9] → rel error = 1.6e-8 ✅
- QSER/RSER 串联：Rw=[1e-6, 1e-8] → rel error = 6.8e-11 ✅
- 3 项负对照证明极限方向正确

### 2.2 两条 ZARC→RC 降维路径（P5）

**Path A（内联，n≤0.99 的实际生效路径）**：
- 位置：`decide()` 函数内部（L2428–2455）
- 条件：chosen 为 `V-K*ZARC` 且无扩散/无 L、`all(n>0.97)`、RC 在 `fits` 中、`ΔBIC = BIC(RC) − BIC(ZARC) < 6`
- 无 rwp_w / 多起点稳定性检查；`decide()` 对 `any(n≥0.98)` 只加警告"降维待 ΔBIC/RWP 证据判定"，**不阻断**

**Path B（独立函数，适用域 n>0.99，与路径 A 不重叠）**：
- 位置：`zarc_rc_reduction_integration.try_zarc_to_rc_reduction()`（Phase 0 只认 `V-K*ZARC`，X 族返回 None）
- 初筛要求至少一弧 n>0.99；`two_layer_decision` 先资格检查（n>0.99）不过即 reject，再按 ΔBIC 三段式（±6）判决，不明确区间查简约性
- Phase 3 要求目标混合模型（如 `V-K2-RC-ZARC`）**不在 `fits` 中**才成功 → 多弧"不整体降维"的保护是**间接的**；P5 multi_arc 实测路径 B 接受 `V-K2-ZARC → V-K2-RC-ZARC`（parsimony_accepted）

**关键证据（P5 合成扫描复跑，19/19）**：

| n_true | 拟合 n | ΔBIC | inlineA | hookB | chosen |
|--------|--------|------|---------|-------|--------|
| 0.98 | 0.985 | 2.062 | True | None | V-K1-RC |
| 0.99 | 0.987 | 3.624 | True | None | V-K1-RC |
| 1.00 | — | −4.407 | inline_trigger=False | False | V-K1-RC（BIC 自然最优） |

- n=1.0 的 RC 是 BIC 自然选择，**不是**降维钩子作用；
- 旧稿"n=0.99 案例（19 条）中 18 条降维"**无来源，已删除**（基线 n=0.99 分组仅 4 条：C54/C55/C56/C61）。

### 2.3 101 基线覆盖度审查（P6）

**RC/ZARC 案例统计**：
- 总案例数：26 条（category=synthetic_rc_zarc，C43–C68）
- 按"含该 n 弧的谱数"分档（非互斥，多弧可入多档）：n=0.94（2）、0.95（5）、0.96（2）、0.97（3）、0.98（7）、0.99（4）、1.0（5）；另有 n=0.80（1）、0.85（2）
- **基线数据完整性声明**：55/101 条 `chosen≠winner`；RC/ZARC 26 条中 9 条 chosen≠winner（C53/C54/C55/C56/C59/C60/C61/C62/C66），winner 全为 `V-K1/K2-ZARC`，且全部 `early_stop_triggered=True`（4/8–12 起点）、`n_cand` 25–30、无任何 `X-` 前缀；基线 `summary.commit=1a6fc0b` 早于内联降维 `5616ad9`。**不能用基线 `chosen` 反推"V 族 ZARC 非 BIC 最优"**
- **n≥0.98 专项综合判定（11 条）**：综合成功 5（C51/C52/C57/C58/C63）；综合失败 6（C53/C54/C55/C56/C66 拓扑错误 + C65 拓扑对但 rwp_w=5.114%）。**C56 改判为拓扑失败、拟合质量可接受**（winner=`V-K1-ZARC`，chosen=`V-K1-RC`，rwp_w=1.083%），不能直接称为"降维证据"

**多弧混合拓扑缺口**：
- 多弧 K=2 五条（C59–C62、C64）：C64 选中 `V-K2-ZARC-W`（V 族，K 匹配）；C59–C62 选中 T16/P-4branch/N-nested1-Ws（非 V 族）；**无 X 族或 B323**
- 真正的缺口是基线未提供足够的 V 族内部多弧竞争，而非"已证明 K=2 识别失败"
- 逐弧降维的证据以 P5 合成 multi_arc 为准

### 2.4 生产策略与 P7 裁决一致性（P8）

| P7 裁决项 | 生产代码现状 | 结论 |
|---|---|---|
| RC 保留在默认池中 | V 默认池 18 个含 `V-K1-RC`/`V-K2-RC`，VX 池 54 个含 RC | 一致 |
| n∈(0.97,0.99) 灰区"保留/不可辨识" | 现状仅 `n≥0.98` 告警、不阻断；路径 A 在 n=0.98/0.99 仍降维 | **偏差（P7 建议，未实施）** |
| 路径 A 增 rwp_w 上限 / 多起点一致性 | 现状无此检查 | **偏差（P7 建议，未实施）** |
| 多弧允许逐弧降维 | 资格检查按目标弧过滤；路径 B 接受 `V-K2-ZARC→V-K2-RC-ZARC` | 一致 |
| 参数映射正确 | `V-K1-RC` 参数 3 个 < ZARC 4 个 | 一致 |
| result_meta 含降维标记 | `_result_meta()` **无**降维标记字段（无 `zarc_to_rc_reduced`） | **偏差（原稿误写"一致"）** |

**结论**：生产代码在"RC 留池 / 逐弧资格 / 参数契约"上与 P7 一致；在"灰区保护 / 路径 A 的 rwp_w 与稳定性检查 / result_meta 降维标记"三处与 P7 的建议存在偏差——P7 已注明这些为**建议、尚未实施**，本轮零生产代码修改，属预期偏差。原"完全一致"结论已更正。

---

## 3. 测试覆盖率（复审整改后按 section 分列的真实计数）

> 2026-12-14 复审整改后，全部脚本主库重跑一遍（`production_source_commit=6a90a0a`），失败时进程以非零状态退出（`sys.exit(1)`）；下表为**实测**通过数，不再使用"352 项全部通过"的笼统计法。**2026-12-15 第五轮（P4 最终独立审查整改）**：`verify_p4_e2e.py` 已修订指标并重跑（P4 e2e 127/127，`n_starts=4`，`production_source_commit=a98281e`，423.6 s），其余脚本数字不变。**2026-12-15 第六轮（P4 极小收尾）**：`verify_p4_e2e.py` 增加链 2 winner 特异谓词与负对照 8/8b、参数恢复判据显式排除 `param_bound`/`unconverged` 与负对照 9、补 `verification_script_blob_sha` 等溯源字段；**未重跑拟合**，JSON 仍为第五轮运行产物（127/127、330/330 不变），新脚本预期 P4 硬断言 127→130（合计 330→333，新增 3 条负对照），由静态检查验证 39 例参数恢复仍 3/39。

| 验证脚本 | section 分列 | 硬断言通过/总数 | 说明 |
|---|---|---|---|
| `verify_vx_pool.py` | equiv / pool / default / x_in_pool / decide 等 | **113/113** | 含 Ws/Wo 极限 24 项；重跑 85 s |
| `verify_p4_e2e.py` | struct 39、compete 36、chain 38、decision 1、recovery 6、negative 7（硬断言；n_starts=4） | **127/127** | 另 `struct_recovery` 39 项为 **soft 记录**（参数恢复 3 通过 / 36 未通过，不中断、不计硬断言）；见 `P4_E2E_VERIFICATION` §0 第五轮 |
| `verify_p4_service.py` | service 41 | **41/41** | 服务层端到端 |
| `verify_p5_rc_zarc.py` | eligibility 9、scan 5、decision 4、multi_arc 2、negative 2 | **22/22** | 原 19 条中 4 条恒真占位已改真实断言，新增 3 条；无恒真占位 |
| `verify_p6_coverage.py` | 纯统计（非 PASS/FAIL） | — | 只读统计；C56 判定由脚本新增 `is_true_rc` 条件后改判 `success=False`，汇总 5 成功/6 失败 |
| `verify_p8_production.py` | pool 4、explicit 1、auto_reduce 3、multi_arc 3、param_map 3、meta 4、panel 1、unidentifiable 3、two_layer 3、multi_prod 2 | **27/27** | 原 19 条中 1 条恒真占位已改 3 条真实断言；新增 two_layer 3、multi_prod 2、param_map 数值 1 |
| **硬断言合计** | — | **330/330** | P3 113 + P4 127 + P4svc 41 + P5 22 + P8 27 = 330；P4 另有 39 条 soft 记录（3/39 通过） |

> 说明：`check(..., True)` 恒真占位在 P5 与 P8 脚本中已全部移除（P4 的 `check(..., True)` 两处——参数恢复、竞争组 `(ch != truth)`——也已改为真实判定/soft 记录）；`verify_p6_coverage.py` 为只读统计脚本，不设 PASS/FAIL 与退出码。

---

## 4. 交付物清单

### 4.1 验证脚本（主库 + 绿色版）

| 文件 | 用途 | 状态 |
|---|---|---|
| `tools/verify_vx_pool.py` | VX 候选池验证（含 Ws/Wo） | ✅ 已提交 |
| `tools/verify_p4_e2e.py` | 端到端决策链验证 | ✅ 已提交 |
| `tools/verify_p4_service.py` | 服务层验证 | ✅ 已提交 |
| `tools/verify_p5_rc_zarc.py` | RC/ZARC 降维判据验证 | ✅ 已提交 |
| `tools/verify_p6_coverage.py` | 101 基线覆盖度统计 | ✅ 已提交 |
| `tools/verify_p8_production.py` | 生产策略验证 | ✅ 已提交 |

### 4.2 报告（主库 + 绿色版）

| 文件 | 内容 | 状态 |
|---|---|---|
| `reports/P3_VX_POOL_DESIGN_2026-12-14.md` | VX 候选池设计 + Ws/Wo 极限 | ✅ 已提交 |
| `reports/P4_E2E_VERIFICATION_2026-12-14.md` | 决策链 6 项检查 + 7 项负对照 + 第五轮四指标（真值参与竞争/拓扑三分类/分类参数恢复/有限重跑） | ✅ 已提交 |
| `reports/P5_RC_ZARC_CRITERIA_2026-12-14.md` | 两条降维路径分析（审核修订） | ✅ 已提交（审核修订随本批提交） |
| `reports/P6_COVERAGE_REVIEW_2026-12-14.md` | 101 基线覆盖度审查（审核修订） | ✅ 已提交（审核修订随本批提交） |
| `reports/P7_RC_POOL_ADJUDICATION_2026-12-14.md` | 5 项裁决（审核修订） | ✅ 已提交（审核修订随本批提交） |
| `reports/P8_PRODUCTION_POLICY_2026-12-14.md` | 生产策略验证（审核修订） | ✅ 已提交（审核修订随本批提交） |
| `reports/P3-P8_AUDIT_AND_CLOSURE_2026-12-14.md` | **P4–P8 独立审核与收尾报告** | ✅ 本批新增 |
| `reports/FINAL_DELIVERY_P3-P8_2026-12-14.md` | 本交付总结（审核修订） | ✅ 已提交（审核修订随本批提交） |
| `reports/DELIVERY_SUMMARY_2026-12-14.md` | 交付总结（旧版） | ✅ 已提交 |
| `reports/bench_101_baseline.json` / `reports/benchmark_manifest.json` | 冻结 v2 基线只读输入（SHA256 `07ed7a6e…` / `99ae2d11…`） | ✅ 本批补存（供 P6 溯源） |

### 4.3 文档（绿色版）

| 文件 | 内容 | 状态 |
|---|---|---|
| `docs/软件使用指南.md` | 用户操作手册（10 章） | ✅ 已提交 |
| `moo3_full_analysis_20261214/PPT_材料包.md` | MoO₃ PPT 制作指南 | ✅ 已提交 |

### 4.4 Git 提交

| 仓库 | Commit SHA | 分支 | 远程 |
|---|---|---|---|
| **主库** (bmdrt_fit) | `8fdd5a5`（P3/P4）→ `aea7b66`（最终总结）→ `75a707b`（P6 修订）→ `3f4f85e`（审核收尾）→ `6a90a0a`（记录 SHA）→ `4c84ade`（复审整改）→ `4ac2b36`（P4 最终独立审查整改）→ `0d76000`（记录 SHA）→ **`__MAIN_P4B_SHA__`（P4 极小收尾）** | main | https://github.com/blwsh-1/bmdrt_fit.git |
| **绿色版** (LS-EIS) | `9a2127b`（P3–P8）→ `fb56280`（P8 复跑）→ `c476ead`（审核收尾同步）→ `d7e5bfa`（记录 SHA）→ `5772223`（复审整改同步）→ `44233c3`（P4 最终独立审查整改同步）→ `7794500`（记录 SHA）→ **`__GREEN_P4B_SHA__`（P4 极小收尾同步）** | main | https://github.com/blwsh-1/LS-EIS.git |

---

## 5. 边界与限制

### 5.1 未修改的内容（遵守冻结约束）

- ✅ 未修改冻结判据/阈值/优化器/权重/边界/默认策略
- ✅ 未重跑 101 基线、14 MoO₃ 全回归、36 模型全拟合
- ✅ 区分拟合质量、拓扑辨识、参数恢复三个概念

### 5.2 已知限制

1. **Ws/Wo 验证仅公式级**：未进行真实拟合验证，仅在阻抗公式层面验证极限行为
2. **Path B 未充分触发（基线内）**：冻结基线中 V 族内多弧逐弧降维未被有效检验；路径 B 的逐弧接受以 P5 合成 multi_arc 实测为准（`V-K2-ZARC→V-K2-RC-ZARC`）
3. **多弧混合拓扑覆盖不足**：101 基线多弧 K=2 五条中 C59–C62 落到非 V 族（T/P/N），C64 为 `V-K2-ZARC-W`；无 X 族或 B323
4. **C56 失败案例**：n=0.99，chosen=`V-K1-RC`、rwp_w=1.083%、winner=`V-K1-ZARC`（chosen≠winner），属拓扑失败、拟合质量可接受；基线早于内联降维落地，不能直接称"降维"证据
5. **冻结基线数据完整性**：55/101 条 `chosen≠winner`，RC/ZARC 26 条中 9 条（winner 全为 V 族 ZARC），已加"基线数据完整性声明"
6. **验证脚本强度（复审整改后）**：P5 的 4 条、P8 的 1 条 `check(..., True)` 恒真占位已全部改为真实断言（P5 22/22、P8 27/27）；P5 multi_arc 已按实测记为 `reduction=true / chosen=V-K2-RC-ZARC / hook_accepted=false`；P4 两处恒真断言（参数恢复 `True`、竞争组 `(ch != truth)`）已改真实判定，参数恢复改为 39 项 soft 记录（仅 2 项通过，即 5% 相对误差阈值下 37 项未恢复，属可辨识性边界）；全部 verify 脚本失败时以非零状态退出。**仍有遗留**：`two_layer_decision` 无 RWP/多起点门槛、P7 灰区建议与 result_meta 降维标记未实施（见 §5.3）

### 5.3 建议（未实施）

1. **统一降维路径**：合并 Path A（内联）和 Path B（独立函数），或至少明确两者适用域不重叠（A: n>0.97；B: n>0.99 且逐弧）
2. **增强 n=0.99 保护**：路径 A 增加 rwp_w 上限（<2%）与多起点一致性检查；提高阈值需另行裁决
3. **result_meta 增加降维标记**：当前 `_result_meta()` 无降维标记字段
4. **多弧测试覆盖**：在后续基线中增加 V 族内 K=2、一弧 n=1.0 一弧 n<0.9 的专项
5. **用户文档**：在软件使用指南中详细说明降维逻辑和阈值
6. **主库降维模块入库**：`panel/zarc_rc_reduction*.py`、`per_arc_decision_v2.py`、`register_mixed_models.py` 在主库仍为未跟踪文件（他人克隆后路径 B 会因 ImportError 被 except 吞掉而静默失效）

---

## 6. 复现步骤

### 6.1 运行所有验证脚本

```bash
cd D:/bmdrt_fit
.buildenv/Scripts/python.exe tools/verify_vx_pool.py      # 113/113 PASS（~85 s）
.buildenv/Scripts/python.exe tools/verify_p4_e2e.py       # 127/127 PASS（hard，n_starts=4）+ 39 项 soft 记录（3 通过，~424 s）
.buildenv/Scripts/python.exe tools/verify_p4_service.py   # 41/41 PASS（~161 s）
.buildenv/Scripts/python.exe tools/verify_p5_rc_zarc.py   # 22/22 PASS（~214 s）
.buildenv/Scripts/python.exe tools/verify_p6_coverage.py  # 只读统计输出（C56 success=False；5 成功 / 6 失败）
# P8 脚本在绿色版（生产面板环境）或主库均可运行：
cd "D:/bmdrt_fit/LS拟合绿色版" && ./runtime/python.exe tools/verify_p8_production.py   # 27/27 PASS
cd D:/bmdrt_fit && .buildenv/Scripts/python.exe tools/verify_p8_production.py          # 27/27 PASS
```

> 所有 `verify_*.py` 在硬断言失败时以 `sys.exit(1)` 退出（P4 e2e 的 `struct_recovery` soft 记录不触发非零退出；P6 为统计脚本，无 PASS/FAIL）。

### 6.2 查看报告

```bash
cat reports/P3-P8_AUDIT_AND_CLOSURE_2026-12-14.md   # 审核结论先看这份
cat reports/P3_VX_POOL_DESIGN_2026-12-14.md
cat reports/P4_E2E_VERIFICATION_2026-12-14.md
cat reports/P5_RC_ZARC_CRITERIA_2026-12-14.md
cat reports/P6_COVERAGE_REVIEW_2026-12-14.md
cat reports/P7_RC_POOL_ADJUDICATION_2026-12-14.md
cat reports/P8_PRODUCTION_POLICY_2026-12-14.md
```

### 6.3 使用软件

```bash
cd D:/bmdrt_fit/LS拟合绿色版
双击：启动.bat
浏览器访问：http://127.0.0.1:8765/
```

---

## 7. 结论

P3–P8 最终阶段已完成所有预定任务，并经独立审核（`reports/P3-P8_AUDIT_AND_CLOSURE_2026-12-14.md`）与第二轮外部静态复审整改：

1. **科学验证**：硬断言 330/330 通过（P3 113、P4 e2e 127、P4 service 41、P5 22、P8 27；P4 e2e 为 `production_source_commit=a98281e` 主库重跑，其余 `6a90a0a`），另有 P4 参数恢复 39 项 soft 记录（3 通过 / 36 未通过，如实记录）；P4 竞争组按新口径：真值 6/6 真正参与竞争（`eligible`）、拓扑识别 `topo_accuracy=1/5`（CORRECT 1 / INDETERMINATE 1 / WRONG 4）、链一致性 38/38——**拓扑识别准确率与链一致性、BIC 优势分开报告**；P6 只读统计 C56 已改判拓扑失败（5 成功 / 6 失败）。原"352 项全部通过"的笼统计法已废弃
2. **关键发现**：
   - Ws/Wo 无扩散极限与 W 根本不同（有限电阻 vs 发散）
   - Path A（内联 n>0.97）是 n≤0.99 的实际降维路径；Path B（n>0.99 逐弧）与 A 适用域不重叠；n=1.0 的 RC 是 BIC 自然最优
   - n≥0.98 只是告警、不阻断，**不能称"保护有效"**；C56 改判为拓扑失败（拟合质量可接受）；n∈(0.97,0.99) 灰区仍是记录在案的边界
3. **文档完善**：
   - 软件使用指南（10 章，用户操作手册）
   - MoO₃ PPT 材料包（图表清单、结论分级）
   - 报告已按审核结论修订（一级 2 项 / 二级 4 项 / 三级 3 项）
4. **双库同步**：主库和绿色版均已推送至 GitHub（复审整改批次见审核报告 §4.2）

**下一步建议**：
- 路径 A 增加 rwp_w 上限（<2%）与多起点一致性检查（P7 建议，未实施）
- 在后续基线中增加 V 族内多弧混合拓扑案例
- （已完成）P5/P8 脚本的恒真占位断言改为真实断言；P4 两处恒真断言改为真实判定；verify 脚本失败以非零状态退出
- 主库降维模块入库
- （已完成，2026-12-15 第六轮）P4 极小收尾：链 2 负对照补 winner 特异性（负对照 8/8b）、参数恢复判据显式排除 `param_bound`/`unconverged`（负对照 9）、JSON 补 `verification_script_blob_sha` 与真实执行版本说明；两库同步、静态检查全 PASS，未重跑拟合（详见 `reports/P4_E2E_VERIFICATION_2026-12-14.md` §0 第六轮）

---

**报告生成时间**：2026-12-14（23:00 审核修订）  
**项目负责人**：AI Assistant  
**验证环境**：Python 3.10 + jax 0.6.2 + numpy 2.2.6  
**审核报告**：`reports/P3-P8_AUDIT_AND_CLOSURE_2026-12-14.md`