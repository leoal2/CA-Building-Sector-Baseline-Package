"""Step 3: detailed direct (D) and total (N) emission intensities, kg CO2e per USD.

California: the 2022 CARB inventory (MMT CO2e) is mapped to BEA sectors,
reassigned where a source sits under the equipment maker instead of the user,
pinned where a line resolves to one detailed sector, and spread over the rest
of each summary with the Step 1 emissions weights.
Rest of the US: summary emissions of the two-region model, split with the
Step 1 weights. D = E / x, N = D L.
"""
from __future__ import annotations

import argparse
import re
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

import USEEIO as EIO

REPO = Path(__file__).resolve().parents[1]
INTERMEDIATE = REPO / "outputs" / "intermediate"
TWO_REGION_MODEL_NAME = "bea_model_ca_summary_2022_after_TRACI"
TARGET_YEAR = "2022"

CLEAN_NEGATIVE_ROUS_WEIGHTS = True


def log(msg: str) -> None:
    print(msg, flush=True)


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def clean_naics(val) -> str:
    if pd.isna(val):
        return ""
    s = str(val).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s


def split_key(key: str) -> tuple[str, str]:
    s = str(key).strip()
    if "/" in s:
        a, b = s.split("/", 1)
        return a.strip(), b.strip()
    return s, ""


def standardize_bea_detail(series: pd.Series) -> pd.Series:
    s = series.astype(str).str.strip()
    s = s.str.replace(r"/(US|US-CA|RoUS|CA)$", "", regex=True)
    s = s.str.split("/", n=1).str[0].str.strip()
    return s


def as_float(x, default=0.0):
    try:
        return float(x)
    except Exception:
        return default


def pick_ghg_row(df: pd.DataFrame) -> str:
    idx = [str(i) for i in df.index]
    patterns = [r"greenhouse", r"\bghg\b", r"co2", r"carbon"]
    for pat in patterns:
        for i in idx:
            if pd.notna(i) and re.search(pat, i, re.IGNORECASE):
                return i
    return str(df.index[0])


def load_step2_outputs(step2_file: str):
    xls = pd.ExcelFile(step2_file)
    required = ["CA_Detailed_L", "CA_Detailed_x", "CA_Detailed_f"]
    for s in required:
        if s not in xls.sheet_names:
            raise ValueError(f"Step 2 workbook missing required sheet: {s}")

    L = pd.read_excel(xls, sheet_name="CA_Detailed_L", index_col=0)
    x_raw = pd.read_excel(xls, sheet_name="CA_Detailed_x")
    f_raw = pd.read_excel(xls, sheet_name="CA_Detailed_f")

    if not {"NAICS_Code", "x"}.issubset(x_raw.columns):
        raise ValueError("CA_Detailed_x must contain columns NAICS_Code and x")
    if not {"NAICS_Code", "f"}.issubset(f_raw.columns):
        raise ValueError("CA_Detailed_f must contain columns NAICS_Code and f")

    L.index = L.index.astype(str).str.strip()
    L.columns = L.columns.astype(str).str.strip()
    x_raw["NAICS_Code"] = x_raw["NAICS_Code"].astype(str).str.strip()
    f_raw["NAICS_Code"] = f_raw["NAICS_Code"].astype(str).str.strip()

    x_aligned = x_raw.set_index("NAICS_Code")["x"].reindex(L.columns).fillna(0.0)
    f_aligned = f_raw.set_index("NAICS_Code")["f"].reindex(L.columns).fillna(0.0)

    x_det = x_aligned.reset_index().rename(columns={"index": "NAICS_Code", "x": "x"})
    f_det = f_aligned.reset_index().rename(columns={"index": "NAICS_Code", "f": "f"})
    for df in (x_det, f_det):
        df["Detail"] = df["NAICS_Code"].apply(lambda k: split_key(k)[0])
        df["Region"] = df["NAICS_Code"].apply(lambda k: split_key(k)[1])

    return L, x_det, f_det


