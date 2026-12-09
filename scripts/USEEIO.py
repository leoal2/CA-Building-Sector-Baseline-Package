"""Build useeior models from the specs in modelspecs/ and return their matrices as pandas objects."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
from pathlib import Path

import pandas as pd
import yaml

REPO = Path(__file__).resolve().parents[1]
MODELSPECS = REPO / "modelspecs"
FLOWSA_INPUTS = REPO / "inputs" / "flowsa"


def _find_r_home() -> str:
    """R_HOME if set, otherwise the most recent R found in the usual Windows locations."""
    env = os.environ.get("R_HOME")
    if env and Path(env).is_dir():
        return env
    roots = [Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "R",
             Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "R"]
    found = [p for r in roots if r.is_dir() for p in r.glob("R-*") if (p / "bin").is_dir()]
    if not found:
        raise SystemExit("R not found: set the R_HOME environment variable to the R installation folder")
    return str(max(found, key=lambda p: [int(v) for v in re.findall(r"\d+", p.name)]))


# rpy2 needs R_HOME and R on PATH before it is imported (Windows).
if os.name == "nt":
    _r_home = _find_r_home()
    os.environ["R_HOME"] = _r_home
    os.environ["PATH"] = os.path.join(_r_home, "bin", "x64") + os.pathsep + os.environ.get("PATH", "")

import rpy2.robjects as ro  # noqa: E402
from rpy2.robjects import pandas2ri  # noqa: E402
from rpy2.robjects.conversion import localconverter  # noqa: E402
from rpy2.robjects.packages import importr  # noqa: E402

useeior = importr("useeior")


def r_to_pandas(r_object) -> pd.DataFrame:
    if not isinstance(r_object, ro.vectors.FloatMatrix):
        raise TypeError(f"expected an R float matrix, got {type(r_object)}")
    with localconverter(ro.default_converter + pandas2ri.converter):
        array = ro.conversion.rpy2py(r_object)
    return pd.DataFrame(array, index=r_object.rownames, columns=r_object.colnames)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _stage_local_files(spec: dict) -> None:
    """Copy flowsa files shipped in inputs/flowsa/ to the useeior data folder, where the specs expect them."""
    # rappdirs returns "~/..." on macOS and Linux; expand it as R does
    data_dir = Path(ro.r("path.expand(rappdirs::user_data_dir())")[0])
    for sat in (spec.get("SatelliteTable") or {}).values():
        if sat.get("FileLocation") != "Local":
            continue
        rel = Path(sat["StaticFile"])
        src = FLOWSA_INPUTS / rel.name
        dst = data_dir / rel
        if not src.exists():
            raise SystemExit(f"missing input: {src}")
        if dst.exists():
            if _sha256(dst) != _sha256(src):
                raise SystemExit(f"{dst} differs from {src}; move it away and rerun")
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        print(f"Copied {src.name} to {dst.parent}", flush=True)


class Results:
    """A built useeior model. region='CA' for the two-region model, None for the national model."""

    def __init__(self, name: str, region: str | None = None):
        spec_path = MODELSPECS / f"{name}.yml"
        if not spec_path.exists():
            raise SystemExit(f"model spec not found: {spec_path}")
        with open(spec_path) as f:
            _stage_local_files(yaml.safe_load(f))

        print(f"Building {name}", flush=True)
        model = useeior.buildModel(name, configpaths=ro.StrVector([spec_path.as_posix()]))
        self._model = model

        cw = model.rx2["crosswalk"]
        detail = list(cw.rx2["BEA_Detail"])
        self.crosswalk = pd.DataFrame({"Summary": list(cw.rx2["BEA_Summary"]), "Detail": detail},
                                      index=detail).drop_duplicates()

        self.A = r_to_pandas(model.rx2["A"])
        self.L = r_to_pandas(model.rx2["L"])
        self.D = r_to_pandas(model.rx2["D"])
        self.N = r_to_pandas(model.rx2["N"])
        x = model.rx2["x"]
        self.x = pd.DataFrame({"x": list(x)}, index=x.names)

        vectors = model.rx2["DemandVectors"].rx2["vectors"]
        key = f"US-{region.upper()}_Consumption_Complete" if region else "US_Consumption_Complete"
        match = [n for n in vectors.names if key in n]
        if not match:
            raise ValueError(f"demand vector {key} not found in {list(vectors.names)}")
        demand = vectors.rx2[match[0]]
        self.consumption = {region or "Default": pd.DataFrame(demand, index=demand.names,
                                                              columns=["TotalDemand"])}
