# P8 生产策略验证报告

**日期**：2026-12-14（**23:00 审核修订版**；**02:00 复审整改版**：恒真占位改 3 条真实断言，新增 two_layer 3 / multi_prod 2 / param_map 数值 1，共 27 条）  
**验证脚本**：`tools/verify_p8_production.py`（绿色版 `runtime/python.exe` 与主库 `.buildenv` 均可运行）  
**测试结果**：**27/27 PASS**（主库重跑：`production_source_commit=6a90a0a`，91.5 s，`tools/p8_production_results.json`；绿色版同步重跑结果见 §7）  
**断言强度**：27 条**均为真实断言**（原 1 条 `check(..., True)` 恒真占位已删除，改为 3 条真实判定）；脚本在所有断言通过时 `sys.exit(0)`、任一失败 `sys.exit(1)`。

---

## 1. 验证目标

确认 P7 裁决（`reports/P7_RC_POOL_ADJUDICATION_2026-12-14.md`）与生产代码行为的一致/偏差：

1. RC 保留在默认池中（不剔除）
2. n∈(0.97, 0.99) 灰区现状记录（仅告警，不阻断）
3. 多弧逐弧资格检查正确（`check_reduction_eligibility`）
4. 降维钩子拒绝 X 候选（只认 `V-K*` 且含 `ZARC`）
5. 参数契约/映射与 result_meta（**注意：result_meta 无降维标记字段**，见 §2.4/§4）
6. 两层判决 `two_layer_decision` 的现状判据（**无 RWP 门槛、无多起点稳定性门槛**，见 §2.7）
7. K=2 生产路径逐弧降维（multi_prod，见 §2.8）

---

## 2. 测试覆盖（按 section 实际断言整理，共 27 条）

### 2.1 默认池 `pool`（4 条）
- ✅ V 默认池含 `V-K1-RC`
- ✅ V 默认池含 `V-K2-RC`
- ✅ V 默认池含 `V-K1..K4-ZARC`
- ✅ VX 池含 RC（随 V 扫描进入）

### 2.2 显式 RC `explicit`（1 条）
- ✅ 显式 `V-K1-RC` 可单独拟合（`n_fits=1`）

### 2.3 自动降维 `auto_reduce`（3 条）
- ✅ n=1.0 真 RC 谱 → chosen 为 RC 型（`V-K1-RC`；BIC 自然最优，非降维钩子）
- ✅ n=0.94 → 保留 ZARC（不降维）
- ✅ 降维钩子拒绝 X 候选（`try_zarc_to_rc_reduction('X-PALL-K1-ZARC-W', …)` 返回 None）

> **审核更正**：原报告曾在此列出 4 项（"n>0.97 且 ΔBIC<6 触发降维 / n≤0.97 不触发 / ΔBIC≥6 不触发 / result_meta 含 `zarc_to_rc_reduced=true`"），**与脚本实际断言不符**：脚本只对 n=1.0、n=0.94 与 X 拒绝做了 3 个断言，未直接断言 ΔBIC 阈值；且生产代码 `_result_meta()` 中**不存在** `zarc_to_rc_reduced` 字段（全库检索无此标识），该断言在脚本中也不存在。

### 2.4 多弧资格检查 `multi_arc`（3 条）
- ✅ K=2 逐弧资格：合格弧（n=0.995）通过
- ✅ K=2 逐弧资格：不合格弧（n=0.85）拒绝
- ✅ K=2 全弧检查：含不合格弧则整体拒绝

> 以上只验证 `check_reduction_eligibility` 的**函数层**逐弧过滤；端到端 `try_zarc_to_rc_reduction` 的逐弧接受见 P5 multi_arc（`V-K2-ZARC → V-K2-RC-ZARC`，parsimony_accepted）与 §2.8 multi_prod。

### 2.5 参数契约与 result_meta `param_map`（3 条）+ `meta`（4 条）
- ✅ `V-K1-RC` 已注册且有参数契约（`['Rs','R1','C1']`）
- ✅ RC 参数数（3）< ZARC 参数数（4）（降维减参）
- ✅ **Q→C 数值转换一致**（新增，复审整改）：同一合成谱分别以 `V-K1-ZARC` 与 `V-K1-RC` 拟合，`C ≈ Q^(1/n)`，实测 `Q1=9.993e-02, n1=0.9959, C_from_Q=9.900e-02, C_rc=9.972e-02, rel=7.199e-03`（<5%）
- ✅ chosen result_meta 含 `circuit_spec`/`K`（`R + (R|C)`，K=1）
- ✅ chosen result_meta 含 `source_commit`
- ✅ `_canonical_params` 剥离 `source_commit` 与 `spec`

