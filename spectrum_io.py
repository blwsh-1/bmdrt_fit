"""EIS 谱表读取：文本表格 + xlsx，自动忽略无关文字。

## 为什么单独一个模块

`bm_real.load_spectrum` 原来是"按第一行猜表头 + 整行 float() 失败就丢"的
紧凑实现。真实仪器导出常见三类东西它会读错：

1. 表头前有实验元数据行（`Sample: xxx`, `Date: ...`）——第一行不是表头，
   列名全猜错，或分隔符探测因首 20 行列数不齐直接失败；
2. 单元格里带单位（`1.0 Hz`, `0.05 Ohm`）、Fortran D 指数（`1.2D-3`）；
3. xlsx（Gamry / 三维）导出——根本没有文本读取入口。

本模块只做**读表与列识别**，不做滤波、排序、去重、单位换算：那些仍由
`bm_real.load_spectrum` 负责，避免两处各写一套导致口径分叉。

## 边界

- 不猜物理：能识别 `f + (Zre,Zim)` 或 `f + (|Z|,phase)` 两类列组合，
  其余组合直接拒绝，不拿"看起来最像数字的三列"硬凑。
- 无关文字一律**跳过并计数**，不静默吞掉；计数会随 `notes` 返回并打印，
  让用户能核对"文件 300 行、读了 250 点"是不是合理。
- xlsx 用标准库 `zipfile`+`ElementTree` 读（沿用 `convert_3e.py` 的零依赖
  读法），不新增运行依赖；openpyxl 可用时作为读取失败后的兜底。
"""
from __future__ import annotations

import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

EXT_TEXT = (".csv", ".tsv", ".txt", ".dat", ".log", ".exp", ".z",
            ".imp", ".tab")
EXT_XLSX = (".xlsx", ".xlsm")
SUPPORTED_EXT = EXT_TEXT + EXT_XLSX

#: xlsx 资源预算（T14）。实测 12 MB 文件 / 解压 50 MB / 30 万单元格要 13.4 s、
#: 496 MB 堆——能跑完但代价过大，再大就会拖垮服务。这些阈值按"能容忍的上限"
#: 取，正常 EIS 表（几十 KB、几千行）离得很远，不会误伤。
XLSX_MAX_ZIP_MB = 64          # 压缩文件本身
XLSX_MAX_UNZIP_MB = 256       # 全部条目解压后合计
XLSX_MAX_SHEET_XML_MB = 96    # 所有 worksheet XML 合计（≈ 240 万单元格）
XLSX_MAX_SHEETS = 64

# xlsx（OOXML）命名空间
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"

# 允许：可选括号 + 数字（小数 / 科学计数 / Fortran D 指数）+ 可选单位后缀。
# 单位后缀只收字母与常见符号，**不含普通数字**，所以 "Sample 1" 不会
# 被误读成数字 1（它根本不以数字开头）。
_NUM_BODY = r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][+-]?\d+)?"
_CELL_RE = re.compile(
    rf"^\s*[\[\(]?\s*({_NUM_BODY})\s*[\]\)]?\s*"
    r"(?:[A-Za-z°µμΩΩ%²³¹·/^_\-\s]*)\s*$")
_NULLS = {"", "-", "--", "na", "n/a", "nan", "null", "none"}


@dataclass
class Parsed:
    """读表结果：只含原始数值与列信息，不含任何拟合语义。"""
    f: np.ndarray
    v1: np.ndarray                      # Zre 或 |Z|
    v2: np.ndarray                      # Zim 或 phase（原单位，未换算）
    kind: str                           # "Zre/Zim" | "|Z|/phase"
    names: list[str] = field(default_factory=list)
    phase_name: str = ""
    notes: list[str] = field(default_factory=list)


def _norm(s: Any) -> str:
    """列名归一（原 `bm_real._norm` 迁入）：去单位符号与空白，留字母数字和 | '。"""
    s = str(s).strip().lower()
    s = s.replace("Ω", "").replace("ω", "").replace("ohm", "")
    return re.sub(r"[^a-z0-9|']", "", s)


def _core(s: Any) -> str:
    """列名去掉括号里的单位后再归一。

    仪器导出常写 `Z'(Ohm.cm²)`、`Freq(Hz)`：直接 `_norm` 会得到
    `z'cm`、`freqhz`，前者认不出是 Zre（只能退到 |Z|/Phase，白丢一列），
    后者反而靠 `hz` 侥幸命中。先剥括号再归一，角色识别就干净了。
    单位本身另有用途（`Freq(kHz)` 定倍率、`Phase(deg)` 定度/弧度），
    所以**全名照旧保留**，只在认列角色时用 core。
    """
    return _norm(re.sub(r"\([^)]*\)", "", str(s)))


