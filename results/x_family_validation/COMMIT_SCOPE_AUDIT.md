# X 族提交范围审查（commit 7543953）

本说明针对一个交付风险：X 族提交 `7543953` 直接基于 `a51786a`，而工作树中 X 工作开始前已存在一批未提交改动。由于 `panel/panel.html` 与 `panel/server.py` 是整文件 add，提交 diff 中包含大量非 X 改动。本文件逐项说明范围、原因与影响，供审查判断。

## 1. 逐文件范围核对

| 文件 | 提交 diff | X 相关部分 | 非 X 部分 |
|---|---|---|---|
| `panel/x_family.py` | 195 行新增 | 全部（新文件） | 无 |
| `panel/fit_engine.py` | +202 / -66 | 基本全部：X 导入、`FAMILY_OF_PREFIX`、36 模型注册、`FAMILY_MODELS`/`FAMILY_VISIBLE`/`FAMILY_LABELS`、`fit_one` 电路串、τ/诊断函数的 `model` 参数、`decide` 的 X 专属诊断、`fit_spectrum` 分组剪枝与 V seed 固定 | 无实质混入 |
| `panel/export_data.py` | +2 / -1 | 全部（三条 X 前缀族标签） | 无 |
| `panel/panel.html` | +961 / -90 | 约 4 个 hunk：`FAMILY_NOTES` 的 X/VX 说明、`FAM_ORDER` 增加 X/VX、`FAM_SHORT`、候选标签 `[X]` 与族说明显示 | 其余约 40 个 hunk：窗口标题图标、顶栏压缩、原始数据点表、绘图工具条、可视化电路搭建器、图例编辑、真进度条、自定义电路即时校验、WebView2 壳按钮等 |
| `panel/server.py` | +312 / -59 | 1 个 hunk：`/api/models` 导入 `name_family` 并增加 X 命名说明与 `τ_form` 非物理声明 | 其余约 29 个 hunk：惰性 pyplot、RLock、子进度回调、图例改名、sourceid 电路图、`/api/custom/check`、`/api/set_points` 等 |
| `tools/x_family/`、`results/x_family_validation/` | 全部新增 | 全部 | 无 |

按 hunk 统计：`panel.html` 44 个 hunk 中仅 3–4 个含 X 关键字；`server.py` 30 个 hunk 中仅 1 个含 X 关键字。

## 2. 为什么不能简单剥成「基线 + 仅 X」

`panel.html` 的 X 面板代码直接调用 `famChecked()`（三族勾选框）与既有 UI 结构。核对结果：

- `git show a51786a:panel/panel.html | grep -c famChecked` → 0
- `git show 7543953:panel/panel.html | grep -c famChecked` → 6

即 `famChecked()` 由 X 工作之前的工作树改动引入。`fillModels()` 的 X 接入就是对既有勾选逻辑的增量修改；若把 X 改动单独套到 `a51786a` 基线上，这段代码无法工作，且已通过的 10/10 端到端验证（族选择、拟合、候选表、电路图、会话保存/重载）不再对应实际交付代码。因此本轮保留整文件提交，没有重建一个未经验证的「基线 + X」版本。

`server.py` 的 X 改动在技术上可以单独剥出，但 `panel.html` 不能；为一个提交拆出 halves 会使两端版本不一致，故一并保留并在本文件中显式标注。

## 3. 对 V 族约束的核对

以下结论来自 `git diff a51786a..7543953 -- panel/fit_engine.py` 与 56/56 注册测试、8 条真实谱零回归报告：

- 冻结阈值常量（`KAGGR_GAP`、`USURP_GAMMA`、`SIG_CLUSTER_DIST` 等）未改；函数签名只增加可选 `model=None` 参数。
- `FAMILY_MODELS['V']`、`VK_SCAN`、`P_POOL` 未改；`V` 仍是默认族。
- `ALL` 显式增加 X：`VK_SCAN + NA_NESTED + P_POOL + X_MODELS`；`ALL` 仍非默认入口。
- `MIX` 语义未扩大。
- `FAMILY_VISIBLE` 由 `('V','NA','MIX','P','ALL')` 扩为 `('V','NA','MIX','P','X','VX','ALL')`。
- X 未注册 L 变体；`auto_L` 仍只在候选池全为 V-K* 无 L 时补 V-K*-L。
- X 不进入 V 专用 ZARC→RC 降维钩子。
- 8 条真实谱上同一 V 模型的 RWP_w / BIC 差异 0 处。

## 4. 结论与建议

- `7543953` 中 X 功能本身完整且已验证；混入的 `panel.html` / `server.py` 改动是 X 工作前工作树中的既有改动，不是 X 任务新引入的判据改动。
- 若审查要求提交历史按任务严格隔离，需要先重建并重新验证「基线 + X」面板版本（端到端用例必须重跑），不能只改 diff。
- 该提交目前仅在本地仓库，未推送 GitHub。推送与否等待明确指示。
