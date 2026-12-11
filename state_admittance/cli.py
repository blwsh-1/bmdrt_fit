# -*- coding: utf-8 -*-
"""CLI: fit all state-admittance models to spectra from state.json.

Usage (from D:/bmdrt_fit):
  python state_admittance/cli.py --list
  python state_admittance/cli.py --case "MoO3-环氧化-1V"
  python state_admittance/cli.py --compare --prefix MoO3
"""
import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from fit import fit_all
from models import MODEL_REGISTRY

STATE_PATH = os.path.join(ROOT, 'panel', 'workspace', 'state.json')


def load_case(key, path=STATE_PATH):
    d = json.load(open(path, encoding='utf-8'))
    r = d['results'][key]
    f = np.asarray(r['f'], float)
    z = np.array(r['z'], float) + 1j * np.array(r['zi'], float)
    o = np.argsort(f)
    return f[o], z[o]


def fmt(v, n=4):
    if v is None:
        return ''
    if isinstance(v, (int, float, np.floating)):
        return ('%.' + str(n) + 'g') % v
    return str(v)


def main():
    ap = argparse.ArgumentParser(description='State-admittance model toolkit')
    ap.add_argument('--list', action='store_true', help='list available spectra')
    ap.add_argument('--case', help='fit one spectrum by id')
    ap.add_argument('--compare', action='store_true', help='fit all matching spectra')
    ap.add_argument('--prefix', default='', help='id prefix filter for --compare')
    ap.add_argument('--models', default=','.join(MODEL_REGISTRY),
                    help='comma-separated model keys')
    ap.add_argument('--starts', type=int, default=16)
    ap.add_argument('--state', default=STATE_PATH)
    args = ap.parse_args()

    d = json.load(open(args.state, encoding='utf-8'))
    keys = list(d['results'])

    if args.list:
        for k in keys:
            print(k)
        return

    models = [m.strip() for m in args.models.split(',') if m.strip()]

    if args.case:
        cases = [args.case]
    elif args.compare:
        cases = [k for k in keys if k.startswith(args.prefix)]
    else:
        ap.print_help()
        return

    for key in cases:
        f, z = load_case(key, args.state)
        res = fit_all(f, z, models=models, n_starts=args.starts)
        print('===', key, '===')
        print('%-6s %10s %s' % ('model', 'Rwp(%)', 'nparam'))
        for name, r in res.items():
            print('%-6s %10.3f %d' % (name, r['rwp_w'], r['model'].nparam))
        best = min(res, key=lambda k: res[k]['rwp_w'])
        dv = res[best]['derived']
        print('best:', best)
        if 'tau1' in dv:
            print('  tau1=%s  tau2=%s  T2/4D=%s  Rp=%s' % (
                fmt(dv.get('tau1')), fmt(dv.get('tau2')),
                fmt(dv.get('T2_over_4D')), fmt(dv.get('Rp'))))
        elif 'tau' in dv:
            print('  tau=%s  Rp=%s' % (fmt(dv.get('tau')), fmt(dv.get('Rp'))))
        print()

    if args.compare:
        rows = []
        for key in cases:
            f, z = load_case(key, args.state)
            res = fit_all(f, z, models=models, n_starts=args.starts)
            best = min(res, key=lambda k: res[k]['rwp_w'])
            dv = res[best]['derived']
            rows.append(dict(case=key, best=best, rwp=res[best]['rwp_w'],
                             Rp=dv.get('Rp'), tau1=dv.get('tau1'),
                             tau2=dv.get('tau2'),
                             T2_over_4D=dv.get('T2_over_4D')))
        out = os.path.join(HERE, 'reports', 'state_admittance_compare.json')
        os.makedirs(os.path.dirname(out), exist_ok=True)
        json.dump(rows, open(out, 'w', encoding='utf-8'),
                  ensure_ascii=False, indent=2, default=str)
        print('saved:', out)


if __name__ == '__main__':
    main()