def _pick(names: list[str], cands: tuple[str, ...],
          contains: tuple[str, ...] = ()) -> int | None:
    for c in cands:
        if c in names:
            return names.index(c)
    for c in contains:
        for i, nm in enumerate(names):
            if c in nm:
                return i
    return None


_F_CANDS = ("f", "freq", "frequency", "hz", "fhz")
_F_CONTAINS = ("freq",)
_RE_CANDS = ("zre", "zreal", "re", "real", "z'", "zr", "z1")
_RE_CONTAINS = ("real", "zre")
_IM_CANDS = ("zim", "zimag", "im", "imag", "z''", "zi", "z2")
_IM_CONTAINS = ("imag", "zim")
_MAG_CANDS = ("|z|", "zmag", "zabs", "absz", "mag", "amplitude")
_MAG_CONTAINS = ("|z|", "mag")
_PH_CANDS = ("phase", "theta", "angle", "ang", "phz")
_PH_CONTAINS = ("phase",)


def phase_unit(ph, ph_name: str = "") -> str | None:
    """判相位列单位：全项目唯一口径（bm_real 主链路同规则），面板导入与
    fit_store 共用。此前 server 用 `max|ph|<=360 即度制`、fit_store 用 `>7
    才转`，弧度谱会被误当角度再转一遍（审查 T01，实测 Zre 偏差 6.6 Ω）。

    返回 'deg' / 'rad' / None（判不出）。优先级：列名标记 > 值域硬规则；
    判不出必须返回 None 让调用方提示用户，禁止静默猜——近纯阻谱的 3°
    和任何弧度值都 ≤ π，猜错会把 3° 变成 172°。
    """
    nm = str(ph_name or '').lower()
    if 'deg' in nm or '°' in nm or 'degree' in nm:
        return 'deg'
    if 'rad' in nm:
        return 'rad'
    arr = np.asarray(ph, float)
    mx = float(np.nanmax(np.abs(arr))) if arr.size else 0.0
    if mx > np.pi:      # 弧度制 |phase| 不可能超过 π → 只能是度
        return 'deg'
    return None


def cell_number(value: Any) -> float | None:
    """从单元格抽数字；不是纯数字（可带单位）就返回 None。"""
    if value is None:
        return None
    t = str(value).strip()
    if t.lower() in _NULLS:
        return None
    m = _CELL_RE.match(t)
    if not m:
        return None
    try:
        return float(m.group(1).replace("D", "e").replace("d", "e"))
    except ValueError:
        return None


def _read_text(path: Path) -> str:
    data = path.read_bytes()
    # 中文仪器导出常见 GBK；先严格解 utf-8-sig，失败再试 gbk，
    # 最后才 latin-1（永不失败）。避免 errors="ignore" 把元数据吞成乱码后
    # 误判成数据行。
    for enc in ("utf-8-sig", "gbk", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="ignore")


def _col_index(ref: str) -> int:
    m = re.match(r"([A-Z]+)", ref or "")
    if not m:
        return 0
    n = 0
    for ch in m.group(1):
        n = n * 26 + ord(ch) - 64
    return n - 1


def _sheet_paths(z: zipfile.ZipFile):
    names = set(z.namelist())
    rels = {}
    if "xl/_rels/workbook.xml.rels" in names:
        for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")):
            rels[r.get("Id")] = r.get("Target")
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    out = []
    for sh in wb.find(_NS + "sheets"):
        tgt = (rels.get(sh.get(_RNS + "id")) or "worksheets/sheet1.xml").lstrip("/")
        p = tgt if tgt.startswith("xl/") else "xl/" + tgt
        if p not in names:
            cand = [n for n in names if n.endswith(tgt.split("/")[-1])]
            if not cand:
                continue
            p = cand[0]
        out.append((sh.get("name") or "sheet", p))
    return out


def _shared_strings(z: zipfile.ZipFile) -> list[str]:
    p = "xl/sharedStrings.xml"
    if p not in z.namelist():
        return []
    return ["".join(t.text or "" for t in si.iter(_NS + "t"))
            for si in ET.fromstring(z.read(p)).findall(_NS + "si")]


