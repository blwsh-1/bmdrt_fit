import sys, io
from pathlib import Path
sys.path.insert(0, str(Path(r"D:\bmdrt_fit_test"))); sys.path.insert(0, str(Path(r"D:\bmdrt_fit_test") / "panel"))
import export_data
out = [repr(export_data._opt_status(dict(rhat_max=1.6015, ess_min=4.24, divergences=29,
      bayes_notes=["rhat_max=1.602>1.05：链未混匀，后验不可用"], elpd=-100.0))),
      repr(export_data._opt_status(dict(elpd=-100.0))),
      repr(export_data._opt_status(dict(rhat_max=1.01, ess_min=1500, elpd=-90.0)))]
Path(r"D:\bmdrt_fit_test\tests_review\t03_exp.txt").write_text("\n".join(out), encoding="utf-8")
