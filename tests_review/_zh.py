import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
out = []
fp = sorted(Path(r"D:\bmdrt_fit\EISmeasurements").glob("*.xlsx"))[0]
with zipfile.ZipFile(fp) as z:
    ss = []
    if 'xl/sharedStrings.xml' in z.namelist():
        root = ET.fromstring(z.read('xl/sharedStrings.xml'))
        ss = [''.join(t.text or '' for t in si.iter(NS + 't')) for si in root.findall(NS + 'si')]
    for sp in ('xl/worksheets/sheet1.xml', 'xl/worksheets/sheet2.xml'):
        root = ET.fromstring(z.read(sp))
        for ri, row in enumerate(root.find(NS + 'sheetData')):
            cells = {}
            for c in row.findall(NS + 'c'):
                ref = c.get('r'); col = ''.join(ch for ch in ref if ch.isalpha())
                t = c.get('t'); v = c.find(NS + 'v')
                txt = v.text if v is not None else ''
                if t == 's' and txt != '':
                    txt = ss[int(txt)]
                cells[col] = (txt or '')[:13]
            joined = ' '.join(cells.values())
            if ('Freq' in joined and ('Zreal' in joined or 'Zre' in joined)) or 'ZCURVE' in joined:
                out.append(f'{sp} row{ri+1}: ' + ' | '.join(f'{c}:{cells.get(c,"")}' for c in 'ABCDEFGHIJKL'))
Path(r"D:\bmdrt_fit_test\tests_review\zhead.txt").write_text('\n'.join(out) or 'NOT FOUND', encoding='utf-8')
print('lines:', len(out))
