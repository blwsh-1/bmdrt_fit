# -*- coding: utf-8 -*-
"""状态导纳模型族 -- 独立的动力学参数化层。

This module is SELF-CONTAINED.  It does not import anything from panel/ or
tools/.  It implements books' Faraday admittance hierarchy directly:

    L0  only E       Y_F = 1/Rt
    L1c one state    Y_F = 1/Rt + B/(a+jw),  B<0 (capacitive)
    L1i one state    Y_F = 1/Rt + 1/(R0+jwL)  (book p.51 inductive)
    L2  two coupled  Y_F = 1/Rt + (A+jwB)/(D-w^2+jwT)
    Ln  n uncoupled  Y_F = 1/Rt + sum B_i/(a_i+jw)

All models share: Z = Rs + 1/(Y_F + jw*Cdl), with Cdl possibly replaced by a
CPE (Q, n).  Parameters are DIMENSIONLESS-normalised where the book requires
it (L1b/L1i use w0 = 2*pi*f_ref so that bounds stay scale-free).

Source: REFS_DIGEST.md p.41 / 46-58 / 59-75 / p.51 eq(4.2.9).
"""
import numpy as np

W0_FACTOR = 2.0 * np.pi


def _ref_freq(f):
    """Geometric mean of f, used as the normalisation frequency w0."""
    f = np.asarray(f, float)
    return float(np.exp(np.mean(np.log(f))))


class BaseModel:
    """Common interface: nparam, names, bounds(f,z), init(f,z), z(f,q), derived(q)."""
    nparam = 0
    names = ()

    def __init__(self, f, z):
        self.f = np.asarray(f, float)
        # NOTE: stored as zdata, NOT self.z -- `z()` is the model method and an
        # instance attribute of the same name would shadow it.
        self.zdata = np.asarray(z, complex)
        self.f_ref = _ref_freq(self.f)
        self.w0 = W0_FACTOR * self.f_ref
        zre = self.zdata.real
        self.rs_lo = max(0.0, float(np.min(zre)) * 0.2)
        self.rs_hi = max(1e-6, float(np.min(zre)) * 3.0)
        self.rt_lo = max(1e-6, float(np.ptp(zre)) * 0.05)
        self.rt_hi = max(self.rt_lo * 10.0, float(np.ptp(zre)) * 20.0)
        self.rp_hi = max(self.rt_hi * 100.0, float(np.max(zre)) * 20.0)

    def _cpe(self, w, q, idx):
        """Double layer admittance: ideal C or CPE(Q,n)."""
        if self.with_cpe:
            Q, n = q[idx], q[idx + 1]
            return (1j * w) ** n * Q
        return 1j * w * q[idx]

    def bounds(self):
        raise NotImplementedError

    def init(self):
        raise NotImplementedError

    def z(self, f, q):
        raise NotImplementedError

    def derived(self, q):
        raise NotImplementedError


class L0OnlyE(BaseModel):
    """L0: only electrode potential.  Y_F = 1/Rt, Z = Rs + Rt/(1+jw Rt Cdl)."""
    with_cpe = False

    def __init__(self, f, z, with_cpe=False):
        super().__init__(f, z)
        self.with_cpe = with_cpe
        self.names = ('Rs', 'Rt', 'Cdl', 'n') if with_cpe else ('Rs', 'Rt', 'Cdl')
        self.nparam = len(self.names)

    def bounds(self):
        lo = [self.rs_lo, self.rt_lo, 1e-12]
        hi = [self.rs_hi, self.rt_hi, 1e2]
        if self.with_cpe:
            lo.append(0.3)
            hi.append(1.0)
        return np.array(lo), np.array(hi)

    def init(self):
        Rs0 = max(self.rs_lo * 1.01, float(np.min(self.zdata.real)))
        Rp0 = max(self.rt_lo * 1.01, float(np.ptp(self.zdata.real)))
        q = [Rs0, Rp0 * 0.8, 1e-4]
        if self.with_cpe:
            q.append(0.9)
        return np.array(q, float)

    def z(self, f, q):
        w = W0_FACTOR * np.asarray(f, float)
        Rs, Rt = q[0], q[1]
        ydl = self._cpe(w, q, 2)
        return Rs + 1.0 / (1.0 / Rt + ydl)

    def derived(self, q):
        Rs, Rt, C = q[0], q[1], q[2]
        tau = Rt * C
        d = dict(Rs=Rs, Rt=Rt, Cdl=C, Rp=Rt + Rs, tau=tau)
        if self.with_cpe:
            d['n_cpe'] = q[3]
        return d


