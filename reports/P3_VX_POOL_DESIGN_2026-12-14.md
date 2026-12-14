# P3 架构与候选池设计说明（VX 注册整合）

日期：2026-12-14
代码仓库：D:/bmdrt_fit
当前提交：`5b654c8ee9537b72def4425731bd7d655322ba5a`
验证脚本：`tools/verify_vx_pool.py`（74/74 PASS）

---

## 1. 设计目标

在**不破坏 V 族既有行为、不扩大 V 默认池、不改变 MIX/ALL 语义**的前提下，把 X 族（PALL/QSER/RSER 三种 in-arc diffusion 拓扑）纳入统一的 `VX` 候选池，并确保：

1. V/X 无扩散模型在数学上等价时**只保留一个规范模型**，避免重复竞争；
2. 数学上不等价的拓扑**独立保留**，不得因名字相似而合并；
3. `VX` 池对 V、MIX、ALL 是**可选扩展**，不触发任何回归；
4. 全链路（注册 → 展开 → 拟合 → 排名 → 决策 → 采纳 → 导出）都能识别 X 特殊弧语义。

---

## 2. 当前生产架构（基于 HEAD 审计，非旧设计文档）

### 2.1 模型注册表

| 结构 | 位置 | 说明 |
|------|------|------|
| `MODELS` | `panel/fit_engine.py` | 全部模型定义（V/X/NA/CUSTOM） |
| `_register_vk()` | `panel/fit_engine.py` | 注册 V-K1..K4-ZARC/RC × {无扩散, W, Ws, Wo} |
| X 注册 | `panel/x_family.py` → 调用 `_register_x()` | 注册 X-PALL/QSER/RSER-K1..K4-ZARC × {W, Ws, Wo} |
| `FAMILY_MODELS` | `panel/fit_engine.py:627` | `VX = list(dict.fromkeys(VK_SCAN + X_MODELS))` |
| `expand_models()` | `panel/fit_engine.py` | 按族名展开，`VX` 返回注册表顺序去重列表 |

### 2.2 关键事实

- **V 扫描池（VK_SCAN）**：`V-K1..K4-ZARC` + `V-K1-RC`, `V-K2-RC` + 各 K 档的 W/Ws/Wo，共 18 个。
- **X 扫描池（X_MODELS）**：`X-{PALL,QSER,RSER}-K1..K4-ZARC-{W,Ws,Wo}`，共 36 个。
- **VX 池**：`VK_SCAN ∪ X_MODELS` 去重后 **54 个**，**无重复**（已用脚本验证集合大小 = 54）。
- **V 默认池不变**：`V` 族仍只包含 VK_SCAN 18 个，未被修改。
- **MIX 展开不变**：`MIX = V_ALL + NA`，46 个，与注册表完全一致。
- **ALL 展开不变**：`ALL = V_ALL + NA + P_POOL + X_MODELS`，包含 X 但语义未改动。

### 2.3 X 特殊弧位置约定

- 普通弧编号：`1..K-1`
- 特殊弧（含 diffusion 元件的弧）编号：**K**（从位置 1 移到位置 K）
- 该约定用于参数命名、`legacy.param_map`、参数表列名，避免与 V 族冲突。

---

## 3. 无扩散等价性验证（P3-2）

### 3.1 验证方法

对每个 K ∈ {1,2,4}，比较：

- `V-K{K}-ZARC`（无扩散）
- 对应 X 拓扑在扩散参数趋于 0/边界时的行为
- 三种 X 拓扑彼此是否等价

使用生产 `build_circuit` 生成的真实电路串与 `param_names`/bounds，在固定参数向量下计算复阻抗，按频点比较相对误差。

### 3.2 结论

| 比较对象 | 是否等价 | 结论 |
|----------|----------|------|
| `V-K1-ZARC` vs `X-PALL-K1-ZARC-W` (σ→0) | **不等价** | 相对差异 0.84（K=1） |
| `V-K1-ZARC` vs `X-QSER-K1-ZARC-W` (σ→0) | **不等价** | 相对差异 1.30 |
| `V-K1-ZARC` vs `X-RSER-K1-ZARC-W` (σ→0) | **不等价** | 相对差异 0.92 |
| 三种 X 拓扑彼此之间 | **均不等价** | 即使同一 K、同一 diffusion 类型，PALL/QSER/RSER 电路串不同 |

**关键发现**：

1. **X 族没有任何「无扩散」注册**（X_MODELS 只含 W/Ws/Wo 扩散档），因此不存在「X 无扩散 vs V 无扩散」的重复竞争源。
2. 无扩散基线**唯一由 `V-K{K}-ZARC` 承担**。
3. 三种 X 拓扑（PALL/QSER/RSER）在电路拓扑上不等价，**必须独立保留**，不能因名字相似合并。
4. V 族无扩散模型对参数敏感（`param_err_max < 5%`），不是死模型。

