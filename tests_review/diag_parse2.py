# -*- coding: utf-8 -*-
"""诊断真实仪器 xlsx：结构、逐段计时、完整 traceback。"""
import base64
import sys
import time
import traceback
import zipfile
from pathlib import Path

ROOT = Path(r"D:\bmdrt_fit_test")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "panel"))

OUT = ROOT / "tests_review" / "diag2.txt"
lines = []


def log(s):
    lines.append(str(s))
    print(s, flush=True)


fp = sorted(Path(r"D:\bmdrt_fit\EISmeasurements").glob("*.xlsx"))[0]
log(f"file: {fp.name}")

with zipfile.ZipFile(fp) as z:
    names = z.namelist()
    sheets = [n for n in names if n.startswith("xl/worksheets/sheet")]
    log(f"zip parts: {len(names)}, worksheet parts: {len(sheets)}")
    log(f"uncompressed total: {sum(i.file_size for i in z.infolist()) / 1e6:.2f} MB")
    sizes = sorted((i.filename, i.file_size) for i in z.infolist())
    for n_, s_ in sizes[-6:]:
        log(f"  big part: {n_} {s_ / 1e6:.2f} MB")
    # 看 workbook 里声明的 sheet 名
    try:
        wb = z.read("xl/workbook.xml").decode("utf-8", "replace")
        import re
        sheet_names = re.findall(r'<sheet name="([^"]+)"', wb)
        log(f"declared sheets: {len(sheet_names)} -> {sheet_names[:8]}")
        # 第一个 sheet 头部内容
        first = min(sheets, key=lambda x: len(x))
        xml = z.read(first).decode("utf-8", "replace")
        log(f"first sheet xml len: {len(xml)}")
        log(f"first sheet head: {xml[:400]}")
    except Exception as e:
        log(f"workbook read err: {e}")

import spectrum_io  # noqa: E402

t0 = time.time()
try:
    p = spectrum_io.parse(fp)
    log(f"parse OK in {time.time() - t0:.1f}s kind={p.kind} n={p.f.size}")
    log(f"  names={p.names[:8]} notes={p.notes}")
except Exception:
    log(f"parse EXC after {time.time() - t0:.1f}s:\n{traceback.format_exc()}")

import server  # noqa: E402

item = {"name": fp.name,
        "b64": base64.b64encode(fp.read_bytes()).decode(),
        "zim_sign": "auto"}
t0 = time.time()
out = server._parse_upload(item)
log(f"_parse_upload in {time.time() - t0:.1f}s -> {out}")

OUT.write_text("\n".join(lines), encoding="utf-8")