class L1Capacitive(BaseModel):
    """L1, B<0: Y_F = 1/Rt + B/(a+jw), B = -exp(b) < 0.

    Dimensionless a = exp(la) is scaled by w0; B has units of admittance*s
    and is normalised so that a stays scale-free.
    """
    with_cpe = True

    def __init__(self, f, z, with_cpe=True):
        super().__init__(f, z)
        self.with_cpe = with_cpe
        self.names = ('Rs', 'Rt', 'Cdl', 'n', 'a', 'b') if with_cpe else (
            'Rs', 'Rt', 'Cdl', 'a', 'b')
        self.nparam = len(self.names)

    def _parts(self, q):
        off = 4 if self.with_cpe else 3
        Rs, Rt = q[0], q[1]
        a = np.exp(q[off]) * self.w0
        B = -np.exp(q[off + 1]) / self.w0
        return Rs, Rt, a, B

    def bounds(self):
        lo = [self.rs_lo, self.rt_lo, 1e-12]
        hi = [self.rs_hi, self.rt_hi, 1e2]
        if self.with_cpe:
            lo.append(0.3)
            hi.append(1.0)
        lo += [-18.0, -30.0]
        hi += [18.0, 12.0]
        return np.array(lo), np.array(hi)

    def init(self):
        Rs0 = max(self.rs_lo * 1.01, float(np.min(self.zdata.real)))
        Rp0 = max(self.rt_lo * 1.01, float(np.ptp(self.zdata.real)))
        q = [Rs0, Rp0 * 0.5, 1e-4]
        if self.with_cpe:
            q.append(0.85)
        q += [0.0, -4.0]
        return np.array(q, float)

    def z(self, f, q):
        w = W0_FACTOR * np.asarray(f, float)
        Rs, Rt, a, B = self._parts(q)
        off = 4 if self.with_cpe else 3
        yf = 1.0 / Rt + B / (a + 1j * w)
        return Rs + 1.0 / (yf + self._cpe(w, q, 2))

    def derived(self, q):
        Rs, Rt, a, B = self._parts(q)
        Ra = Rt * Rt * abs(B) / (a - Rt * abs(B)) if abs(a - Rt * abs(B)) > 1e-30 else np.inf
        Rp = Rt + Ra
        d = dict(Rs=Rs, Rt=Rt, a=a, B=B, tau=1.0 / a,
                 Ra=Ra, Rp=Rp, branch=('Rp>Rt' if a - Rt * abs(B) > 0 else
                                       ('Rp=inf' if abs(a - Rt * abs(B)) < 1e-30 else 'Rp<0')))
        if self.with_cpe:
            d['n_cpe'] = q[3]
            d['Cdl'] = q[2]
        else:
            d['Cdl'] = q[2]
        return d


class L1Inductive(BaseModel):
    """L1, B>0: Y_F = 1/Rt + 1/(R0 + jwL), R0=a/B>0, L=1/B>0 (book p.51)."""
    with_cpe = True

    def __init__(self, f, z, with_cpe=True):
        super().__init__(f, z)
        self.with_cpe = with_cpe
        self.names = ('Rs', 'Rt', 'Cdl', 'n', 'R0', 'L') if with_cpe else (
            'Rs', 'Rt', 'Cdl', 'R0', 'L')
        self.nparam = len(self.names)

    def _parts(self, q):
        off = 4 if self.with_cpe else 3
        return q[0], q[1], q[off], q[off + 1]

    def bounds(self):
        lo = [self.rs_lo, self.rt_lo, 1e-12]
        hi = [self.rs_hi, self.rt_hi, 1e2]
        if self.with_cpe:
            lo.append(0.3)
            hi.append(1.0)
        lo += [1e-3, 1e-8]
        hi += [self.rp_hi * 10, 1e6]
        return np.array(lo), np.array(hi)

    def init(self):
        Rs0 = max(self.rs_lo * 1.01, float(np.min(self.zdata.real)))
        Rp0 = max(self.rt_lo * 1.01, float(np.ptp(self.zdata.real)))
        q = [Rs0, Rp0 * 0.5, 1e-4]
        if self.with_cpe:
            q.append(0.8)
        q += [Rp0 * 2.0, 1e-2]
        return np.array(q, float)

    def z(self, f, q):
        w = W0_FACTOR * np.asarray(f, float)
        Rs, Rt, R0, L = self._parts(q)
        yf = 1.0 / Rt + 1.0 / (R0 + 1j * w * L)
        return Rs + 1.0 / (yf + self._cpe(w, q, 2))

    def derived(self, q):
        Rs, Rt, R0, L = self._parts(q)
        d = dict(Rs=Rs, Rt=Rt, R0=R0, L=L, tau=L / R0, Rp=Rs + Rt + R0,
                 B=1.0 / L, a=R0 / L)
        if self.with_cpe:
            d['n_cpe'] = q[3]
            d['Cdl'] = q[2]
        else:
            d['Cdl'] = q[2]
        return d


