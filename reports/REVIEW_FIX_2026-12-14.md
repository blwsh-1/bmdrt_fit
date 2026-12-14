# P1+P2 独立审查定点修订报告（2026-12-14）

只修复审查列出的 4 项问题，不扩大范围。未改冻结判据、候选池、优化器、权重、边界或拟合参数；未跑 101 条基准、14 条 MoO₃、36 模型全量拟合。

## 修订内容

### 1. 电路图真实消费 result_meta
- `server.py`（两仓库）：绘图分支把所选候选的 `result_meta` 注入传参视图（不复制/改写候选 params 本体），`draw_circuit` 优先读 `result_meta.circuit_spec`；旧结果无元数据时退回 `params.spec`。
- `test_result_meta.py`：`draw_ok()` 移除 `params.spec`、仅保留 `result_meta`，并断言视图里无 `spec`——若绘图回退去猜模型名/参数名会失败。

### 2. 旧 X 参数映射进入导出
- `export_data.py` 新增 `_legacy_param_map()` + `_canonical_params()`：统一参数读取/规范化。
  - 新结果（带 result_meta）原样返回；
  - 旧 X 按 `legacy.param_map`（旧名→规范名）映射参数值；
  - 旧 V / 非 X 不做任何重映射；
  - `spec` 是电路串元数据，剥离出参数列；
  - 只读不改，原始记录不原地修改。
- 参数列收集（pnames）与参数行取值共用 `_canonical_params`（norm_cache 同源）。
- **审查中发现并修复的存量缺陷**：`legacy_result_meta` 旧路径一直存在，但参数表行值此前直接用原始 `params`，旧 X 导出会出现「列是旧名、值是规范名」错位。现列名与行值同源于规范化结果。
- `x_family.legacy_param_map()` 补明确方向约定文档（旧名→规范名；旧特殊弧 1→新 K；扩散参数独立编号不随弧号）。
- 测试直接比对导出参数列名与数值 = `mapped` 规范名/值（逐参数 np.isclose），不再只检查 legacy 元数据存在；另断言无旧名泄漏、规范列齐全、原始记录未变。

### 3. 顶层 convergence 补齐
- `fit_spectrum` 顶层 `result_meta.convergence` 继承 chosen 候选的 convergence；顶层完整 `decision` 保留。
- 测试对 4 条样例同时断言顶层与候选级 convergence 相等、顶层 decision.chosen 正确。

### 4. 测试结果重新生成
- 代码先提交，再以提交后版本重跑定点测试，`source_commit` 与实际运行版本一致：
  - bmdrt_fit：`source_commit=64fbfe0…`（代码提交）
  - LS-EIS：`source_commit=7577e9e…`（代码提交）

## 提交

| 仓库 | 代码提交 | 测试产物提交 | 远端 HEAD |
|---|---|---|---|
| bmdrt_fit | `64fbfe0` | `74e05de` | `74e05de` |
| LS-EIS | `7577e9e` | `956a04f` | `956a04f` |

完整 diff：`reports/REVIEW_FIX_DIFF_bmdrt_fit.diff`、`LS拟合绿色版/reports/REVIEW_FIX_DIFF_LS-EIS.diff`（各 569 行）。

## 测试原始输出

- 主仓库 `tools/test_result_meta_raw_output.txt`：73 PASS，0 FAIL
  - 4 条生产调用链：X-PALL-K1-ZARC-W / X-QSER-K2-ZARC-Ws / X-RSER-K4-ZARC-Wo / V-K2-ZARC-W
  - 电路图：params.spec 已移除、spec 来自元数据、视图无 spec
  - 顶层 convergence 继承 chosen（4 例）、顶层 decision 完整（4 例）
  - 旧 X：导出 circuit_spec 走 legacy、无旧名泄漏、参数列名与数值与 mapped 完全一致（10 params）、规范列齐全、原始记录未变
  - 旧 V：不套 X 映射、导出不崩溃
- 绿色版 `tools/test_result_meta_raw_output.txt`：73 PASS，0 FAIL（同上）

## 回归（未重跑全量）

- `tools/x_family/x_tests.py`：92/92（含 36 项换序等价）
- `tools/test_x_signature_indices.py`：36/36（两仓库）
- `tools/test_drt_persistence_matching.py`：ALL PASS（两仓库）

## 改动文件

主仓库：`panel/server.py`、`panel/fit_engine.py`、`panel/export_data.py`、`panel/x_family.py`、`tools/test_result_meta.py` + 测试产物。
绿色版：`app/panel/` 同名 4 文件 + `tools/test_result_meta.py` + 测试产物（保留 ls_circuit/ls_topo/ls_kk 与 LS-only 面板差异，server.py 为定点补丁而非整文件覆盖）。

## 未解决问题

1. `fit_spectrum_bayes()` / `fit_spectrum_bmdrt_auto()` 尚未纳入 `result_meta`
2. 更早的归档 JSON 若无 `legacy` 元数据，仍需迁移脚本
3. 打包绿色版无 `.git` 时需注入 `BMDRT_FIT_COMMIT`
4. `panel/` 研究脚本混放、生产候选池收缩、P3/P4 未做

完成后停止，等待复审。