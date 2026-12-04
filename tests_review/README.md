# tests_review —— bmdrt_fit 测试排查复现脚本归档

对应《bmdrt_fit_测试排查报告.md》（2026-12-04，基线 commit 1d0a8d3）。

## 运行前提

- 破坏性用例（删除/清空/故障注入/并发）务必先在**测试副本**里跑：
  `git clone D:\bmdrt_fit D:\bmdrt_fit_test`，并把下面脚本里的
  `ROOT/D:\bmdrt_fit_test` 换成你的副本路径（脚本内均为绝对路径）。
- 解释器用项目验证环境：`D:\dmdrt\env\Scripts\python.exe -I`
  （numpy 2.2.6 / scipy / jax / numpyro / matplotlib / pandas）。
- 真实数据只读引用 `D:\bmdrt_fit\EISmeasurements`，脚本不写它。
- PowerShell 5.1 控制台显示中文会乱码：结果都写在同目录
  `*_report.txt / *_fix.txt` 里，用 UTF-8 打开看。

## 脚本 → 测试编号对照

| 脚本 | 覆盖 | 输出证据 |
| --- | --- | --- |
| test_unit.py | T01/T02/T04/T08/T11/T13（修复前复现） | unit_report.txt |
| test_bayes.py | T03 诊断丢弃（修复前复现） | bayes_report.txt |
| test_http.py | T05/T06/T09/T10/T12/T15/T18（起 8799 服务） | http_report.txt |
| test_http2.py | T07/T16/T14（起 8800 服务） | http2_report.txt |
| test_res.py | T14/T17 | res_report.txt |
| survey_real.py | N01 真实文件普查 | survey.txt |
| diag_parse2.py / diag_real.py | N01 定位 | diag2.txt / sheetdump.txt / zcurve*.txt |
| regression_ls.py | 修复前真实数据 LS 基线（N01 未修时崩溃，属预期） | — |
| _t01fix.py / _t01fs.py | T01 修复回归（server + fit_store 两路） | t01_fix.txt / t01_fs.txt |
| _t02fix.py / _t02auto*.py | T02 修复回归（mock/真实/自动决策） | t02_*.txt |
| _t03fix.py / _t03exp.py | T03 修复回归（诊断贯通+导出） | t03_fix.txt / t03_exp.txt |
| _t04fix.py | T04 并发时间线复测 | t04_fix.txt |
| _c5fix.py | T05-T07 端到端（起 8801 服务，含重启） | c5_fix.txt |
| _t08fix.py | T08 故障注入复测 | t08_fix.txt |
| _t0910.py / _t0910e.py | T09/T10 复测（逻辑级 + HTTP 级，起 8802） | t0910_fix.txt / t0910_e2e.txt |
| _n01fix.py / _n01fix2.py | N01 修复回归（13 文件导入 + 选表） | n01_fix.txt / n01_fix2.txt |
| _finale2c.py | 修复后真实数据全链路（导入→拟合→出图→导出，起 8803/8805） | final_e2e3.txt |

`_dump.py / _zh.py / _zc.py / _zc2.py / _gates.py` 是 N01 定位期的
xlsx 结构探针（输出 sheetdump/zhead/zcurve/gates 诸 txt），保留备查。

## 端口占用

8799–8805 若被上次异常退出的测试服务占用：
`netstat -ano | findstr :8801` 后结束对应 PID 再跑。