class L2Coupled(BaseModel):
    """L2: two coupled states, Y_F = 1/Rt + (A+jwB)/(D-w^2+jwT).

    Full four-quadrant parameterisation (book p.59-75 classes I/II/III/IV):
        D = exp(d), T = 2 sqrt(D) exp(u), u>=0        (stability, T^2>=4D)
        A = exp(a+) - exp(a-)                         (either sign, 0 reachable)
        B = exp(b+) - exp(b-)                         (either sign, 0 reachable)
    w0 = 2*pi*f_ref converts dimensionless -> dimensional.  The exp-difference
    form keeps gradients non-zero at A=0/B=0 so multistart can cross quadrants.

    NOTE: the old version hard-coded A<0,B<0 (IV class only); this version is
    the corrected full-domain model.  See 6.11 of the asset doc.
    """
    with_cpe = False

    def __init__(self, f, z, with_cpe=False):
        super().__init__(f, z)
        self.with_cpe = with_cpe
        base = ['Rs', 'Rt', 'Cdl'] + (['n'] if with_cpe else [])
        base += ['a+', 'a-', 'b+', 'b-', 'd', 'u']
        self.names = tuple(base)
        self.nparam = len(self.names)

    def _off(self):
        return 4 if self.with_cpe else 3

    def _parts(self, q):
        off = self._off()
        Rs, Rt, Cp = q[0], q[1], q[2]
        ap, am, bp, bm, d, u = q[off:off + 6]
        Dp = np.exp(d)
        Tp = 2.0 * np.sqrt(Dp) * np.exp(u)
        Ap = np.exp(ap) - np.exp(am)
        Bp = np.exp(bp) - np.exp(bm)
        return Rs, Rt, Cp, Ap, Bp, Dp, Tp

    def bounds(self):
        lo = [self.rs_lo, self.rt_lo, -20.0]
        hi = [self.rs_hi, self.rt_hi, 20.0]
        if self.with_cpe:
            lo.append(0.3)
            hi.append(1.0)
        # exp-difference pairs; keep magnitude bounded to avoid overflow
        lo += [-14.0, -14.0, -14.0, -14.0, -12.0, 0.0]
        hi += [10.0, 10.0, 10.0, 10.0, 18.0, 8.0]
        return np.array(lo), np.array(hi)

    def init(self):
        Rs0 = max(self.rs_lo * 1.01, float(np.min(self.zdata.real)))
        Rp0 = max(self.rt_lo * 1.01, float(np.ptp(self.zdata.real)))
        q = [Rs0, Rp0 / 2.0, 1.0]
        if self.with_cpe:
            q.append(0.9)
        # neutral start: A<0, B<0 (old IV-class solution), others cross via multistart
        q += [-3.0, -1.0, -3.0, -1.0, 0.0, 0.5]
        return np.array(q, float)

    def anchor_starts(self):
        """One deterministic start per (A,B) sign quadrant."""
        base = self.init()
        off = self._off()
        out = []
        for sa in (-1, 1):
            for sb in (-1, 1):
                q = base.copy()
                if sa > 0:
                    q[off], q[off + 1] = -1.0, -3.0     # a+ > a- -> A>0
                else:
                    q[off], q[off + 1] = -3.0, -1.0     # A<0
                if sb > 0:
                    q[off + 2], q[off + 3] = -1.0, -3.0  # B>0
                else:
                    q[off + 2], q[off + 3] = -3.0, -1.0  # B<0
                out.append(q)
        return out

    def z(self, f, q):
        w = W0_FACTOR * np.asarray(f, float)
        Rs, Rt, Cp, Ap, Bp, Dp, Tp = self._parts(q)
        x = w / self.w0
        den = (Dp - x ** 2) + 1j * x * Tp
        den = np.where(np.abs(den) < 1e-30, 1e-30 + 0j, den)
        y = 1.0 + (Ap + 1j * x * Bp) / den + 1j * x * Cp
        return Rs + Rt / y

    def derived(self, q):
        Rs, Rt, Cp, Ap, Bp, Dp, Tp = self._parts(q)
        Rp_dimless = Dp / (Dp + Rt * Ap) if abs(Dp + Rt * Ap) > 1e-30 else np.inf
        disc = Tp ** 2 - 4.0 * Dp
        if disc >= 0:
            s1 = (-Tp + np.sqrt(disc)) / 2.0
            s2 = (-Tp - np.sqrt(disc)) / 2.0
            tau1 = -1.0 / (s1 * self.w0) if s1 != 0 else np.inf
            tau2 = -1.0 / (s2 * self.w0) if s2 != 0 else np.inf
            c1 = (Ap - s1 * Bp) / (s2 - s1)
            c2 = (Ap - s2 * Bp) / (s1 - s2)
        else:
            tau1 = tau2 = np.nan
            c1 = c2 = np.nan
            s1 = s2 = np.nan
        # book class: A sign first, then B sign, then |A|T vs |B|D for IV.
        #   I: A>0,B>0   II: A<0,B>0   III: A>0,B<0   IV: A<0,B<0
        if Ap > 0:
            cls = 'I' if Bp > 0 else 'III'
        else:
            if Bp > 0:
                cls = 'II'
            else:
                cls = 'IVa' if abs(Ap) * Tp > abs(Bp) * Dp else 'IVb'
        d = dict(Rs=Rs, Rt=Rt, Cdl=Cp / (Rt * self.w0),
                 Rp=Rt * Rp_dimless, A=Ap, B=Bp, D=Dp, T=Tp,
                 tau1=tau1, tau2=tau2, residue1=c1, residue2=c2,
                 disc=disc, T2_over_4D=Tp ** 2 / (4.0 * Dp),
                 pole1=s1 * self.w0, pole2=s2 * self.w0,
                 zero=-Ap / Bp * self.w0 if abs(Bp) > 1e-30 else np.nan,
                 book_class=cls)
        if self.with_cpe:
            d['n_cpe'] = q[3]
        return d