def xlsx_budget(path: str | Path) -> list[str]:
    """读之前先按 zip 中央目录算预算，超了直接拒绝（T14）。

    只读目录、不解压：即使文件里是 300 MB 的全零 sheet，这一步也是毫秒级，
    不会先把内存吃光再报错。返回人话错误列表，空列表表示通过。
    """
    p = Path(path)
    errs: list[str] = []
    try:
        size = p.stat().st_size
    except OSError as e:
        return [f'无法读取文件大小：{e}']
    if size > XLSX_MAX_ZIP_MB * 1024 * 1024:
        errs.append(f'文件 {size / 1048576:.1f} MB 超过上限 {XLSX_MAX_ZIP_MB} MB')
        return errs                      # 已经确定拒绝，不必再开 zip
    try:
        with zipfile.ZipFile(p) as z:
            infos = z.infolist()
            total = sum(i.file_size for i in infos)
            if total > XLSX_MAX_UNZIP_MB * 1024 * 1024:
                errs.append(f'解压后合计 {total / 1048576:.1f} MB 超过上限 '
                            f'{XLSX_MAX_UNZIP_MB} MB（疑似压缩炸弹或超大表）')
            sheets = [i for i in infos
                      if re.match(r'xl/worksheets/sheet\d+\.xml$', i.filename)]
            if len(sheets) > XLSX_MAX_SHEETS:
                errs.append(f'{len(sheets)} 张工作表超过上限 {XLSX_MAX_SHEETS} 张')
            xml_bytes = sum(i.file_size for i in sheets)
            if xml_bytes > XLSX_MAX_SHEET_XML_MB * 1048576:
                errs.append(f'工作表 XML 合计 {xml_bytes / 1048576:.1f} MB 超过'
                            f'上限 {XLSX_MAX_SHEET_XML_MB} MB'
                            f'（约 {xml_bytes // 40 / 1e6:.1f} 百万单元格）')
    except zipfile.BadZipFile:
        errs.append('不是有效的 xlsx（zip 结构损坏或被加密）')
    except OSError as e:
        errs.append(f'打开 xlsx 失败：{e}')
    return errs


def _xlsx_sheets(path: Path) -> list[tuple[str, list[list[Any]]]]:
    """标准库读 xlsx：返回 [(sheet_name, rows)]，只取值、不读样式。"""
    with zipfile.ZipFile(path) as z:
        ss = _shared_strings(z)
        out = []
        for name, sp in _sheet_paths(z):
            root = ET.fromstring(z.read(sp))
            rows = []
            for row in root.find(_NS + "sheetData"):
                cells = {}
                for c in row.findall(_NS + "c"):
                    v = c.find(_NS + "v")
                    t = c.get("t")
                    if t == "s" and v is not None:
                        val = ss[int(v.text)]
                    elif t == "inlineStr":
                        val = "".join(x.text or "" for x in c.iter(_NS + "t"))
                    elif v is not None:
                        val = v.text
                    else:
                        val = None
                    cells[_col_index(c.get("r"))] = val
                if cells:
                    rows.append([cells.get(k) for k in range(max(cells) + 1)])
            out.append((name, rows))
        return out


def _xlsx_fallback(path: Path) -> list[tuple[str, list[list[Any]]]]:
    """标准库读不动时（极少见：非标准 zip / 加密）用 openpyxl 兜底。"""
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        out.append((ws.title, [list(r) for r in ws.iter_rows(values_only=True)]))
    wb.close()
    return out


def merge_duplicate_freq(f, zre, zim):
    """重复频率点按 bm_real / fit_store 同口径取平均（组内 mean）。

    三个内核原本就不一致：bm_real:213 与 fit_store:145 都是 ``np.unique`` +
    组内取平均，面板链路只 ``argsort`` 不去重——同一份文件在面板和命令行会
    得到不同的点权重，而且界面上看不出这件事（T13）。

    这里**保持首次出现顺序**（不重排，绘图顺序不变），只把同频点的阻抗取平均。
    返回 ``(f2, zre2, zim2, info)``，``info`` 含：
      n_in / n_out / dup_groups / merged_points / index_map
    ``index_map`` 是"原下标 → 新下标"，供 mask 重映射；无重复时是恒等映射。
    """
    f = np.asarray(f, float)
    zre = np.asarray(zre, float)
    zim = np.asarray(zim, float)
    n_in = int(f.size)
    index_map = np.arange(n_in, dtype=int)
    info = {'n_in': n_in, 'n_out': n_in, 'dup_groups': 0,
            'merged_points': 0, 'index_map': index_map}
    if n_in < 2:
        return f, zre, zim, info
    groups: dict[float, list[int]] = {}
    for i, v in enumerate(f.tolist()):
        groups.setdefault(v, []).append(i)
    if len(groups) == n_in:
        return f, zre, zim, info
    fu, zr, zi = [], [], []
    index_map = np.empty(n_in, dtype=int)
    for new_i, (v, idx) in enumerate(groups.items()):
        fu.append(v)
        zr.append(float(zre[idx].mean()))
        zi.append(float(zim[idx].mean()))
        index_map[idx] = new_i
    info.update(n_out=len(fu),
                dup_groups=sum(1 for idx in groups.values() if len(idx) > 1),
                merged_points=n_in - len(fu),
                index_map=index_map)
    return (np.asarray(fu, float), np.asarray(zr, float),
            np.asarray(zi, float), info)


