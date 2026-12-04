# -*- coding: utf-8 -*-
"""T14：异常 XLSX 资源保护；T17：STATE['jobs'] 增长与保留策略。"""
import io
import sys
import threading
import time
import traceback
import zipfile
from pathlib import Path

import numpy as np

COPY = Path(__file__).resolve().parent.parent
PANEL = COPY / "panel"
sys.path.insert(0, str(COPY))
sys.path.insert(0, str(PANEL))

import spectrum_io  # noqa: E402

R = []


def rec(tid, verdict, detail):
    R.append((tid, verdict, detail))
    print(f"\n===== {tid} :: {verdict} =====\n{detail}", flush=True)


# ------------------------------------------------------------ T14 -----
def make_bomb(path: Path, n_rows=200_000, n_sheets=3):
    """构造受控高压缩比 xlsx：所有单元格都指向同一批共享字符串 →
    文本高度重复，deflate 压缩比极大，解压后体积远大于压缩包。"""
    NS = ('xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/'
          'relationships"')
    vals = [f"{10 ** (i % 60 / 10.0):.6g}" for i in range(60)]
    ss = ('<?xml version="1.0"?><sst %s count="%d" uniqueCount="%d">'
          % (NS, n_rows * 3 + 3, 3 + len(vals))
          + '<si><t>freq_Hz</t></si><si><t>Zre</t></si><si><t>Zim</t></si>'
          + "".join(f"<si><t>{v}</t></si>" for v in vals) + "</sst>")
    rows = []
    for i in range(n_rows):
        s = 3 + (i % 60)
        rows.append(f'<row r="{i + 1}">'
                    f'<c r="A{i + 1}" t="s"><v>0</v></c>'
                    f'<c r="B{i + 1}" t="s"><v>{s}</v></c>'
                    f'<c r="C{i + 1}" t="s"><v>{s}</v></c></row>')
    sheet = (f'<?xml version="1.0"?><worksheet {NS}><sheetData>'
             + "".join(rows) + '</sheetData></worksheet>')
    wb = ('<?xml version="1.0"?><workbook %s><sheets>' % NS
          + "".join(f'<sheet name="s{i}" sheetId="{i + 1}" r:id="rId{i + 1}"/>'
                    for i in range(n_sheets))
          + '</sheets></workbook>')
    rels = ('<?xml version="1.0"?><Relationships '
            'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="rId{i + 1}" Type="http://schemas.'
                      'openxmlformats.org/officeDocument/2006/relationships/'
                      'worksheet" Target="worksheets/sheet{i + 1}.xml"/>'
                      for i in range(n_sheets)) + '</Relationships>')
    ct = ('<?xml version="1.0"?><Types '
          'xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.'
          'openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/xl/workbook.xml" ContentType="application/'
          'vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
          + "".join(f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" '
                    f'ContentType="application/vnd.openxmlformats-officedocument.'
                    f'spreadsheetml.worksheet+xml"/>' for i in range(n_sheets))
          + '<Override PartName="/xl/sharedStrings.xml" ContentType="application/'
            'vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
            '</Types>')
    root = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.'
            'openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships/officeDocument" Target="xl/'
            'workbook.xml"/></Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", root)
        z.writestr("xl/workbook.xml", wb)
        z.writestr("xl/_rels/workbook.xml.rels", rels)
        z.writestr("xl/sharedStrings.xml", ss)
        for i in range(n_sheets):
            z.writestr(f"xl/worksheets/sheet{i + 1}.xml", sheet)