def load_inventory(inventory_file: str) -> pd.DataFrame:
    inv = pd.read_excel(inventory_file)
    if "NAICS_Code" not in inv.columns:
        raise ValueError("Inventory file must contain NAICS_Code")
    if TARGET_YEAR not in inv.columns:
        raise ValueError(f"Inventory file missing column {TARGET_YEAR}")

    if "Is_Household_F010" in inv.columns:
        inv = inv.loc[inv["Is_Household_F010"] != 1].copy()

    inv["NAICS_str"] = inv["NAICS_Code"].apply(clean_naics)
    inv[TARGET_YEAR] = inv[TARGET_YEAR].apply(as_float)

    inv_agg = (
        inv.groupby("NAICS_str", as_index=False)[TARGET_YEAR]
        .sum()
        .rename(columns={TARGET_YEAR: "E_Inv_MMT"})
    )
    return inv_agg


def load_concordance(concordance_file: str) -> pd.DataFrame:
    cw = pd.read_csv(concordance_file)
    needed = ["2022 NAICS", "BEA_Detail", "BEA_Summary"]
    for c in needed:
        if c not in cw.columns:
            raise ValueError(f"Concordance missing required column: {c}")

    cw = cw[needed].copy()
    cw["NAICS6"] = cw["2022 NAICS"].apply(clean_naics)
    cw["BEA_Detail"] = standardize_bea_detail(cw["BEA_Detail"])
    cw["BEA_Summary"] = cw["BEA_Summary"].astype(str).str.strip()
    return cw[["NAICS6", "BEA_Detail", "BEA_Summary"]].drop_duplicates().copy()


def load_step1_weights(ca_csv: str, rous_csv: str):
    w_ca = pd.read_csv(ca_csv)
    w_rous = pd.read_csv(rous_csv)

    for col in ["BEA_Detail", "BEA_Summary", "CA_Emissions_Weight"]:
        if col not in w_ca.columns:
            raise ValueError(f"CA Step 1 CSV missing column: {col}")
    for col in ["BEA_Detail", "BEA_Summary", "RoUS_Emissions_Weight"]:
        if col not in w_rous.columns:
            raise ValueError(f"RoUS Step 1 CSV missing column: {col}")

    w_ca["BEA_Detail"] = standardize_bea_detail(w_ca["BEA_Detail"])
    w_ca["BEA_Summary"] = w_ca["BEA_Summary"].astype(str).str.strip()
    w_ca["CA_Emissions_Weight"] = pd.to_numeric(w_ca["CA_Emissions_Weight"], errors="coerce").fillna(0.0)

    w_rous["BEA_Detail"] = standardize_bea_detail(w_rous["BEA_Detail"])
    w_rous["BEA_Summary"] = w_rous["BEA_Summary"].astype(str).str.strip()
    w_rous["RoUS_Emissions_Weight"] = pd.to_numeric(w_rous["RoUS_Emissions_Weight"], errors="coerce").fillna(0.0)

    return w_ca, w_rous



def output_lookup(x_det) -> dict:
    """Output per sector-region key, whatever shape Step 2 returned it in."""
    if isinstance(x_det, pd.DataFrame):
        if {"NAICS_Code", "x"} <= set(x_det.columns):
            return {str(k): float(v) for k, v in zip(x_det["NAICS_Code"], x_det["x"])}
        t = x_det.T if x_det.shape[0] == 1 and x_det.shape[1] > 1 else x_det
        num = [c for c in t.columns if pd.api.types.is_numeric_dtype(t[c])]
        if not num:
            raise SystemExit("Step 2 output table has no numeric column")
        return {str(k): float(v) for k, v in zip(t.index.astype(str), t[num[-1]])}
    return {str(k): float(v) for k, v in dict(x_det).items()}


def output_of(lookup: dict, detail: str) -> float:
    for form in (f"{detail}/US-CA", f"{detail}/CA", str(detail)):
        if form in lookup:
            return lookup[form]
    return 0.0