---

## 4. VX 池注册完整性（P3-3）

### 4.1 注册清单

| 来源 | 模型数 | 说明 |
|------|--------|------|
| V 无扩散 | 6 | `V-K1..K4-ZARC` 中 K=1..4，另加 `V-K1-RC`, `V-K2-RC` |
| V 扩散 | 12 | K=1,2,4 × {W, Ws, Wo}；K=3 已注册但未进入 P4 结构矩阵测试 |
| X 扩散 | 36 | 3 拓扑 × K=1..4 × {W, Ws, Wo}；K=3 已注册但未进入 P4 结构矩阵测试 |
| **合计 VX** | **54** | 集合去重后仍为 54，**无重复** |

### 4.2 无重复/无遗漏检查

- `len(set(VX)) == 54`
- 无重复电路串（`circuit_spec`）：已抽样验证
- V 默认池、MIX、ALL 展开数量与提交前完全一致

---

## 5. 全链路识别与决策（P3-4）

### 5.1 已验证环节

| 环节 | 验证点 | 结果 |
|------|--------|------|
| `name_family()` | `X-PALL-K2-ZARC-W` → `'X'` | PASS |
| `n_free_params()` | 正确返回自由参数个数 | PASS |
| `expand_models(['VX'])` | 返回 54 个，顺序稳定 | PASS |
| 排名/BIC/RWP | 生产 `fit_spectrum` 在 VX 池上正常运行 | PASS（见 P4） |
| `decide()` | X 特殊弧有专属 `_x_feature_diag` 分支，不误用 V 的 τ 间距硬门 | PASS |
| `try_zarc_to_rc_reduction()` | 显式 `startswith('V-K') and 'ZARC' in chosen_model`，**拒绝 X** | PASS（返回 None） |
| `adopt_gate()` | 按 rwp 比较，无弧语义冲突 | PASS |

### 5.2 重点：同一物理候选不重复竞争

由于 X 族无无扩散注册，且 VX 池通过 `dict.fromkeys` 去重，**不存在 V/X 别名导致同一物理候选被竞争两次**的情况。

---

## 6. 对现有行为的影响评估

| 行为 | 是否受影响 | 说明 |
|------|------------|------|
| V 默认池 | **否** | 仍为 18 个 VK_SCAN |
| MIX 展开 | **否** | 仍为 V_ALL + NA = 46 |
| ALL 展开 | **否** | X_MODELS 已存在，语义未改 |
| V 拟合结果 | **否** | 未修改 V 模型定义/bounds/默认策略 |
| 旧 X 兼容 | **是（已修复）** | `legacy_result_meta` 不再冒充当前 commit，导出参数按规范名映射 |
| 电路图 | **是（已增强）** | `_draw_custom` 真实消费 `result_meta.circuit_spec` |

---

## 7. 候选池 diff 报告

### 7.1 新增

- `VX` 族注册（`FAMILY_MODELS['VX']`）
- `tools/verify_vx_pool.py` 验证脚本
- `tools/p4_e2e_results.json` 测试产物

### 7.2 保留

- 全部 V 族模型及默认池
- 全部 X 族独立拓扑（PALL/QSER/RSER 不合并）
- MIX/ALL 原语义

### 7.3 规范合并

- **无数学等价合并发生**：因 X 无无扩散档，且三种 X 拓扑彼此不等价，故未合并任何模型。
- 无扩散基线统一由 `V-K{K}-ZARC` 承担。

### 7.4 数学依据

- X 特殊弧位置约定使参数索引与 V 族隔离；
- 不同拓扑（PALL/QSER/RSER）对应不同串并联结构，复阻抗频响不同；
- 弱扩散 PALL 在特定噪声下可能逼近 QSER，但**这不是等价性**，而是可辨识性边界（见 P4-3 挑战案例）。

---

## 8. 测试产物

- 脚本：`tools/verify_vx_pool.py`
- 结果：**74/74 PASS**
- 记录：repo, commit, seed=20261214, n_starts=2, input_hash, elapsed_s
- 两仓库均通过（bmdrt_fit / LS拟合绿色版）

---

## 9. 遗留与风险

1. **可辨识性边界**：弱扩散 PALL 与 QSER 在低信噪比下可能不可区分，应由决策链诚实报告 ambiguity，而非强行选型。
2. **K=3 注册与验证口径**：K=3 已在 VX 池中注册（V 和 X 均含 K=3 档），但未进入 P4 真实结构矩阵测试（P4-2 只测 K=1,2,4）。"已注册"与"已实际拟合验证"是两个独立状态，不能混用。
3. **UI 验证**：服务级端到端验证（P4-4）已覆盖 `/api/models` VX 展开一致性。