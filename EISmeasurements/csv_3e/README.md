# 3E 数据格式转换说明

- 源：`EISmeasurements/3E data/*.xlsx` 共 23 个，每个 6 个 sheet（电流密度 ±5/50/100/150/200/300 mA cm-2；HER 为负、OER 与 full electrolysis cell 为正）。
- 产物：138 个 CSV，三列 `f_Hz,Zre,Zim`，直接给 `bmdrt.py auto` 用；每条 67 点、100 kHz → 0.1 Hz（6 个数量级）。
- 电极分布：HER 42 条、OER 48 条、full cell 48 条。

## 与 2E 的差别

- 2E 是 Gamry 原始导出：每个 sheet 前 97 行仪器元数据，阻抗谱在 `ZCURVE` 段；3E 已是整理好的 9 列简表（第 1 行即表头）：
  `Frequency(Hz) | -Phase(°) | Time(s) | Z(Ω) | Z'(Ω) | -Z''(Ω) | Index | Idc(A) | Vdc(V)`。
- 部分 3E 文件的 Ω 在表头退化为 `?`（早期 ANSI 导出），只影响单位文字，数值列不受影响。
- 3E 的 |Z| 峰值范围 0.231–17.2 Ω，明显大于 2E（约 0.02–0.2 Ω），属三电极半电池 / 全电解池与两电极体系的差别，未做任何缩放。
- 本脚本用标准库 `zipfile`+`ElementTree` 读 xlsx，零第三方依赖（当前环境无 openpyxl，pip 源不可用），复现不需要装包。

## 符号与自检

- **虚部符号**：列名 `-Z''` / `-Phase` 都是取过负号的量，真 `Im Z = -F 列`、`φ = -B 列`，统一写成**真 Im Z**（容性为负、高频感抗为正），与 `csv_2e` 完全一致。
- 判定口径与 2E 略有差别：2E 靠相位列比大小选约定（差值 ≥5° 才翻），3E 列名已明确写出 `-Z''`，故以列名为准，相位自检只做一致性校验（若所选约定残差明显大于另一约定则报错）。原因是 `3E-1 HER -300 mA cm-2` 整谱相位仅 ±10°、残差 4.32°，照搬 2E 的 5° 裕度会把高频感抗翻反。
- 自检结果：138/138 个 sheet 需要翻号；相位最大误差 2.59e-07°，|Z| 最大相对误差 2.18e-09。
- 单位：Hz / Ω，无缩放（fscale=1, zscale=1），面积未归一化；电流密度只在文件名 / manifest 里，不参与拟合。
- `manifest.csv` 前 17 列与 `csv_2e/manifest.csv` 同名同序；末尾 4 列（`electrode`, `exp`, `idc_A_mean`, `vdc_V_mean`）是 3E 特有工况，按列名读取的下游脚本不受影响。
- 复现：`python convert_3e.py`（`--check` 只报告不写文件）