def load_reassignment_rules(path, x_det) -> dict:
    """Inventory lines to redirect, as {inventory NAICS: {BEA detail: share}}.

    The inventory is organised by emission source, the model by producing
    industry. Where a source is attached to the industry that MAKES a piece of
    equipment rather than the one that OPERATES it, the emissions land in the
    wrong place. Off-road construction equipment fuel, for instance, is
    reported under the factories that assemble excavators. These rules move
    such lines to the sectors responsible for the activity.

    File columns: NAICS, BEA_Detail, Share. Shares are renormalised per NAICS,
    so the inventory total is preserved. Leave Share empty for every row of a
    NAICS to split by the destinations' California output instead.

    Use the code as it appears in the inventory, not the BEA code. They differ:
    oil drilling equipment is 333132 in the inventory and 333130 in BEA, and a
    rule written on the wrong one silently never fires.
    """
    if not path:
        return {}
    r = pd.read_csv(path, dtype=str)
    if not {"NAICS", "BEA_Detail"} <= set(r.columns):
        raise SystemExit("the rules file needs NAICS and BEA_Detail columns")
    if "Share" not in r.columns:
        r["Share"] = np.nan
    r["NAICS"] = r["NAICS"].astype(str).str.strip()
    r["BEA_Detail"] = r["BEA_Detail"].astype(str).str.strip()
    r["Share"] = pd.to_numeric(r["Share"], errors="coerce")

    lookup = output_lookup(x_det)
    rules = {}
    for n, g in r.groupby("NAICS"):
        if g["Share"].notna().all():
            w = g.set_index("BEA_Detail")["Share"]
        else:
            w = pd.Series({d: output_of(lookup, d) for d in g["BEA_Detail"]})
            if w.sum() <= 0:
                raise SystemExit(f"{n}: no output found for {list(g['BEA_Detail'])}; "
                                 "state the shares explicitly")
            log(f"  {n}: split by destination output")
        # A destination without output cannot carry emissions: its intensity
        # would be undefined and the quantity would drop out of D.
        dead = [d for d in w.index if output_of(lookup, d) <= 0]
        if dead:
            log(f"  {n}: dropping {len(dead)} destination(s) with no output {dead[:6]}")
            w = w.drop(index=dead)
            if w.sum() <= 0:
                raise SystemExit(f"{n}: every destination is without output")
        w = w / w.sum()
        rules[n] = w.to_dict()
        top = ", ".join(f"{d} {v:.2f}" for d, v in w.sort_values(ascending=False).head(3).items())
        log(f"  {n}: {len(w)} destination(s), largest {top}")
    return rules


def map_inventory_to_summary(inv_agg: pd.DataFrame, cw: pd.DataFrame, w_ca: pd.DataFrame,
                             rules: dict | None = None):
    """Inventory to BEA summaries, with reassignment and pinning.

    Two departures from a plain weighted split:

    Reassignment. Lines listed in the rules file go straight to the sectors
    named there, bypassing the concordance.

    Pinning. When a line resolves to a single BEA detail, that detail is
    recorded so the allocation step can assign the amount directly instead of
    rolling it up to the summary and splitting it again by weights. 61 of the
    89 non-zero inventory lines resolve uniquely, carrying 83% of the total, so
    without pinning most of the inventory's own resolution is discarded.

    Returns the summary totals and the pinned amounts per detail.
    """
    rules = rules or {}
    w_detail = w_ca.set_index("BEA_Detail")["CA_Emissions_Weight"].to_dict()
    det2sum = cw.drop_duplicates("BEA_Detail").set_index("BEA_Detail")["BEA_Summary"].to_dict()
    mapped, pinned, moved = [], {}, 0.0

    for r in inv_agg.itertuples(index=False):
        na = r.NAICS_str
        E = float(r.E_Inv_MMT)

        if na in rules:
            for d, share in rules[na].items():
                bs = det2sum.get(d)
                if bs is None:
                    raise SystemExit(f"destination {d} is not in the concordance")
                pinned[d] = pinned.get(d, 0.0) + E * share
                mapped.append({"BEA_Summary": bs, "E_CA_Inv_MMT": E * share})
            moved += E
            continue

        children = cw[cw["NAICS6"].str.startswith(na)]
        if children.empty:
            continue

        details = sorted(children["BEA_Detail"].dropna().astype(str).unique().tolist())
        if len(details) == 1 and E != 0.0:
            pinned[details[0]] = pinned.get(details[0], 0.0) + E

        sum_w = {}
        for _, ch in children.iterrows():
            bd = ch["BEA_Detail"]
            bs = ch["BEA_Summary"]
            w = w_detail.get(bd, np.nan)
            if pd.isna(w) or w <= 0:
                w = 1.0
            sum_w[bs] = sum_w.get(bs, 0.0) + float(w)

        total_w = float(sum(sum_w.values()))
        if total_w <= 0:
            uniq = sorted(children["BEA_Summary"].unique().tolist())
            for bs in uniq:
                mapped.append({"BEA_Summary": bs, "E_CA_Inv_MMT": E / len(uniq)})
        else:
            for bs, w in sum_w.items():
                mapped.append({"BEA_Summary": bs, "E_CA_Inv_MMT": E * (w / total_w)})

    if moved:
        log(f"  reassigned: {moved:.4f} MMT")
    log(f"  pinned: {len(pinned)} detailed sector(s), {sum(pinned.values()):.2f} MMT")
    if not mapped:
        return pd.DataFrame(columns=["BEA_Summary", "E_CA_Inv_MMT"]), pinned
    summary = pd.DataFrame(mapped).groupby("BEA_Summary", as_index=False)["E_CA_Inv_MMT"].sum()
    return summary, pinned


