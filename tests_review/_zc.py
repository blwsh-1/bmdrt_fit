import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
fp = sorted(Path(r"D:\bmdrt_fit\EISmeasurements").glob("*.xlsx"))[0]
out = []
with zipfile.ZipFile(fp) as z:
    ss = []
    if 'xl/sharedStrings.xml' in z.namelist():
        root = ET.fromstring(z.read('xl/sharedStrings.xml'))
        ss = [''.join(t.text or '' for t in si.iter(NS + 't')) for si in root.findall(NS + 'si')]
    root = ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
    for ri, row in enumerate(root.find(NS + 'sheetData')):
        if ri < 15 or ri > 25:
            continue
        cells = {}
        for c in row.findall(NS + 'c'):
            ref = c.get('r'); col = ''.join(ch for ch in ref if ch.isalpha())
            t = c.get('t'); v = c.find(NS + 'v')
            txt = v.text if v is not None else ''
            if t == 's' and txt != '':
                txt = ss[int(txt)]
            cells[col] = (txt or '')[:12]
        out.append(f'row{ri+1}: ' + ' | '.join(f'{c}:{cells.get(c,"")}' for c in 'ABCDEFGHIJ'))
Path(r"D:\bmdrt_fit_test\tests_review\zcurve.txt").write_text('\n'.join(out), encoding='utf-8')
print('ok')