def read_rows(path: str | Path, sheet: str | None = None
             ) -> tuple[list[list[Any]], bool, list[str]]:
    """返回 (rows, pre_split, notes)。文本行未切列；xlsx 行已切好。

    sheet：指定工作表名（N01）。多 sheet 仪器文件（如 Gamry 每档电流
    一张表）不指定时按数字行密度自动挑一张，并在 notes 里列出全部
    表名，让用户知道还能换哪张。"""
    p = Path(path)
    ext = p.suffix.lower()
    if ext not in SUPPORTED_EXT:
        raise ValueError(f"不支持的扩展名 {ext!r}；接受 {', '.join(SUPPORTED_EXT)}")
    notes: list[str] = []
    if ext in EXT_XLSX:
        bad = xlsx_budget(p)
        if bad:
            raise ValueError('xlsx 超出资源预算：' + '；'.join(bad)
                             + '。请先在 Excel 里另存为只含数据表的 CSV 再导入')
        try:
            sheets = _xlsx_sheets(p)
        except Exception:
            sheets = _xlsx_fallback(p)
        if not sheets:
            raise ValueError("xlsx 里没有可读取的 sheet")
        if sheet:
            want = str(sheet).strip().lower()
            hit = next((it for it in sheets
                        if it[0].strip().lower() == want), None)
            if hit is None:
                hit = next((it for it in sheets if want in it[0].lower()), None)
            if hit is None:
                raise ValueError(f"xlsx 里没有名为 {sheet!r} 的工作表，"
                                 f"可选：{[s for s, _ in sheets]}")
            notes.append(f"xlsx sheet={hit[0]!r}（用户指定，共 {len(sheets)} 张）")
            return hit[1], True, notes
        # 多 sheet 时不猜第一个，按"含 ≥3 个数字的行数"挑最像谱表的那张。
        def score(item):
            return sum(sum(cell_number(c) is not None for c in row) >= 3
                       for row in item[1][:500])
        name, rows = max(sheets, key=score)
        notes.append(f"xlsx sheet={name!r}（共 {len(sheets)} 张"
                     + (f"；可换：{[s for s, _ in sheets if s != name]}"
                        if len(sheets) > 1 else "") + "）")
        return rows, True, notes
    return [[ln] for ln in _read_text(p).splitlines()], False, notes


def _split(rows: list[list[Any]], pre_split: bool, delim: str | None):
    if pre_split:
        return [[str(c) if c is not None else "" for c in r] for r in rows]
    return [[c.strip() for c in r[0].split(delim)] if delim
            else r[0].split() for r in rows]


def _detect_delimiter(rows: list[list[Any]], pre_split: bool):
    if pre_split:
        return None
    best, best_key = ",", (-1, -1)
    for d in (",", "\t", ";", None):
        cells = _split(rows, False, d)
        score = sum(sum(cell_number(c) is not None for c in r) >= 3
                    for r in cells[:500])
        # 平手时优先"能给出更多数字"的那个，避免把 TSV 误判成空白分隔后
        # 把含空格的单位列切开。比较必须用同形状的 (score,total) 二元组——
        # 早先拿 score*100000+total 当 best_score 再和 score 比，量纲混了，
        # 后验的更好分隔符可能永远赢不了先到的那个。
        total = sum(sum(cell_number(c) is not None for c in r)
                    for r in cells[:500])
        if (score, total) > best_key:
            best, best_key = d, (score, total)
    if best_key[0] < 5:
        raise ValueError("找不到含 ≥3 个数字的数据行（前 500 行）："
                         "分隔符不被支持，或文件里没有谱数据")
    return best


