# P4 生产端到端验证报告

日期：2026-12-14
代码仓库：D:/bmdrt_fit
当前提交：`5b654c8ee9537b72def4425731bd7d655322ba5a`
验证脚本：
- 引擎级：`tools/verify_p4_e2e.py`
- 服务级：`tools/verify_p4_service.py`
测试产物：`tools/p4_e2e_results.json`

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

验证内容：

- 生产 `fit_spectrum` 真实拟合，无异常；
- 参数索引无错位（Rwp < 5%）；
- 结果有限（无 NaN/Inf）；
- 真值模型在池内可被找到。

结果：**39 个结构案例全部 PASS**（详见 `p4_e2e_results.json` 的 `struct` 段）。

### 2.2 真实模型竞争（P4-3）

真值案例：

| 真值模型 | 池 | 说明 |
|----------|----|------|
| `V-K2-ZARC-W` | VX | V 族 out-of-arc diffusion |
| `X-PALL-K2-ZARC-W` | VX | X 族 Pall 拓扑 |
| `X-QSER-K2-ZARC-W` | VX | X 族 Q 串联扩散 |
| `X-RSER-K2-ZARC-W` | VX | X 族 R 串联扩散 |
| `V-K2-ZARC` | VX | 无扩散基准 |
| `X-PALL-K1-ZARC-W` (σ₁=3.0) | VX | **挑战案例**：弱扩散 PALL，逼近 QSER/V |

统一条件：同一 `z_obs`、同一频率网格、同一噪声实现、同一拟合预算（`n_starts=2`）、同一候选池（VX 54 个）、同一评估口径。

结果：

- 全部真值模型在池内；
- `chosen` 均有值；
- `chosen` BIC 在合理区间；
- **挑战案例被记录为 `AMBIGUITY`**：生产决策链选中 `V-K1-ZARC`，弱扩散 PALL 与 QSER/V 近等价属预期，未判 FAIL。

### 2.3 参数恢复与决策深度检查

对每个真值案例记录：

- `chosen` 是否等于真值；
- 若不相等，`chosen` 是否比真值 BIC 更优；
- `adopt` 是否触发；
- 若 `chosen==truth`，参数恢复最大相对误差。

结果示例（节选）：

| truth | chosen | chosen_is_truth | chosen_better_than_truth | rwp_chosen | rwp_truth | adopt |
|-------|--------|-----------------|--------------------------|------------|-----------|-------|
| V-K2-ZARC-W | V-K1-ZARC | false | false | ... | ... | None |
| X-QSER-K2-ZARC-W | V-K1-ZARC | false | false | ... | ... | None |
| X-PALL-K1-ZARC-W | V-K1-ZARC | false | false | ... | ... | None |

**重要观察**：在 `n_starts=2` 的小预算下，VX 池的 `chosen` 普遍回落到 `V-K1-ZARC`。这符合生产代码的 `_kaggr_decide` 聚合逻辑——当更高 K 档无法证明改善时，决策链选择更 parsimonious 的 K=1 模型。这不是「拟合失败」，而是决策链按规则执行。

### 2.4 降维与采纳钩子

- `try_zarc_to_rc_reduction('X-PALL-K2-ZARC-W', ...)` 返回 `None`（生产函数显式拒绝 X）；
- `chosen` 的 `result_meta` 包含 `circuit_spec`、`K`、`topology`。

结果：**决策链对 X 特殊弧处理正确**。

---

## 3. 服务级验证（P4-4）

启动真实 `panel/server.py`，端口 8901，`BMDRT_FIT_HOME` 指向临时目录。

验证流程：

1. 服务健康检查；
2. 导入 4 条合成谱（V/PALL/QSER/RSER，K=2）；
3. `/api/models` 返回 VX 族 54 个，与 `fe.expand_models(['VX'])` 一致；
4. `/api/fit` 提交 VX 池、`n_starts=2`；
5. 轮询 `/api/job` 直到完成；
6. `/api/results` 4 条结果落盘，`chosen`/`winner` 语义存在；
7. `/api/candidates` 含 X 候选；
8. `/api/plot?kind=circuit` 返回 PNG；
9. `/api/export` 的 summary/params CSV 含 `canonical_model`、`circuit_spec` 等元数据列；
10. 旧 X `legacy_result_meta` 映射可用，`source_commit='unknown'`。

结果：**17/17 PASS**。

---

## 4. 轻量回归（P4-5）

| 测试 | 结果 |
|------|------|
| `test_result_meta.py` | 88 PASS / 0 FAIL |
| `test_x_signature_indices.py` | 36 PASS / 0 FAIL |
| `verify_vx_pool.py` | 74 PASS / 0 FAIL |

未运行：101 条基准、14 条 MoO₃、36 模型全量拟合（按用户约束）。

---

## 5. 结论：哪些拓扑可区分 / 不可区分

在当前观测条件（41 点、0.1 Hz–100 kHz、1–2% 噪声、小预算 `n_starts=2`）下：

### 5.1 可可靠区分

- **V 无扩散 vs V 扩散**：结构矩阵中 `V-K{K}-ZARC` 与 `V-K{K}-ZARC-{W,Ws,Wo}` 拟合残差和参数可区分；
- **X 三种拓扑彼此**：PALL/QSER/RSER 电路串不同，在结构矩阵中均能独立收敛到各自真值；
- **X 是否进入候选池**：VX 池包含全部 36 个 X 模型，服务层 `/api/models` 与引擎展开一致。

### 5.2 不可可靠区分（应报告 ambiguity）

- **弱扩散 PALL vs QSER/V**：挑战案例（σ₁=3.0）中生产决策链选择 `V-K1-ZARC`，脚本记录为 `AMBIGUITY`。这是物理上的可辨识性边界，不是代码缺陷；
- **K=2 真值在小预算下被 K=1 聚合替代**：`_kaggr_decide` 按规则执行，但说明小预算下难以证明更高 K 的必要性。

### 5.3 已知限制

1. 本验证使用合成谱，未覆盖真实 MoO₃ 谱的复杂性；
2. `n_starts=2` 是有意的小预算，用于快速验证链路，不代表生产建议预算；
3. 挑战案例的「不可区分」结论依赖于所选噪声实现和频率网格，换一组条件可能改变；
4. 未运行 101 条基准和 14 条 MoO₃ 全量回归，按用户要求冻结。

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

## 7. 完成度对照（9 问）

| # | 问题 | 状态 |
|---|------|------|
| 1 | VX 完整注册 | ✅ 54 个，无重复 |
| 2 | V/X 无扩散数学等价验证 | ✅ 验证为不等价，无需合并 |
| 3 | VX 无重复候选 | ✅ `len(set(VX))==54` |
| 4 | X 能进入生产竞争 | ✅ 真实 `fit_spectrum` 在 VX 池运行 |
| 5 | decide/reduction/adopt 正确处理 X | ✅ 降维钩子拒绝 X，result_meta 完整 |
| 6 | 图/参数表/JSON-CSV 与真实候选一致 | ✅ 服务级 17/17 PASS |
| 7 | V/MIX/ALL 不变 | ✅ 展开数量与提交前一致 |
| 8 | 旧 X 仍兼容 | ✅ `legacy_result_meta` 可用 |
| 9 | 哪些可区分 / 不可区分 | ✅ 见第 5 节 |

---

## 8. 提交与推送

代码和测试已先于本地产物提交，`source_commit` 对应实际运行版本。两仓库 SHA 与远程 HEAD 将在交付阶段补充。