### 2.6 面板 `panel`（1 条）
- ✅ X 候选 result_meta 含 `topology`/`parameter_mapping.special_arc`（`PALL`，special_arc=2）

### 2.7 不可辨识状态 `unidentifiable`（3 条，原 1 条恒真占位已改真实断言）
- ✅ **n=0.98 灰区：`n>=0.98` 告警已存在（现状边界）** —— 条件为 `reason` 含"降维待 ΔBIC/RWP 证据判定"（实测：reason 以 `ZARC→RC 降维（n=0.9851>0.97，ΔBIC=2.1<6）…告警：CPE 指数接近理想电容（n=0.9851≥0.98）…` 开头）
- ✅ **n=0.98 灰区：无显式不可辨识标签（现状边界）** —— 条件为 reason 不含"歧义/不可辨识"（`has_ambiguity_marker=False`）
- ✅ **n=0.98 灰区：chosen 与内联降维标记一致（现状边界）** —— 条件为 `'ZARC→RC 降维（n=' in reason` 与 `chosen` 以 `-RC` 结尾一致；实测 `chosen=V-K1-RC, inline=True`，该谱实际被内联路径 A 降维为 RC（种子 `SEED+98`，与 P5 n=0.98 同族对齐，两报告互证）

> 这 3 条如实记录**现状边界**：n≥0.98 只是告警、不阻断，且没有"不可辨识"标签；P7 的灰区建议未实施（见 §4）。JSON 顶层 `p7_boundary` 记录：`n098_chosen=V-K1-RC, n098_inline_reduced=True, n098_has_ambiguity_marker=False, p7_gray_zone_implemented=False, p7_rwp_gate_implemented=False, p7_multistart_gate_implemented=False`。

### 2.8 两层判决 `two_layer`（3 条，新增）与多弧生产路径 `multi_prod`（2 条，新增）

**两层判决**（按生产 `two_layer_decision(zarc_bic, rc_bic, zarc_rss, rc_rss, zarc_params, rc_params, n_values, …)` 的**真实签名**，不传不存在的 rwp 参数）：
- ✅ BIC 不明确且 RSS 超容差 → `reject`（ΔBIC=0，rss 1.0 vs 1.20 → "RSS 损失 20.00% 超过容差 1%"）
- ✅ RC 拟合未收敛（`rc_params` 含 `'unconverged'`）→ `reject`（"RC 拟合未收敛"）
- ✅ BIC 不明确 + RSS 在容差内 + BIC 不劣 → `accept`（正对照，rss 1.005）："简约性判决通过（降维资格检查已通过）"

> **现状边界**：`two_layer_decision` 没有 `rc_rwp / rwp_threshold` 参数，也没有多起点稳定性门槛——即 P7 建议的"路径 A 增 rwp_w 上限 / 多起点一致性"在两层判决里同样不存在（记入 `p7_boundary`）。

**多弧生产路径**（K=2，`V-K2-ZARC`，seed `SEED+7`，两弧 τ 拉开 0.05/0.316）：
- ✅ K=2 生产路径逐弧降维已发生（混合模型 chosen）—— 实测 `chosen=V-K2-RC-ZARC`，reason `ZARC→RC 降维（parsimony_accepted）…告警：n=0.9965≥0.98…`
- ✅ K=2 逐弧降维只针对合格弧（≤1 弧）—— 钩子返回 `arcs_to_reduce=[]`、`hook_accepted=False`（detail 如实记录：钩子未接受，列表为空）

### 2.9 小结（按 section 计数）

| section | 条数 |
|---|---|
| pool | 4 |
| explicit | 1 |
| auto_reduce | 3 |
| multi_arc | 3 |
| param_map | 3 |
| meta | 4 |
| panel | 1 |
| unidentifiable | 3 |
| two_layer | 3 |
| multi_prod | 2 |
| **合计** | **27** |

---

## 3. 关键发现（2026-12-14 23:00 审核修订，复审复核无变化）

### 3.1 两路径适用域不重叠；路径 A 是 n≤0.99 的实际降维路径