def allocate_summary_to_detail(
    weights_df: pd.DataFrame,
    summary_df: pd.DataFrame,
    weight_col: str,
    summary_value_col: str,
    out_detail_value_col: str,
    clean_negatives: bool = False,
) -> pd.DataFrame:
    wt = weights_df.copy()
    wt[weight_col] = pd.to_numeric(wt[weight_col], errors="coerce").fillna(0.0)

    if clean_negatives:
        wt.loc[wt[weight_col] < 0, weight_col] = 0.0
        s = wt.groupby("BEA_Summary")[weight_col].transform("sum")
        wt[weight_col] = np.where(s > 0, wt[weight_col] / s, 0.0)

    merged = wt.merge(summary_df, on="BEA_Summary", how="left")
    merged[summary_value_col] = pd.to_numeric(merged[summary_value_col], errors="coerce").fillna(0.0)
    merged[out_detail_value_col] = merged[summary_value_col] * merged[weight_col]

    grp = merged.groupby("BEA_Summary", as_index=False).agg(
        total=(summary_value_col, "first"),
        allocated=(out_detail_value_col, "sum"),
        n_details=("BEA_Detail", "count"),
    )
    grp["gap"] = grp["total"] - grp["allocated"]
    needs = grp[(grp["gap"].abs() > 1e-9) & (grp["total"].abs() > 1e-12)].copy()

    extra_rows = []
    for r in needs.itertuples(index=False):
        bs = r.BEA_Summary
        total = float(r.total)
        block = merged[merged["BEA_Summary"] == bs]

        if block.empty:
            extra_rows.append(
                {
                    "BEA_Detail": f"UNALLOCATED_{bs}",
                    "BEA_Summary": bs,
                    out_detail_value_col: total,
                }
            )
            continue

        usable = block["BEA_Detail"].dropna().astype(str).tolist()
        usable = [u for u in usable if u]
        if not usable:
            extra_rows.append(
                {
                    "BEA_Detail": f"UNALLOCATED_{bs}",
                    "BEA_Summary": bs,
                    out_detail_value_col: total,
                }
            )
            continue

        equal_share = total / len(usable)
        merged.loc[merged["BEA_Summary"] == bs, out_detail_value_col] = 0.0
        for bd in usable:
            extra_rows.append(
                {
                    "BEA_Detail": bd,
                    "BEA_Summary": bs,
                    out_detail_value_col: equal_share,
                }
            )

    base = merged[["BEA_Detail", "BEA_Summary", out_detail_value_col]].copy()
    if extra_rows:
        extra = pd.DataFrame(extra_rows)
        out = pd.concat([base, extra], ignore_index=True)
        out = out.groupby(["BEA_Detail", "BEA_Summary"], as_index=False)[out_detail_value_col].sum()
    else:
        out = base.groupby(["BEA_Detail", "BEA_Summary"], as_index=False)[out_detail_value_col].sum()

    return out


