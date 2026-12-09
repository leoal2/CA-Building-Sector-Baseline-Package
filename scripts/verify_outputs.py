"""Compare a final workbook with the reference vectors in validation/reference_final.csv.

    python scripts/verify_outputs.py                      # checks outputs/ca_detailed_matrices.xlsx
    python scripts/verify_outputs.py --make-reference X   # writes the reference from workbook X
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
REFERENCE = REPO / "validation" / "reference_final.csv"
DEFAULT_FINAL = REPO / "outputs" / "ca_detailed_matrices.xlsx"
RTOL = 1e-9


def summarize(path: Path) -> pd.DataFrame:
    """Per-key x, f, D, N and column sums of Z, A, L, read from a Step 4 workbook."""
    print(f"Reading {path}", flush=True)
    xls = pd.ExcelFile(path)

    def vec(sheet: str, col: str) -> pd.Series:
        return pd.read_excel(xls, sheet_name=sheet, index_col=0)[col].astype(float)

    def colsum(sheet: str) -> pd.Series:
        m = pd.read_excel(xls, sheet_name=sheet, index_col=0)
        m.columns = m.columns.astype(str)
        return m.sum(axis=0).astype(float)

    out = pd.DataFrame({
        "x": vec("CA_Detail_x", "x"),
        "f": vec("CA_Detail_f", "f"),
        "D_kg_per_usd": vec("CA_Detail_D", "D_kg_per_$"),
        "N_kg_per_usd": vec("CA_Detail_N", "N_kg_per_$"),
    })
    out.index = out.index.astype(str)
    for name in ("Z", "A", "L"):
        out[f"{name}_colsum"] = colsum(f"CA_Detail_{name}").reindex(out.index)
    out.index.name = "Key"
    return out


def compare(new: pd.DataFrame, ref: pd.DataFrame) -> bool:
    if list(new.index) != list(ref.index):
        missing = sorted(set(ref.index) - set(new.index))[:5]
        extra = sorted(set(new.index) - set(ref.index))[:5]
        print(f"FAIL: sector keys differ (missing {missing}, extra {extra})")
        return False
    ok = True
    print(f"{'column':<14}{'max abs diff':>14}{'max rel diff':>14}")
    for c in ref.columns:
        a, b = new[c].to_numpy(float), ref[c].to_numpy(float)
        diff = np.abs(a - b)
        scale = np.maximum(np.abs(b), np.abs(b).max() * 1e-6)
        rel = float((diff / scale).max())
        good = rel <= RTOL
        ok &= good
        print(f"{c:<14}{diff.max():>14.3e}{rel:>14.3e}  {'ok' if good else 'FAIL'}")
    e_d = float((new["D_kg_per_usd"] * new["x"]).sum() / 1e9)
    e_d_ref = float((ref["D_kg_per_usd"] * ref["x"]).sum() / 1e9)
    print(f"Sum of D x (CA + RoUS), MMT CO2e: {e_d:.6f} (reference {e_d_ref:.6f})")
    print("PASS: outputs match the reference" if ok else f"FAIL: differences above {RTOL:g} (relative)")
    return ok


def main() -> None:
    p = argparse.ArgumentParser(description="Check a final workbook against the reference.")
    p.add_argument("final", nargs="?", default=str(DEFAULT_FINAL))
    p.add_argument("--make-reference", metavar="WORKBOOK",
                   help="write validation/reference_final.csv from this workbook")
    a = p.parse_args()

    if a.make_reference:
        ref = summarize(Path(a.make_reference))
        REFERENCE.parent.mkdir(parents=True, exist_ok=True)
        ref.to_csv(REFERENCE, float_format="%.17g")
        print(f"Wrote {REFERENCE} ({len(ref)} sectors)")
        return

    if not REFERENCE.exists():
        sys.exit(f"reference not found: {REFERENCE}")
    ref = pd.read_csv(REFERENCE, index_col="Key", dtype={"Key": str}, float_precision="round_trip")
    sys.exit(0 if compare(summarize(Path(a.final)), ref) else 1)


if __name__ == "__main__":
    main()