- **路径 A（内联）**：`fit_engine.decide()` L2428–2455，`chosen` 为 `V-K*ZARC` 且无扩散/无 L、`all(n>0.97)`、RC 在 `fits` 中、`ΔBIC = BIC(RC) − BIC(ZARC) < 6` → 降维；**无 rwp_w / 多起点稳定性检查**；
- **路径 B**：`try_zarc_to_rc_reduction` 初筛要求至少一弧 n>0.99，`two_layer_decision` **先资格检查（n>0.99）不过即 reject**、再按 ΔBIC 三段式判决；X 族（Phase 0 只认 `V-K*ZARC`）返回 None；
- P5 复跑（22/22，`source_commit=6a90a0a`）实测：n=0.98（拟合 n=0.985，ΔBIC=2.062）与 n=0.99（ΔBIC=3.624）均 `inlineA=True, inline_trigger=True, chosen=V-K1-RC, hookB=None`；n=1.0 `inline_trigger=False, hookB=False`（BIC 自然最优）。
- **原报告证据段更正**：原写"101 基线中 n=0.98 案例（7 条）全部未降维（ΔBIC≥6 或 RWP 证据不足）"与"n=0.99 案例（19 条）中 18 条降维"——**"19 条/18 条"无来源**（基线 n=0.99 分组仅 4 条：C54/C55/C56/C61），且基线 `summary.commit=1a6fc0b` 早于内联降维落地的 `5616ad9`，**不能用基线证明路径 A 行为**。

### 3.2 n=0.98 告警是软保护（仅告警、不阻断），不能称"保护有效"

- `decide()` L2221–2223：`any(n>=0.98)` 时 `warn.append("CPE 指数接近理想电容（n=…≥0.98），降维待 ΔBIC/RWP 证据判定")`——**纯告警文本，不阻断路径 A**；
- P5 合成扫描已证 n=0.98 经路径 A 被降维为 RC（见 3.1）；P8 §2.7 的 n=0.98 谱同样被降维为 `V-K1-RC`；
- **基线数据**：n=0.98 分组 7 条中无一 RC，但其中 C51/C52（`V-K1-ZARC`）与 C63（`V-K1-ZARC-W`，含扩散）在路径 A 适用域，其余 4 条（C53→T15、C54/C55→P-4branch、C66→N-nested1-Ws）chosen 为非 V 族，**不在路径 A 适用域**；且这些条的 `winner` 全是 `V-K1-ZARC`（chosen≠winner 的后处理结果）。因此"7/7 未降维"**不构成保护有效的证据**（详见 P6 §4/§4.1 的基线数据完整性声明）。

### 3.3 多弧：保护是间接的

- 路径 B Phase 3 要求目标混合模型（如 `V-K2-RC-ZARC`）**不在 `fits` 中**才成功；P5 multi_arc 与 P8 §2.8 multi_prod 实测 `chosen=V-K2-RC-ZARC`（`parsimony_accepted`）。即路径 B **接受逐弧降维**，并非"禁止整弧降维"；保护"不会整弧降维"依赖候选池不含目标混合模型这一现状；
- **原报告"落到非 V 模型（X 族或 B323）"表述更正**：基线多弧 K=2 五条（C59–C62、C64）中 C64 选中 `V-K2-ZARC-W`（V 族，K 匹配），C59–C62 选中 T16/P-4branch/N-nested1-Ws（非 V 族），**无任何 X 族或 B323**（全表无 `X-` 前缀 winner/chosen）；
- 冻结基线中 V 族内多弧逐弧降维未被有效检验；证据以 P5 / P8 合成多弧实测为准。

---

## 4. 与 P7 裁决的一致性

| P7 裁决项 | 生产代码行为（实测） | 一致性 |
|---|---|---|
| RC 保留在默认池中 | ✅ V 默认池 18 个含 `V-K1-RC`/`V-K2-RC`；VX 池 54 个含 RC | 一致 |
| n∈(0.97,0.99) 灰区"保留/标记不可辨识" | ⚠️ 现状仅 `n≥0.98` 告警、不阻断；路径 A 在 n=0.98/0.99 仍会降维（P5 实测；P8 §2.7 同） | **偏差（P7 该项为建议，未实施）** |
| 路径 A 增加 rwp_w 上限 / 多起点一致性 | ❌ 现状无此检查；`two_layer_decision` 也无 rwp/多起点参数（P8 §2.8） | **偏差（P7 建议，未实施）** |
| 多弧允许逐弧降维 | ✅ `check_reduction_eligibility` 函数层按目标弧过滤；路径 B 接受 `V-K2-ZARC→V-K2-RC-ZARC`（P5 multi_arc、P8 §2.8 实测） | 一致 |
| 参数映射正确 | ✅ `V-K1-RC` 参数 `['Rs','R1','C1']`（3）< ZARC（4）；C≈Q^(1/n) 数值一致（P8 §2.5） | 一致 |
| result_meta 包含降维标记 | ❌ `_result_meta()` 无降维标记字段（全库无 `zarc_to_rc_reduced`） | **偏差（原报告误写为"一致"）** |

**结论**：P8 验证显示生产代码在"RC 保留默认池 / 逐弧资格 / 参数契约与映射"上与 P7 一致；在"n∈(0.97,0.99) 灰区保护 / 路径 A 的 rwp_w 上限与多起点检查 / result_meta 降维标记"三处与 P7 的建议存在**偏差**——P7 已注明这些为**建议、尚未实施**，本轮零生产代码修改，故属预期偏差而非缺陷。原结论"完全一致"已更正。