def build_ca_detail_emissions(inv_summary: pd.DataFrame, w_ca: pd.DataFrame,
                              pinned: dict | None = None, x_det=None) -> pd.DataFrame:
    """Summary totals down to detailed sectors, pinned amounts assigned first.

    Within each summary, sectors that the inventory resolves to directly take
    their amount as given; whatever remains is spread over the others by
    emissions weight. Sectors with no output are excluded, since an intensity
    of emissions over zero output is undefined and the quantity would simply
    vanish from D.
    """
    pinned = dict(pinned or {})
    if not pinned:
        return allocate_summary_to_detail(
            weights_df=w_ca,
            summary_df=inv_summary,
            weight_col="CA_Emissions_Weight",
            summary_value_col="E_CA_Inv_MMT",
            out_detail_value_col="E_CA_detail_MMT",
            clean_negatives=False,
        )

    lookup = output_lookup(x_det) if x_det is not None else None
    w = w_ca.copy()
    w["BEA_Detail"] = w["BEA_Detail"].astype(str)
    w["CA_Emissions_Weight"] = pd.to_numeric(w["CA_Emissions_Weight"], errors="coerce").fillna(0.0)
    totals = inv_summary.set_index("BEA_Summary")["E_CA_Inv_MMT"].to_dict()

    rows, negative_residual = [], 0
    for summary, g in w.groupby("BEA_Summary"):
        details = g["BEA_Detail"].tolist()
        if not details:
            continue
        if lookup is not None:
            alive = [d for d in details if output_of(lookup, d) > 0]
            if alive and len(alive) < len(details):
                orphaned = sum(pinned.pop(d, 0.0) for d in details if d not in alive)
                if orphaned:
                    for d in alive:
                        pinned[d] = pinned.get(d, 0.0) + orphaned / len(alive)
                    log(f"  {summary}: {orphaned:.4f} MMT moved off sectors with no output")
                details = alive
                g = g[g["BEA_Detail"].isin(alive)]

        total = float(totals.get(summary, 0.0))
        pins = {d: float(pinned.get(d, 0.0)) for d in details}
        residual = total - sum(pins.values())
        if residual < -1e-9:
            negative_residual += 1
            log(f"  WARNING {summary}: pinned {sum(pins.values()):.4f} exceeds total {total:.4f} MMT")

        weights = g.set_index("BEA_Detail")["CA_Emissions_Weight"].clip(lower=0.0)
        if weights.sum() > 0:
            weights = weights / weights.sum()
        else:
            # no emissions weight in this summary; fall back to output share
            ow = (g.set_index("BEA_Detail")["CA_Output_Weight"].clip(lower=0.0)
                  if "CA_Output_Weight" in g.columns else pd.Series(0.0, index=details))
            weights = ow / ow.sum() if ow.sum() > 0 else pd.Series(1.0 / len(details), index=details)

        for d in details:
            rows.append({"BEA_Detail": d, "BEA_Summary": summary,
                         "E_CA_detail_MMT": pins[d] + residual * float(weights.get(d, 0.0))})

    if negative_residual:
        log(f"  {negative_residual} summary(ies) with a negative residual, worth checking")
    return (pd.DataFrame(rows)
            .groupby(["BEA_Detail", "BEA_Summary"], as_index=False)["E_CA_detail_MMT"].sum())