def _find_header(cells: list[list[str]], max_rows: int = 400):
    """在前 max_rows 行里找列名行；要求同时认出频率列和一个阻抗列。

    N01：窗口原来只有 40 行，而 Gamry 导出的 ZCURVE 数据段表头在第
    90+ 行（前面整段是 RUN/OCV 元数据），40 行窗口够不着 → 退到
    「前三数值列」启发式抓到 OCV 段的 Pt 序号列当频率（0..55 含 0），
    13 个真实文件全部导入失败。放宽到 400 行，且搜索自上而下取
    第一个同时含频率列+阻抗列的行，普通文件行为不变。

    返回 (行号, 全名, core 名)：全名留单位（fscale / 相位单位），
    core 名只用于认列角色。
    """
    for i, row in enumerate(cells[:max_rows]):
        nm = [_norm(c) for c in row]
        core = [_core(c) for c in row]
        if _pick(core, _F_CANDS, _F_CONTAINS) is None:
            continue
        if (_pick(core, _RE_CANDS, _RE_CONTAINS) is not None
                or _pick(core, _MAG_CANDS, _MAG_CONTAINS) is not None):
            return i, nm, core
    return None, None, None


def parse(path: str | Path, sheet: str | None = None) -> Parsed:
    """读一份 EIS 谱，忽略无关文字，返回原始 f/v1/v2。"""
    rows, pre_split, notes = read_rows(path, sheet=sheet)
    delim = _detect_delimiter(rows, pre_split)
    cells = _split(rows, pre_split, delim)
    hi, names, core = _find_header(cells)

    cols: tuple[int, int, int] | None = None
    kind = "Zre/Zim"
    phase_name = ""
    if core:
        i_f = _pick(core, _F_CANDS, _F_CONTAINS)
        i_re = _pick(core, _RE_CANDS, _RE_CONTAINS)
        i_im = _pick(core, _IM_CANDS, _IM_CONTAINS)
        i_mag = _pick(core, _MAG_CANDS, _MAG_CONTAINS)
        i_ph = _pick(core, _PH_CANDS, _PH_CONTAINS)
        if i_f is not None and i_re is not None and i_im is not None:
            cols = (i_f, i_re, i_im)
        elif i_f is not None and i_mag is not None and i_ph is not None:
            cols = (i_f, i_mag, i_ph)
            kind = "|Z|/phase"
            phase_name = str(cells[hi][i_ph]).strip()
        else:
            notes.append("表头列名不全，退回按数值列位置读取（前三列）")
    if cols is None:
        for r in cells:
            nums = [j for j, c in enumerate(r) if cell_number(c) is not None]
            if len(nums) >= 3:
                cols = (nums[0], nums[1], nums[2])
                break
    if cols is None:
        raise ValueError("找不到可读的三列数据")

    start = (hi + 1) if hi is not None else 0
    f, v1, v2 = [], [], []
    skipped = 0
    for r in cells[start:]:
        if max(cols) >= len(r):
            skipped += 1
            continue
        vals = [cell_number(r[j]) for j in cols]
        if any(v is None for v in vals):
            skipped += 1
            continue
        f.append(vals[0]); v1.append(vals[1]); v2.append(vals[2])
    if not f:
        raise ValueError("按识别出的列取不到任何数字行")

    sep = ("xlsx 单元格直读" if pre_split
           else ("空白" if delim is None else repr(delim)))
    if hi is not None:
        notes.append(f"表头在第 {hi + 1} 行，分隔符={sep}"
                     + (f"；表头前 {hi} 行元数据/说明已忽略" if hi else ""))
        # 面积归一化单位必须说出来：工具只读数值，不做电极面积换算。
        # 静默按 Ohm 处理会让 Ohm·cm² 的谱和 Ohm 的谱被当成同一口径比较。
        if any(re.search(r"cm\s*[²2]", str(c), re.I) for c in cells[hi]):
            notes.append("列名含 cm²（面积归一化）：数值按文件原样使用，"
                         "本工具不做电极面积换算；与 Ohm 口径的谱不可直接比")
    else:
        notes.append(f"无表头，从第 1 个数据行起按前三列读取；分隔符={sep}")
    if skipped:
        notes.append(f"忽略 {skipped} 行无关文字/空行/非数字单元格")
    return Parsed(np.asarray(f, float), np.asarray(v1, float),
                  np.asarray(v2, float), kind, names or [], phase_name, notes)
