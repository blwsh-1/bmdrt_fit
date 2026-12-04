# 2E 数据格式转换说明

- 源：`EISmeasurements/2E*.xlsx` 共 13 个，每个 9 个 sheet（电流密度 5…750 mA cm-2）。
- 产物：117 个 CSV，三列 `f_Hz,Zre,Zim`，直接给 `bmdrt.py auto` 用。
- Gamry 每个 sheet 的前 97 行是仪器元数据，阻抗谱在 `ZCURVE` 段；数字存成文本，已显式转 float。
- **虚部符号**：用同行 `Zmod`/`Zphz` 自检，统一写成真 Im Z（容性为负、高频感抗为正）。`imag_flipped=1` 表示原表是 -Z'' 约定。  
  |  |  |  |  
  | --- | --- | --- |
- 自检：相位最大误差 0.000221°，|Z| 最大相对误差 5.40e-06。
- 单位：Hz / Ω，无缩放；面积未归一化（AREA=1 cm2，仪器已按此给出）。
- `manifest.csv` 是每个 stem 与源文件 / sheet / 电流密度的对照表。
- 复现：`python convert_2e.py`

