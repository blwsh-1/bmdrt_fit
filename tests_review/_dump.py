import sys
from pathlib import Path
import zipfile
import xml.etree.ElementTree as ET
NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
fp = sorted(Path(r"D:\bmdrt_fit\EISmeasurements").glob("*.xlsx"))[0]
out = []
with zipfile.ZipFile(fp) as z:
    ss = []
    if 'xl/sharedStrings.xml' in z.namelist():
        root = ET.fromstring(z.read('xl/sharedStrings.xml'))
        ss = [''.join(t.text or '' for t in si.iter(NS + 't')) for si in root.findall(NS + 'si')]
    for sp in ('xl/worksheets/sheet1.xml',):
        root = ET.fromstring(z.read(sp))
        rows = []
        for row in root.find(NS + 'sheetData'):
            cells = {}
            for c in row.findall(NS + 'c'):
                ref = c.get('r'); col = ''.join(ch for ch in ref if ch.isalpha())
                t = c.get('t'); v = c.find(NS + 'v')
                txt = v.text if v is not None else ''
                if t == 's' and txt != '':
                    txt = ss[int(txt)]
                cells[col] = txt
            rows.append(cells)
        out.append(f'--- {sp}: {len(rows)} rows ---')
        cols = ['A','B','C','D','E','F','G']
        for i, r in enumerate(rows[:14]):
            out.append(' | '.join(f'{c}:{r.get(c,"")[:14]}' for c in cols))
        out.append('...')
        for i, r in enumerate(rows[-4:]):
            out.append(' | '.join(f'{c}:{r.get(c,"")[:14]}' for c in cols))
Path(r'D:\bmdrt_fit_test\tests_review\sheetdump.txt').write_text('\n'.join(out), encoding='utf-8')
print('ok')