def extract_rous_summary_totals_mmt() -> pd.DataFrame:
    model = EIO.Results(TWO_REGION_MODEL_NAME, region="CA")

    if model.D is None or model.x is None:
        raise ValueError("Two-region summary model missing D or x")

    D = pd.DataFrame(model.D)
    x = model.x["x"].copy()

    x_aligned = x.reindex(D.columns).fillna(0.0)
    ghg_row = pick_ghg_row(D)
    d = D.loc[ghg_row].astype(float)

    e_mmt = (d * x_aligned) / 1e9
    keys = e_mmt.index.astype(str)
    mask_rous = pd.Series(keys).str.endswith("/RoUS").values
    e_rous = e_mmt[mask_rous]

    rous_df = pd.DataFrame(
        {
            "Key": e_rous.index.astype(str),
            "BEA_Summary": e_rous.index.astype(str).str.split("/").str[0],
            "E_RoUS_MMT": e_rous.values,
        }
    )
    return rous_df.groupby("BEA_Summary", as_index=False)["E_RoUS_MMT"].sum()


def build_rous_detail_emissions(rous_summary: pd.DataFrame, w_rous: pd.DataFrame) -> pd.DataFrame:
    return allocate_summary_to_detail(
        weights_df=w_rous,
        summary_df=rous_summary,
        weight_col="RoUS_Emissions_Weight",
        summary_value_col="E_RoUS_MMT",
        out_detail_value_col="E_RoUS_detail_MMT",
        clean_negatives=CLEAN_NEGATIVE_ROUS_WEIGHTS,
    )


def build_D_from_detail_emissions(x_det: pd.DataFrame, ca_detail: pd.DataFrame, rous_detail: pd.DataFrame) -> pd.DataFrame:
    E_CA = ca_detail.groupby("BEA_Detail", as_index=False)["E_CA_detail_MMT"].sum().set_index("BEA_Detail")["E_CA_detail_MMT"].to_dict()
    E_RO = rous_detail.groupby("BEA_Detail", as_index=False)["E_RoUS_detail_MMT"].sum().set_index("BEA_Detail")["E_RoUS_detail_MMT"].to_dict()

    rec = []
    for r in x_det.itertuples(index=False):
        key = r.NAICS_Code
        detail = r.Detail
        region = r.Region
        xval = float(r.x)

        if region == "US-CA":
            E = float(E_CA.get(detail, 0.0))
        elif region == "RoUS":
            E = float(E_RO.get(detail, 0.0))
        else:
            E = 0.0

        D_mmt = (E / xval) if xval > 0 else 0.0
        # Values this small are floating-point residue, not quantities. Left
        # alone they surface in the public workbook as negative numbers.
        if abs(D_mmt) < 1e-18:
            D_mmt = 0.0
        rec.append(
            {
                "NAICS_Code": key,
                "D_MMT_per_$": D_mmt,
                "D_kg_per_$": D_mmt * 1e9,
            }
        )

    D_long = pd.DataFrame(rec)
    D_row = pd.DataFrame(
        [
            D_long["D_MMT_per_$"].to_numpy(dtype=float),
            D_long["D_kg_per_$"].to_numpy(dtype=float),
        ],
        index=["CO2e_MMT_per_$", "CO2e_kg_per_$"],
        columns=D_long["NAICS_Code"].astype(str).tolist(),
    )
    return D_row


def compute_N(L: pd.DataFrame, D_row: pd.DataFrame) -> pd.DataFrame:
    L_mat = L.values.astype(float)
    D_mat = D_row.values.astype(float)
    N_mat = D_mat @ L_mat
    return pd.DataFrame(N_mat, index=D_row.index, columns=L.columns)