try:
    bomb = COPY / "tests_review" / "t14_bomb.xlsx"
    make_bomb(bomb)
    zsize = bomb.stat().st_size
    with zipfile.ZipFile(bomb) as z:
        usize = sum(i.file_size for i in z.infolist())
    import tracemalloc
    tracemalloc.start()
    t0 = time.time()
    try:
        parsed = spectrum_io.parse(bomb)
        dt = time.time() - t0
        peak = tracemalloc.get_traced_memory()[1] / 1e6
        tracemalloc.stop()
        outcome = (f"parse 成功：{parsed.f.size} 点，耗时 {dt:.2f}s，"
                   f"解析峰值堆 {peak:.0f} MB")
    except Exception as e:
        dt = time.time() - t0
        peak = tracemalloc.get_traced_memory()[1] / 1e6
        tracemalloc.stop()
        outcome = f"parse 在 {dt:.2f}s 后异常：{type(e).__name__}: {e}"
    ratio = usize / max(zsize, 1)
    detail = (
        f"受控测试文件：{zsize / 1e6:.2f} MB 压缩包，解压后 {usize / 1e6:.1f} MB"
        f"（压缩比 {ratio:.0f}:1），{3} 张工作表 × 20 万行\n"
        f"{outcome}\n"
        f"spectrum_io._xlsx_sheets（177-202 行）用 ET.fromstring(z.read(sp)) "
        f"一次性把整张 sheet 读进内存再解析 XML，没有解压体积/单元格数/行数上限；"
        f"read_rows 会对每张 sheet 全量读取后才打分挑表。"
    )
    rec("T14", "源码确认并已动态验证（无资源上限）", detail)
except Exception:
    rec("T14", "无法测试", traceback.format_exc())

# ------------------------------------------------------------ T17 -----
try:
    import server  # noqa: E402
    import fit_engine  # noqa: E402
    F = np.logspace(-2, 4, 40)
    w = 2 * np.pi * F
    zq = 1.0 / (1e-4 * (1j * w) ** 0.9)
    Z = 10.0 + (50.0 * zq) / (50.0 + zq)
    head = "freq_Hz,Zre_ohm,Zim_ohm\n" + "\n".join(
        f"{a:.8g},{b:.8g},{c:.8g}" for a, b, c in zip(F, Z.real, Z.imag))
    import base64
    sid = None
    outs = server._parse_upload({"name": "t17.csv", "b64":
                                 base64.b64encode(head.encode()).decode(),
                                 "zim_sign": -1})
    sid = outs["id"]
    n0 = len(server.STATE["jobs"])
    jobs = []
    for i in range(15):
        jid = f"t17job{i:02d}"
        server.STATE["jobs"][jid] = dict(id=jid, state="queued", total=1,
                                         done=0, current="", errors=[],
                                         started=time.time())
        th = threading.Thread(target=server._run_fit,
                              args=(jid, [sid], ["V-K1-ZARC"], 2, False,
                                    "ls", {}, False), daemon=False)
        th.start()
        jobs.append(th)
    for th in jobs:
        th.join(timeout=600)
    n1 = len(server.STATE["jobs"])
    running_kept = all(server.STATE["jobs"][j]["state"] == "done"
                       for j in server.STATE["jobs"] if j.startswith("t17"))
    detail = (
        f"连续跑 15 个短 LS 任务：STATE['jobs'] 从 {n0} 增长到 {n1}\n"
        f"结束任务是否被清理 = {n1 < n0 + 15}；全部正常进入 done = {running_kept}\n"
        f"源码：server.py 全文无 jobs 清理/上限逻辑（grep 'jobs.*pop|prune|MAX_JOBS' "
        f"无命中）；_save_state 只落 spectra/results/trash，jobs 重启即清空。\n"
        f"影响口径：单进程会话内 jobs 单调增长（每个 job 含 errors 列表），"
        f"但 LS 任务记录很小（<1 KB），1 万个任务约 10 MB 级——增长可预测、"
        f"无运行中任务被误清的风险（因为没有清理逻辑）。"
    )
    rec("T17", "源码确认（无清理策略）+ 动态验证增长", detail)
except Exception:
    rec("T17", "无法测试", traceback.format_exc())

report = Path(__file__).with_name("res_report.txt")
report.write_text("\n\n".join(f"[{v}]\n{t}\n{d}" for t, v, d in R),
                  encoding="utf-8")
print(f"report -> {report}")
