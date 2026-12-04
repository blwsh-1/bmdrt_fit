# -*- coding: utf-8 -*-
"""T14：异常 XLSX 的资源预算。

三个受控样本（全部在临时目录现造，不碰真实数据）：
  1) 正常小表（openpyxl 5×5）        → 应正常解析
  2) 压缩炸弹式大表（单个 sheet XML 声明 300 MB 全零）→ 应被预算拒绝，
     且耗时为毫秒级、进程内存不涨（证明"没解压就拒"）
  3) 70 张工作表                       → 应被表数上限拒绝

用法：python -X utf8 -I tests_review/_t14fix.py <目标仓库目录>
"""
import ctypes
import io
import sys
import tempfile
import time
import zipfile
from ctypes import wintypes
from pathlib import Path

TARGET = sys.argv[1] if len(sys.argv) > 1 else '.'
sys.path.insert(0, TARGET)
import spectrum_io  # noqa: E402


def rss_mb():
    class PMC(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD),
                    ('PeakWorkingSetSize', ctypes.c_size_t),
                    ('WorkingSetSize', ctypes.c_size_t),
                    ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                    ('PagefileUsage', ctypes.c_size_t),
                    ('PeakPagefileUsage', ctypes.c_size_t)]
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    ctypes.windll.psapi.GetProcessMemoryInfo(
        ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    return pmc.WorkingSetSize / 1048576


def make_good(p):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(['freq_Hz', 'Zre_ohm', 'Zim_ohm'])
    for i in range(5):
        ws.append([1e4 / (10 ** i), 10.0 + i, -1.0 - i])
    wb.save(p)


def make_bomb(p, mb=300):
    """声明 300 MB 的 sheet XML，实际压缩后很小 —— 经典压缩炸弹形状。"""
    with zipfile.ZipFile(p, 'w', zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        z.writestr('[Content_Types].xml',
                   '<?xml version="1.0"?><Types xmlns="http://schemas.'
                   'openxmlformats.org/package/2006/content-types"/>')
        with z.open('xl/worksheets/sheet1.xml', 'w') as fh:
            chunk = b'\0' * (4 << 20)
            for _ in range(mb // 4):
                fh.write(chunk)


def make_many(p, n=70):
    with zipfile.ZipFile(p, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml', '<Types/>')
        for i in range(n):
            z.writestr(f'xl/worksheets/sheet{i}.xml',
                       '<worksheet><sheetData/></worksheet>')


def main():
    out = io.StringIO()

    def say(*a):
        print(*a)
        print(*a, file=out)

    tmp = Path(tempfile.mkdtemp())
    good, bomb, many = tmp / 'good.xlsx', tmp / 'bomb.xlsx', tmp / 'many.xlsx'
    make_good(good)
    make_bomb(bomb)
    make_many(many)
    say('T14 异常 XLSX 资源预算')
    say('=' * 60)
    say(f'样本：good={good.stat().st_size/1024:.1f} KB  '
        f'bomb={bomb.stat().st_size/1024:.1f} KB(声明解压 300 MB)  '
        f'many={many.stat().st_size/1024:.1f} KB')

    results = {}
    for label, p in (('正常小表', good), ('压缩炸弹 300 MB', bomb),
                     ('70 张工作表', many)):
        m0 = rss_mb()
        t0 = time.time()
        try:
            parsed = spectrum_io.parse(p)
            ok, msg = True, f'解析成功 n={len(parsed.f)}'
        except Exception as e:
            ok, msg = False, f'{type(e).__name__}: {e}'
        dt = time.time() - t0
        m1 = rss_mb()
        results[label] = (ok, dt, m1 - m0, msg)
        say(f'{label:<16} ok={ok} 耗时={dt:.3f}s 内存增量={m1-m0:+.1f} MB')
        say(f'   {msg[:150]}')

    g_ok, _, _, _ = results['正常小表']
    b_ok, b_dt, b_mem, b_msg = results['压缩炸弹 300 MB']
    m_ok, _, _, m_msg = results['70 张工作表']
    ok = (g_ok and not b_ok and '资源预算' in b_msg and b_dt < 3.0
          and b_mem < 50 and not m_ok and '资源预算' in m_msg)
    say('=' * 60)
    say(f'结论：{"通过" if ok else "失败"}')
    with open('tests_review/t14_report.txt', 'w', encoding='utf-8') as fh:
        fh.write(out.getvalue())
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