def export_outputs(out_excel: str, D_row: pd.DataFrame, N_row: pd.DataFrame,
                   qc: pd.DataFrame | None = None) -> None:
    out_path = Path(out_excel)
    ensure_parent(out_path)

    D_out = D_row.reset_index().rename(columns={"index": "Flow"})
    N_out = N_row.reset_index().rename(columns={"index": "Flow"})

    with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
        D_out.to_excel(writer, sheet_name="CA_Detailed_D", index=False)
        N_out.to_excel(writer, sheet_name="CA_Detailed_N", index=False)
        if qc is not None:
            qc.to_excel(writer, sheet_name="QC_CA_Allocation", index=False)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Step 3: detailed D and N.")
    p.add_argument("--step2-file", default=str(INTERMEDIATE / "ca_detailed_step2.xlsx"))
    p.add_argument("--inventory-file", default=str(REPO / "inputs" / "inventory_with_new_naics.xlsx"))
    p.add_argument("--concordance-file", default=str(REPO / "inputs" / "DetailedConcordanceQuery.csv"))
    p.add_argument("--weights-ca", default=str(INTERMEDIATE / "census_ca_weights.csv"))
    p.add_argument("--weights-rous", default=str(INTERMEDIATE / "census_rous_weights.csv"))
    p.add_argument("--reassign", default=str(REPO / "inputs" / "reassign_rules.csv"),
                   help="CSV NAICS,BEA_Detail,Share; pass an empty string to disable")
    p.add_argument("--out-step3", default=str(INTERMEDIATE / "ca_detailed_step3.xlsx"))
    return p.parse_args()


def main() -> None:
    t0 = datetime.now()
    args = parse_args()

    log("Loading Step 2 outputs")
    L, x_det, _ = load_step2_outputs(args.step2_file)

    log("Loading inventory, concordance, and Step 1 weights")
    inv_agg = load_inventory(args.inventory_file)
    cw = load_concordance(args.concordance_file)
    w_ca, w_rous = load_step1_weights(args.weights_ca, args.weights_rous)

    log("Reassignment rules")
    rules = load_reassignment_rules(args.reassign, x_det)
    if not rules:
        log("  none")

    log("Building CA detail emissions")
    baseline_summary = map_inventory_to_summary(inv_agg, cw, w_ca)[0]
    reference = build_ca_detail_emissions(baseline_summary, w_ca)
    inv_summary, pinned = map_inventory_to_summary(inv_agg, cw, w_ca, rules)
    ca_detail = build_ca_detail_emissions(inv_summary, w_ca, pinned, x_det)

    log("Building RoUS detail emissions")
    rous_summary = extract_rous_summary_totals_mmt()
    rous_detail = build_rous_detail_emissions(rous_summary, w_rous)

    log("Building D and N")
    D_row = build_D_from_detail_emissions(x_det, ca_detail, rous_detail)
    N_row = compute_N(L, D_row)

    before = reference.groupby("BEA_Detail")["E_CA_detail_MMT"].sum()
    after = ca_detail.groupby("BEA_Detail")["E_CA_detail_MMT"].sum()
    qc = pd.DataFrame({"E_before_MMT": before, "E_after_MMT": after}).fillna(0.0)
    qc["delta_MMT"] = qc.E_after_MMT - qc.E_before_MMT
    qc["pinned"] = [1 if i in pinned else 0 for i in qc.index]
    qc["reassigned_to"] = [1 if any(i in v for v in rules.values()) else 0 for i in qc.index]
    qc = qc.sort_values("delta_MMT", key=np.abs, ascending=False).reset_index()

    log("")
    log(f"  allocation total before corrections : {qc.E_before_MMT.sum():.4f} MMT")
    log(f"  allocation total after corrections  : {qc.E_after_MMT.sum():.4f} MMT")
    lookup = output_lookup(x_det)
    lost = sum(float(r.E_CA_detail_MMT) for r in ca_detail.itertuples(index=False)
               if output_of(lookup, r.BEA_Detail) <= 0)
    if lost > 1e-9:
        log(f"  WARNING: {lost:.6f} MMT sits on sectors with no output and is absent from D")
    else:
        log("  conservation checked: nothing allocated to a sector without output")
    log("  12 largest shifts:")
    for r in qc.head(12).itertuples(index=False):
        tag = " <- reassigned" if r.reassigned_to else ""
        log(f"    {r.BEA_Detail:<10} {r.E_before_MMT:9.4f} -> {r.E_after_MMT:9.4f} "
            f"({r.delta_MMT:+.4f}){tag}")

    export_outputs(args.out_step3, D_row, N_row, qc)

    log(f"Wrote {args.out_step3}")
    log(f"Done in {datetime.now() - t0}")


if __name__ == "__main__":
    main()