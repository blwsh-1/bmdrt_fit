# P1 收尾 + P2 统一结果结构验证报告

日期：2026-12-14  
范围：P1 扩散参数索引修复 + P2 统一拟合结果元数据；不含 P3/P4，不跑 101/14 条全量。

---

## 1. 提交与完整 diff

| 仓库 | 基线 | 本次提交 | GitHub 远端复核 |
|---|---|---|---|
| `bmdrt_fit` | `4bbcbfa` | `c21d654 fix(P1+P2): unify result metadata and X signature indices` | `c21d654` |
| `LS-EIS` | `ab7fc8b` | `4189f94 fix(P1+P2): unify result metadata and X signature indices` | `4189f94` |

完整 diff：

- `reports/P1P2_FULL_DIFF_bmdrt_fit.diff`（2686 行）
- `LS拟合绿色版/reports/P1P2_FULL_DIFF_LS-EIS.diff`（2351 行）

绿色版 diff 不含 bayes/bmdrt UI；`circuit_draw.py` / `export_data.py` 的 LS 适配（`ls_circuit`/`ls_topo`）保留，未整文件覆盖。

---

## 2. P1：多起点诊断扩散索引修复

### 2.1 问题与修复

`_signature_diagnose()` 原先把 `special_arc`（K）当作扩散参数后缀查找 `sigmaK/RwsK/...`；但 `build_circuit` 对扩散元件独立编号，当前恒为 1。修复方式：

- 新增 `_x_signature_indices(model)`：特殊弧参数用 `special_arc`，扩散参数用 `diffusion_param_suffix()`，两者明确分离。
- 新增 `_x_canon(p, model)`：特殊弧原样保留，普通弧按 τ 降序重排。
- `canon` 覆盖断言：special + normal 索引必须恰好覆盖 `param_names` 一次；不完整或重复直接 `ValueError`。
- 未改 `SIG_CLUSTER_RWP_TOL=1.5`、`SIG_CLUSTER_DIST=0.45`、`SIG_CLUSTER_MIN_SIZE=2`，未改距离公式、聚类逻辑或任何冻结判据。

### 2.2 测试断言（K=1–4 × W/Ws/Wo × 3 拓扑 = 36 例）

每个案例逐项断言：

1. `covered_once`：规范化索引覆盖全部参数且无重复；
2. `n_canon == n_param`：规范化向量长度不变；
3. `diffusion_changes_only_one`：只改扩散参数时，规范化向量仅该一位变化；
4. `normal_swap_invariant`（K≥2）：交换两个普通弧的 (R,Q,n) 三元组后，规范化结果不变。

原始结果：`tools/x_signature_test_results.json`（两仓库各一份）。

原始输出摘录：

```text
PASS X-RSER-K2-ZARC-Wo K=2 RSER Wo sp=2 ds=1 n=9 cover=True diff=True swap=True
PASS X-RSER-K3-ZARC-W K=3 RSER W sp=3 ds=1 n=11 cover=True diff=True swap=True
PASS X-RSER-K4-ZARC-Wo K=4 RSER Wo sp=4 ds=1 n=15 cover=True diff=True swap=True
TOTAL 36 FAIL 0
```

两仓库均 `TOTAL 36 FAIL 0`。

---

## 3. P2：统一结果结构

### 3.1 权威结构

`fit_one()` 与 `fit_spectrum()` 新增 `result_meta`，旧字段全部保留（增量兼容）。字段：

`canonical_model`、`circuit_spec`、`topology`、`diffusion_type`、`K`、
`parameter_mapping`（`param_names` / `index` / `normal_arcs` / `special_arc` / `diffusion_params`）、
`convergence`、`decision`、`source_commit`、`fitting_config`。

- `source_commit` 来自 `BMDRT_FIT_COMMIT` 或 `git rev-parse HEAD`，进程内缓存。
- `fit_one` 写入 convergence；`fit_spectrum` 在 decide 后回填每个候选的 decision，并给顶层结果写入 chosen 的 meta。

### 3.2 消费端

- `circuit_draw.py`：优先读 `params['result_meta']['circuit_spec']`，旧结果退回 `params['spec']`；不再从模型名猜 X 特殊弧位置。
- `export_data.py`：汇总表与参数表新增统一元数据列（`canonical_model`、`circuit_spec`、`topology`、`diffusion_type`、`K`、`source_commit`、`legacy`）。
- `legacy_result_meta(model, params)`：旧 X 结果按显式 `legacy.param_map` 转成规范参数名；扩散参数不参与弧号重映射；旧 V 结果返回 `(原 params, None)`，不套 X 映射。

---

## 4. P2 端到端样例与原始断言