class L2CoupledIV(L2Coupled):
    """Legacy IV-class-only variant (A=-exp, B=-exp, 7 params).

    Kept for comparison with the earlier offline TwoState results.
    """
    with_cpe = False

    def __init__(self, f, z, with_cpe=False):
        super().__init__(f, z, with_cpe=with_cpe)
        base = ['Rs', 'Rt', 'Cdl'] + (['n'] if with_cpe else []) + ['A', 'B', 'D', 'T']
        self.names = tuple(base)
        self.nparam = len(self.names)

    def _parts(self, q):
        off = 4 if self.with_cpe else 3
        Rs, Rt, Cp = q[0], q[1], q[2]
        a, b, d, u = q[off], q[off + 1], q[off + 2], q[off + 3]
        Dp = np.exp(d)
        Tp = 2.0 * np.sqrt(Dp) * np.exp(u)
        return Rs, Rt, Cp, -np.exp(a), -np.exp(b), Dp, Tp

    def bounds(self):
        lo = [self.rs_lo, self.rt_lo, -20.0]
        hi = [self.rs_hi, self.rt_hi, 20.0]
        if self.with_cpe:
            lo.append(0.3)
            hi.append(1.0)
        lo += [-20.0, -25.0, -12.0, 0.0]
        hi += [10.0, 10.0, 18.0, 8.0]
        return np.array(lo), np.array(hi)

    def init(self):
        q = [max(self.rs_lo * 1.01, float(np.min(self.zdata.real))),
             max(self.rt_lo * 1.01, float(np.ptp(self.zdata.real))) / 2.0, 1.0]
        if self.with_cpe:
            q.append(0.9)
        q += [-1.0, -1.0, 0.0, 0.5]
        return np.array(q, float)


