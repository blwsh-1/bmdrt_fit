# -*- coding: utf-8 -*-
"""最小 jax 冻结 spike：定位 PyInstaller 冻结后 jax 导入失败的完整堆栈。

只 import jax / numpyro，跑最简 NUTS，异常原样写进 --out 指定文件，
不经过任何面板代码，隔离"纯冻结 jax 到底行不行"。

打包：  pyinstaller --noconfirm packaging\\spike_jax.spec
运行：  dist\\spike_jax\\spike_jax.exe --out D:\\Temp\\spike_jax.txt
"""
import sys
import traceback
from pathlib import Path

OUT = None
if '--out' in sys.argv:
    OUT = Path(sys.argv[sys.argv.index('--out') + 1])

log = []


def w(s):
    log.append(str(s))
    try:
        print(s)
    except Exception:
        pass


def main():
    w(f'frozen={getattr(sys, "frozen", False)} '
      f'_MEIPASS={getattr(sys, "_MEIPASS", "-")}')
    try:
        import jax
        w(f'import jax OK ver={jax.__version__} file={jax.__file__}')
    except Exception:
        w('IMPORT jax FAILED:\n' + traceback.format_exc())
        return 1
    try:
        import jax.numpy as jnp
        s = jnp.arange(6).sum()
        w(f'jnp sum OK = {s} type={type(s).__name__}')
    except Exception:
        w('JNP OP FAILED:\n' + traceback.format_exc())
        return 1
    try:
        w(f'devices = {jax.devices()}')
    except Exception:
        w('DEVICES FAILED:\n' + traceback.format_exc())
        return 1
    try:
        import numpyro
        import numpyro.distributions as dist
        from numpyro.infer import MCMC, NUTS

        def model():
            numpyro.sample('x', dist.Normal(0.0, 1.0))

        m = MCMC(NUTS(model), num_warmup=40, num_samples=40,
                 num_chains=1, progress_bar=False)
        m.run(jax.random.PRNGKey(0))
        w('NUITS OK mean=' +
          str(m.get_samples()['x'].mean()))
    except Exception:
        w('NUTS FAILED:\n' + traceback.format_exc())
        return 1
    return 0


if __name__ == '__main__':
    rc = 1
    try:
        rc = main()
    except Exception:
        w('TOP-LEVEL FAILED:\n' + traceback.format_exc())
    finally:
        w(f'exit_code={rc}')
        if OUT is not None:
            try:
                OUT.parent.mkdir(parents=True, exist_ok=True)
                OUT.write_text('\n'.join(log), encoding='utf-8')
            except Exception:
                traceback.print_exc()
    sys.exit(rc)