测试：`tools/test_result_meta.py`  
原始输出：`tools/test_result_meta_raw_output.txt`（55 行，54 条 PASS）  
结构化结果：`tools/test_result_meta_output.json`

| 模型 | K | 真实调用链 | 元数据字段 | 参数映射 | 电路图 spec | 导出表元数据列 |
|---|---:|---|---|---|---|---|
| `X-PALL-K1-ZARC-W` | 1 | `fit_spectrum` → chosen | 完整 | n=5 唯一 | `R + ((R\|Q)\|W)` | summary + params 均含 7 列 |
| `X-QSER-K2-ZARC-Ws` | 2 | `fit_spectrum` → chosen | 完整 | n=9 唯一 | `R + (R\|Q) + (R\|(Q+Ws))` | summary + params 均含 7 列 |
| `X-RSER-K4-ZARC-Wo` | 4 | `fit_spectrum` → chosen | 完整 | n=15 唯一 | `R + (R\|Q) + (R\|Q) + (R\|Q) + ((R+Wo)\|Q)` | summary + params 均含 7 列 |
| `V-K2-ZARC-W` | 2 | `fit_spectrum` → chosen | 顶层 meta 可用 | n/a | V 族常规图 | summary + params 均含 7 列 |

原始输出摘录：

```text
PASS X-PALL-K1-ZARC-W 字段完整 missing=[]
PASS X-PALL-K1-ZARC-W 参数映射唯一 n=5 index_unique=5
PASS X-QSER-K2-ZARC-Ws 特殊弧编号 sp=2 K=2
PASS X-RSER-K4-ZARC-Wo decision 已回填 {...}
PASS X-RSER-K4-ZARC-Wo 电路图消费 spec ... spec=R + (R|Q) + (R|Q) + (R|Q) + ((R+Wo)|Q)
PASS X-RSER-K4-ZARC-Wo summary 含统一元数据列 present=[...]
PASS X-RSER-K4-ZARC-Wo params 含统一元数据列 present=[...]
PASS X-RSER-K4-ZARC-Wo JSON 可序列化 json ok
TOTAL samples 4
```

两仓库均执行通过；绿色版输出见 `LS拟合绿色版/tools/test_result_meta_raw_output.txt`。

---

## 5. 旧结果兼容证据

用 `X-QSER-K2-ZARC-Ws` 的新结果反造旧结果（删 `result_meta`、参数名反转为旧名、spec 换回旧串），验证：

```text
PASS 旧 X 显式 legacy 映射 spec=R + (R|(Q+Ws)) + (R|Q)
PASS 旧 X legacy 字段完整 missing=[]
PASS 旧 X spec 保留 R + (R|(Q+Ws)) + (R|Q)
PASS 旧 X 参数映射唯一 n=9 index_unique=9
PASS 旧 X 兼容 params 含统一元数据列 present=[...]
PASS 旧 X 导出 circuit_spec 走 legacy export=R + (R|(Q+Ws)) + (R|Q) legacy=R + (R|(Q+Ws)) + (R|Q)
PASS 旧 V 不套 X 映射 legacy=None
PASS 旧 V 兼容 导出表存在 keys=['params', 'summary']
```

结论：旧 X 结果按 `legacy` 映射解释，旧 V 不被套用 X 编号；没有按新参数编号直接解释旧结果。

---

## 6. 未解决问题清单

1. `fit_spectrum_bayes()` / `fit_spectrum_bmdrt_auto()` 仍返回旧结构，未纳入本次 `result_meta`（本次范围是 LS 生产链；贝叶斯/全自动档在绿色版本就隐藏）。
2. 每个候选的 `decision` 是判决快照（chosen/winner/adopt/keep/gates），完整 `dec` 仍在顶层；未把全量 dec 复制进每个候选，避免结果体积膨胀。
3. 更早的历史 JSON（P1 之前且没有 `legacy` 元数据的归档文件）仍需单独迁移脚本；本次只保证模型元数据中的 legacy 映射与测试构造的旧结果可兼容。
4. 打包绿色版若无 `.git`，`source_commit` 会回退为 `unknown`；可用 `BMDRT_FIT_COMMIT` 环境变量显式注入。
5. `panel/` 仍混放研究/测试脚本，生产/实验/诊断目录分离（方案 §8）未做。
6. X 族 36 模型仍在研究注册目录；生产候选池收缩（方案 §4）与 P3/P4 验证未启动。

---

## 7. 范围确认

- 未修改 V/X/VX 候选池语义。
- 未修改冻结判据、BIC/RWP 阈值、adopt、降维、优化器、权重或参数边界。
- 未运行 101 条完整基准，未重跑 14 条 MoO₃ 数据。
- 未启动 P3/P4。