class LnUncoupled(BaseModel):
    """Ln: n uncoupled states, Y_F = 1/Rt + sum B_i/(a_i+jw).

    B_i = -exp(b_i) < 0 (capacitive branches).  n is given at construction.
    """
    with_cpe = True

    def __init__(self, f, z, n=2, with_cpe=True):
        super().__init__(f, z)
        self.n = int(n)
        self.with_cpe = with_cpe
        self.names = ['Rs', 'Rt', 'Cdl', 'n'] if with_cpe else ['Rs', 'Rt', 'Cdl']
        for i in range(self.n):
            # a_i (rate) + B_i as exp-difference -> either sign (capacitive or inductive)
            self.names += ['a%d' % (i + 1), 'bp%d' % (i + 1), 'bm%d' % (i + 1)]
        self.nparam = len(self.names)

    def _off(self):
        return 4 if self.with_cpe else 3

    def _branch(self, q, i):
        off = self._off()
        a = np.exp(q[off + 3 * i]) * self.w0
        B = (np.exp(q[off + 3 * i + 1]) - np.exp(q[off + 3 * i + 2])) / self.w0
        return a, B

    def bounds(self):
        lo = [self.rs_lo, self.rt_lo, 1e-12]
        hi = [self.rs_hi, self.rt_hi, 1e2]
        if self.with_cpe:
            lo.append(0.3)
            hi.append(1.0)
        for _ in range(self.n):
            lo += [-18.0, -14.0, -14.0]
            hi += [18.0, 10.0, 10.0]
        return np.array(lo), np.array(hi)

    def init(self):
        Rs0 = max(self.rs_lo * 1.01, float(np.min(self.zdata.real)))
        Rp0 = max(self.rt_lo * 1.01, float(np.ptp(self.zdata.real)))
        q = [Rs0, Rp0 * 0.5, 1e-4]
        if self.with_cpe:
            q.append(0.85)
        for i in range(self.n):
            # capacitive by default; multistart crosses to inductive via exp-diff
            # bp=-4, bm=-8 -> B ~ exp(-4)-exp(-8) < 0 (capacitive)
            q += [i * 2.0 - 1.0, -4.0, -8.0]
        return np.array(q, float)

    def anchor_starts(self):
        """Deterministic starts covering every branch sign combination."""
        base = self.init()
        off = self._off()
        out = []
        for mask in range(2 ** self.n):
            q = base.copy()
            for i in range(self.n):
                ind = bool(mask & (1 << i))
                bp, bm = (-1.0, -3.0) if ind else (-3.0, -1.0)
                q[off + 3 * i + 1] = bp
                q[off + 3 * i + 2] = bm
            out.append(q)
        return out

    def z(self, f, q):
        w = W0_FACTOR * np.asarray(f, float)
        Rs, Rt = q[0], q[1]
        yf = 1.0 / Rt
        for i in range(self.n):
            a, B = self._branch(q, i)
            yf = yf + B / (a + 1j * w)
        return Rs + 1.0 / (yf + self._cpe(w, q, 2))

    def derived(self, q):
        Rs, Rt = q[0], q[1]
        mus = []
        for i in range(self.n):
            a, B = self._branch(q, i)
            mus.append(dict(a=a, B=B, tau=1.0 / a,
                            kind='capacitive' if B < 0 else 'inductive'))
        d = dict(Rs=Rs, Rt=Rt, Cdl=q[2], branches=mus,
                 Rp=Rs + Rt + sum(m['B'] / m['a'] for m in mus))
        if self.with_cpe:
            d['n_cpe'] = q[3]
        return d


MODEL_REGISTRY = {
    'L0': L0OnlyE,
    'L1c': L1Capacitive,
    'L1i': L1Inductive,
    'L2': L2Coupled,        # full four-quadrant (I/II/III/IV)
    'L2IV': L2CoupledIV,    # legacy IV-only, for comparison
    'Ln2': lambda f, z: LnUncoupled(f, z, n=2),
    'Ln3': lambda f, z: LnUncoupled(f, z, n=3),
}

# Diffusion-wrapped variants (W/O/T) appended without circular import:
try:
    from with_diffusion import register_diffusion_models
    register_diffusion_models(MODEL_REGISTRY)
except ImportError:
    try:
        from .with_diffusion import register_diffusion_models
        register_diffusion_models(MODEL_REGISTRY)
    except ImportError:
        pass  # diffusion module optional; base models still usable
