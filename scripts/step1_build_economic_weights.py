"""Step 1: detailed-sector output and emissions weights from the 2022 Economic Census.

Splits each BEA summary total of the two-region model across its detailed
sectors, for California and for the rest of the US (national minus California).
Summary output totals and summary emissions are preserved; this is checked
before the weights are written.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
INPUTS = REPO / "inputs"
INTERMEDIATE = REPO / "outputs" / "intermediate"

# Below this share of a summary's national output, census coverage is too thin
# and the summary falls back to the national detail breakdown.
COVERAGE_MIN = 0.25


def log(msg: str = "") -> None:
    print(msg, flush=True)


def load_census(path: str, label: str) -> pd.DataFrame:
    """Receipts, payroll, establishments and employment by six-digit NAICS (thousand USD)."""
    d = pd.read_csv(path, dtype=str, skiprows=[1])
    d.columns = [c.strip().strip('"') for c in d.columns]
    d["n"] = d["NAICS2022"].astype(str).str.strip()

    # Keep totals only: other TYPOP/TAXSTAT values are subtotals of the same receipts.
    d = d[(d["TYPOP"] == "00") & (d["TAXSTAT"] == "00")]
    d = d[d["n"].str.fullmatch(r"\d{6}")].copy()

    for c in ("RCPTOT", "PAYANN", "ESTAB", "EMP"):
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d = d.groupby("n", as_index=False)[["RCPTOT", "PAYANN", "ESTAB", "EMP"]].sum(min_count=1)
    log(f"  {label}: {len(d)} six-digit codes, {int(d['RCPTOT'].isna().sum())} receipts withheld")
    return d


def impute_withheld(ca: pd.DataFrame, us: pd.DataFrame) -> pd.DataFrame:
    """Estimate withheld CA receipts from national receipts per payroll dollar, then per establishment."""
    u = us.set_index("n")
    ca = ca.copy()
    ca["imputed"] = ""
    for i in ca.index[ca["RCPTOT"].isna()]:
        n = ca.at[i, "n"]
        if n not in u.index:
            continue
        ur, up, ue = u.at[n, "RCPTOT"], u.at[n, "PAYANN"], u.at[n, "ESTAB"]
        if pd.notna(ur) and pd.notna(up) and up > 0 and pd.notna(ca.at[i, "PAYANN"]):
            ca.at[i, "RCPTOT"] = ca.at[i, "PAYANN"] * (ur / up)
            ca.at[i, "imputed"] = "payroll"
        elif pd.notna(ur) and pd.notna(ue) and ue > 0 and pd.notna(ca.at[i, "ESTAB"]):
            ca.at[i, "RCPTOT"] = ca.at[i, "ESTAB"] * (ur / ue)
            ca.at[i, "imputed"] = "establishments"
    log(f"  imputed: {int((ca['imputed'] != '').sum())}, "
        f"still unknown: {int(ca['RCPTOT'].isna().sum())}")
    return ca


def to_bea(census: pd.DataFrame, crosswalk: pd.DataFrame, col: str) -> pd.DataFrame:
    """Aggregate NAICS receipts to BEA detailed sectors."""
    m = crosswalk.merge(census[["n", "RCPTOT"]], left_on="NAICS6", right_on="n", how="left")
    # a NAICS code mapped to several BEA sectors is split evenly between them
    m["k"] = m.groupby("NAICS6")["BEA_Detail"].transform("size")
    m[col] = m["RCPTOT"] / m["k"]
    return m.groupby(["BEA_Summary", "BEA_Detail"], as_index=False)[col].sum(min_count=1)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--census-ca", default=str(INPUTS / "census" / "EC2200BASIC_CA.csv"))
    p.add_argument("--census-us", default=str(INPUTS / "census" / "EC2200BASIC_US.csv"))
    p.add_argument("--concordance", default=str(INPUTS / "DetailedConcordanceQuery.csv"))
    p.add_argument("--base-ca", default=str(INPUTS / "base_weights_ca.csv"),
                   help="summary output totals, national detail shares and calibrated intensities, CA")
    p.add_argument("--base-rous", default=str(INPUTS / "base_weights_rous.csv"))
    p.add_argument("--overrides", default=str(INPUTS / "census_overrides.csv"),
                   help="CSV BEA_Detail,R_CA_k,R_US_k,Source: receipts set explicitly, thousand USD")
    p.add_argument("--out-dir", default=str(INTERMEDIATE))
    p.add_argument("--alpha-rous", type=float, default=1.0,
                   help="weight of the census structure for the rest of the US (1.0 = census only)")
    p.add_argument("--coverage-min", type=float, default=COVERAGE_MIN)
    return p.parse_args()


def main() -> None:
    a = parse_args()

    log("Reading the census")
    ca_cen = impute_withheld(load_census(a.census_ca, "California"),
                             load_census(a.census_us, "United States"))
    us_cen = load_census(a.census_us, "United States")

    cw = pd.read_csv(a.concordance, dtype=str)
    cw["NAICS6"] = cw["2022 NAICS"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    cw["BEA_Detail"] = cw["BEA_Detail"].astype(str).str.split("/").str[0].str.strip()
    cw["BEA_Summary"] = cw["BEA_Summary"].astype(str).str.strip()
    cw = cw[["NAICS6", "BEA_Detail", "BEA_Summary"]].drop_duplicates()

    base_ca = pd.read_csv(a.base_ca)
    base_ro = pd.read_csv(a.base_rous)
    for d in (base_ca, base_ro):
        d["BEA_Summary"] = d["BEA_Summary"].astype(str).str.strip()
        d["BEA_Detail"] = d["BEA_Detail"].astype(str).str.strip()

    log("Aggregating to BEA sectors")
    b = (base_ca[["BEA_Summary", "BEA_Detail"]]
         .merge(to_bea(ca_cen, cw, "R_CA"), how="left")
         .merge(to_bea(us_cen, cw, "R_US"), how="left"))

    if a.overrides:
        ov = pd.read_csv(a.overrides, dtype={"BEA_Detail": str})
        log("\nApplying overrides")
        for r in ov.itertuples(index=False):
            m = b["BEA_Detail"].astype(str) == str(r.BEA_Detail)
            if not m.any():
                log(f"  {r.BEA_Detail}: not in the weights, skipped")
                continue
            before = b.loc[m, "R_CA"].iloc[0]
            b.loc[m, "R_CA"] = float(r.R_CA_k)
            b.loc[m, "R_US"] = float(r.R_US_k)
            log(f"  {r.BEA_Detail}: CA {'absent' if pd.isna(before) else f'{before:.0f}'} "
                f"-> {float(r.R_CA_k):.0f} thousand USD ({r.Source})")

    b["R_RoUS"] = (b["R_US"] - b["R_CA"]).clip(lower=0.0)

    out_ca = base_ca.set_index(["BEA_Summary", "BEA_Detail"])["DetailedOutput_CA_CA"]
    out_ro = base_ro.set_index(["BEA_Summary", "BEA_Detail"])["DetailedOutput_CA_RoUS"]
    b = b.set_index(["BEA_Summary", "BEA_Detail"])
    b["out_ca"], b["out_ro"] = out_ca, out_ro
    b = b.reset_index()
    national = base_ca.set_index(["BEA_Summary", "BEA_Detail"])["X_Share_US"]
    b["nat"] = b.set_index(["BEA_Summary", "BEA_Detail"]).index.map(national)

    known = b["R_CA"].notna() & b["R_US"].notna()
    coverage = (b.assign(w=b["nat"].where(known, 0.0))
                  .groupby("BEA_Summary")["w"].sum())
    covered = set(coverage[coverage >= a.coverage_min].index)
    thin = coverage[coverage < a.coverage_min].sort_values()
    log(f"\nCensus coverage: {len(covered)} of {b['BEA_Summary'].nunique()} summaries "
        f"above {a.coverage_min:.0%}")
    if len(thin):
        log("  national breakdown used for: "
            + ", ".join(f"{k} ({v:.0%})" for k, v in thin.items()))

    rows_ca, rows_ro = [], []
    for s, g in b.groupby("BEA_Summary"):
        gi = g.set_index("BEA_Detail")
        nat = gi["nat"].fillna(0.0)
        for side, rcol, ocol, rows in (("CA", "R_CA", "out_ca", rows_ca),
                                       ("RoUS", "R_RoUS", "out_ro", rows_ro)):
            total_out = float(gi[ocol].sum())
            r = gi[rcol]
            if s in covered and r.fillna(0).sum() > 0:
                # details without census receipts take their national share,
                # scaled to the details that have one
                covered_nat = float(nat[r.notna()].sum())
                if r.isna().any() and covered_nat > 0:
                    scale = float(r[r.notna()].sum()) / covered_nat
                    r = r.copy()
                    r[r.isna()] = nat[r.isna()] * scale
                share = r.fillna(0.0)
                share = share / share.sum()
                alpha = 1.0 if side == "CA" else float(a.alpha_rous)
                if alpha < 1.0:
                    share = alpha * share + (1.0 - alpha) * nat
                    share = share / share.sum()
            else:
                share = nat / nat.sum() if nat.sum() > 0 else pd.Series(1 / len(gi), index=gi.index)
                alpha = 0.0

            new_out = share * total_out

            # Intensities keep their relative profile within the summary and are
            # rescaled so that summary emissions are unchanged.
            base = base_ca if side == "CA" else base_ro
            bi = base[base.BEA_Summary == s].set_index("BEA_Detail")
            d_cal = bi[f"D_cal_{side}"].reindex(gi.index).fillna(0.0)
            old_out = bi[f"DetailedOutput_CA_{side}"].reindex(gi.index).fillna(0.0)
            e_old = float((d_cal * old_out).sum())
            e_new = float((d_cal * new_out).sum())
            d_cal_new = d_cal * (e_old / e_new) if e_new > 0 else d_cal
            emissions = d_cal_new * new_out
            total_e = float(emissions.sum())

            for det in gi.index:
                rows.append({
                    "BEA_Summary": s, "BEA_Detail": det,
                    f"Census_Share_{side}": float(share[det]),
                    "X_Share_US": float(nat.get(det, np.nan)),
                    f"alpha_{side}": alpha,
                    f"{side}_Share_Used": float(share[det]),
                    f"DetailedOutput_CA_{side}": float(new_out[det]),
                    f"D_cal_{side}": float(d_cal_new[det]),
                    f"{side}_Direct_Emissions": float(emissions[det]),
                    f"{side}_Output_Weight": float(share[det]),
                    f"{side}_Emissions_Weight": float(emissions[det] / total_e) if total_e > 0 else 0.0,
                })

    os.makedirs(a.out_dir, exist_ok=True)
    f_ca = os.path.join(a.out_dir, "census_ca_weights.csv")
    f_ro = os.path.join(a.out_dir, "census_rous_weights.csv")
    pd.DataFrame(rows_ca).to_csv(f_ca, index=False)
    pd.DataFrame(rows_ro).to_csv(f_ro, index=False)

    log("\nChecks")
    failed = False
    for f, side, base in ((f_ca, "CA", base_ca), (f_ro, "RoUS", base_ro)):
        n = pd.read_csv(f)
        shares = n.groupby("BEA_Summary")[f"{side}_Share_Used"].sum()
        new_out = n.groupby("BEA_Summary")[f"DetailedOutput_CA_{side}"].sum()
        old_out = base.groupby("BEA_Summary")[f"DetailedOutput_CA_{side}"].sum()
        drift = ((new_out - old_out.reindex(new_out.index)).abs()
                 / old_out.reindex(new_out.index).replace(0, np.nan)).max()
        log(f"  {side:<5} shares sum to one: max error {abs(shares - 1).max():.2e} | "
            f"summary output preserved: max relative drift {drift:.2e} | {len(n)} rows")
        if abs(shares - 1).max() > 1e-9 or drift > 1e-9:
            failed = True
    if failed:
        raise SystemExit("a check failed; the weights were written but must not be used")

    log(f"\nWritten:\n   {f_ca}\n   {f_ro}")


if __name__ == "__main__":
    main()