---

## 5. 边界情况

### 5.1 n=1.0 的 ZARC / RC

- 当 ZARC 拟合 n=1.0（纯电容）时，RC 的 BIC 更低，RC 作为**普通候选**被 BIC 自然选中，并非自动降维钩子触发：P5 实测 `inline_trigger=False`（路径 A 未触发）、`hookB=False`（路径 B 拒绝）；P8 合成 n=1.0 谱 `chosen=V-K1-RC`；
- 原表述"n=1.0 时降维逻辑不降维，因为 n>0.97 且 ΔBIC<6 才触发"有误：n=1.0 满足 n>0.97，但 RC 被选中的原因是 BIC 更优且 RC 本身在默认池；若用户只想得到 ZARC 形式，可显式指定模型。

### 5.2 ΔBIC 计算

**ΔBIC = BIC(RC) − BIC(ZARC)**（即 ΔBIC = BIC_rc − BIC_zarc；BIC 越低越好）。**越负越支持 RC**。

- 路径 A 条件：ΔBIC < 6（RC 的 BIC 不比 ZARC 高 6 以上即触发；即 RC 优 6 以上或略劣于 ZARC 时都触发）；
- 路径 B 三段式：ΔBIC < −6 → accept；ΔBIC > +6 → reject；(−6, +6) → 简约性判决（RC 收敛 + RSS 损失≤1% + rc_bic≤zarc_bic）；
- 原报告"ΔBIC = BIC(ZARC) − BIC(RC)，正值表示 RC 更优；要求 ΔBIC < 6（即 RC 的 BIC 至少低 6）"**符号写反且与阈值逻辑矛盾**，已按上述更正。

### 5.3 RWP 证据

**现状**：路径 A 不检查 RWP；路径 B 只检查 RSS 损失 ≤1%（相对 ZARC），不设 rwp_w 绝对门槛；`decide()` 仅对 n≥0.98 输出"降维待 ΔBIC/RWP 证据判定"的告警文本。本报告 5.3 原列的"RWP < 2% 强证据 / 2–5% 中等 / >5% 弱证据"分级不在生产代码内，属 P7 建议（未实施）。复审整改新增的 `two_layer` 3 条仅断言生产**实际存在**的判据（RSS 容差、unconverged、BIC 不劣），未虚构 rwp 门槛。

---

## 6. 建议（未实施）

1. **统一降维路径**：考虑将 Path A（内联）和 Path B（独立函数）合并，避免适用域不重叠（A: n>0.97；B: n>0.99 且逐弧）造成的认知混淆。
2. **增强 n=0.99 保护**：C56 观察（n=0.99、chosen=RC、rwp_w=1.083）与 P5 n=0.98/0.99 扫描显示该区仍有风险，可考虑为路径 A 增加 rwp_w 上限（建议 <2%）与多起点一致性检查。
3. **result_meta 增加降维标记**：如需要审计溯源，建议在 `_result_meta()` 增加降维来源字段（现状不存在）。
4. **多弧测试覆盖**：在后续基线中增加 V 族内 K=2、一弧 n=1.0 一弧 n<0.9 的专项。
5. **用户文档**：在软件使用指南中说明降维逻辑和阈值。

---

## 7. 复现步骤

P8 脚本在两个仓库均可直接运行（2026-12-15 复审整改后重跑均 `TOTAL 27/27 PASS`，exit 0）：

```bash
# 主库（复审整改重跑：source_commit=6a90a0a, 91.5 s）
cd D:/bmdrt_fit
.buildenv/Scripts/python.exe tools/verify_p8_production.py   # TOTAL 27/27 PASS

# 绿色版（生产面板环境）
cd "D:/bmdrt_fit/LS拟合绿色版"
./runtime/python.exe tools/verify_p8_production.py           # TOTAL 27/27 PASS
```

预期输出：`TOTAL 27/27 PASS`（结果分别写入各仓库 `tools/p8_production_results.json`，含顶层 `p7_boundary`）。

> 注：原 1 条 `check(..., True)` 占位断言（§2.7）已删除并改为 3 条真实判定；脚本无恒真占位；存在 FAIL 时进程以非零状态退出。

---

**报告生成时间**：2026-12-14（23:00 审核修订；2026-12-15 复审整改）  
**验证脚本**：`tools/verify_p8_production.py`（绿色版 `LS拟合绿色版/tools/`）  
**相关裁决**：`reports/P7_RC_POOL_ADJUDICATION_2026-12-14.md`  
**审核报告**：`reports/P3-P8_AUDIT_AND_CLOSURE_2026-12-14.md`
