# California Building Sector Baseline Package

Builds the detailed two-region (California and rest of the US) environmentally extended input-output matrices used for CARB's 2026 building sector embodied carbon baseline: output `x`, final demand `f`, `Z`, `A`, `L`, and direct and total greenhouse gas intensities `D` and `N`.

## Pipeline

| Step | Script | What it does |
|---|---|---|
| 1 | `scripts/step1_build_economic_weights.py` | Splits each BEA summary sector into detailed sectors using 2022 Economic Census receipts |
| 2 | `scripts/step2_build_detail_matrices.py` | Builds detailed `x`, `f`, `Z`, `A`, `L` from the two-region summary model, the US detailed structure and REMI 2022 final demand |
| 3 | `scripts/step3_build_emissions_vectors.py` | Allocates the CARB 2022 inventory (California) and the model emissions (rest of the US) to detailed sectors, then computes `D = E / x` and `N = D L` |
| 4 | `scripts/step4_export_final.py` | Writes the final workbook |

`scripts/USEEIO.py` builds the two useeior models from `modelspecs/`:

- `bea_model_us_detailed_2017`: national model, BEA detail, 2017 IO tables
- `bea_model_ca_summary_2022_after_TRACI`: California / rest-of-US model, BEA summary, 2022, stateior 0.4.0

## Requirements

- Windows or macOS. Tested with R 4.4.2 and useeior 1.7.1 on Windows, and R 4.6.1 and useeior 1.7.2 on macOS (Apple silicon); both reproduce the reference
- Python 3.11
- R with useeior 1.7.1:

  ```r
  install.packages("remotes")
  remotes::install_github("USEPA/useeior@v1.7.1")
  ```

- Internet access on the first run. useeior downloads the BEA, stateior, TRACI and import factor files it needs from the EPA Data Commons into its data folder (`%LOCALAPPDATA%` on Windows, `~/Library/Application Support` on macOS).

## Setup

Windows (PowerShell):

```powershell
git clone https://github.com/leoal2/CA-Building-Sector-Baseline-Package.git
cd CA-Building-Sector-Baseline-Package
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

macOS (Terminal):

```bash
git clone https://github.com/leoal2/CA-Building-Sector-Baseline-Package.git
cd CA-Building-Sector-Baseline-Package
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

With conda instead: `conda env create -f environment.yml`, then `conda activate ca-building-baseline`.

On Windows, R is found automatically in `%LOCALAPPDATA%\Programs\R` or `C:\Program Files\R`; otherwise set `R_HOME` to the R installation folder. On macOS, `R` must be on the `PATH` and built for the same processor as Python (both arm64 on Apple silicon).

Check the setup (use `.venv/bin/python` on macOS):

```powershell
.venv\Scripts\python -c "import sys; sys.path.insert(0, 'scripts'); import USEEIO; print('ok')"
```

## Run

```powershell
.venv\Scripts\python run_all.py
```

On macOS: `.venv/bin/python run_all.py`.

This runs Steps 1 to 4, then compares the result with `validation/reference_final.csv` and prints `PASS` or `FAIL`. A full run takes a few minutes; the first run takes longer while useeior downloads its data.

`--from-step 3` resumes after a completed step. Each step can also be run on its own; `--help` lists its options and default paths.

On the first run, `USEEIO.py` copies `inputs/flowsa/GHGc_state_CA_2022_v4d679b3_4d679b3.parquet` to `flowsa/FlowBySector/` in the useeior data folder, where the model spec expects it. It stops if a different file with the same name is already there.

## Inputs

| File | Content |
|---|---|
| `inputs/census/EC2200BASIC_CA.csv`, `EC2200BASIC_US.csv` | 2022 Economic Census (table EC2200BASIC), receipts, payroll and establishments by six-digit NAICS, thousand USD |
| `inputs/census_overrides.csv` | Receipts set explicitly where the Census publishes them at another level, with the reason for each |
| `inputs/base_weights_ca.csv`, `base_weights_rous.csv` | Summary output totals of the two-region model, national detailed output shares, and detailed direct intensities calibrated to summary emissions. Step 1 uses the summary totals and the relative intensity profile within each summary |
| `inputs/DetailedConcordanceQuery.csv` | 2022 NAICS to BEA detailed sector concordance |
| `inputs/inventory_with_new_naics.xlsx` | CARB 2022 GHG inventory mapped to NAICS, MMT CO2e |
| `inputs/reassign_rules.csv` | Inventory lines moved from the sector they are reported under to the sectors that carry the activity: off-road equipment fuel (NAICS 333120, 333132, 333924, 333999) and commercial building emissions reported under real estate (NAICS 531, split over 203 sectors from CEUS, RMP and Census data) |
| `inputs/remi_derived_inputs.xlsx` | REMI 2022 California final demand, regional purchase shares and REMI to BEA crosswalk |
| `inputs/flowsa/GHGc_state_CA_2022_v4d679b3_4d679b3.parquet` | Two-region GHG satellite table, flowsa method `GHGc_state_CA_2022` run at flowsa commit 4d679b3, with CEUS commercial combustion and RMP refrigerant attribution |
| `modelspecs/*.yml` | useeior model specifications |

## Outputs

`outputs/ca_detailed_matrices.xlsx` is the result:

- `CA_Detail_x`, `CA_Detail_f`, `CA_Detail_Z`, `CA_Detail_A`, `CA_Detail_L`: detailed economic system. Keys are `<BEA detail>/US-CA` and `<BEA detail>/RoUS`, 397 sectors per region, USD 2022
- `CA_Detail_D`, `CA_Detail_N`: direct and total intensities, kg CO2e/USD and MMT CO2e/USD
- `CA_Detail_Dx_MMT`, `CA_Detail_Nf_MMT`: direct emissions `D x` and footprint of final demand `N f`, MMT CO2e
- `CA_Summary_*`: the summary two-region model, for reference

The building sector baseline is `N y / 1e9` (MMT CO2e) for a building final demand vector `y` in USD. `y` is not part of this package.

`outputs/intermediate/` holds the Step 1 to 3 files read by the later steps (used by `--from-step`) and `run_all.log`, the full console output including the useeior build log.

## Validation

`validation/reference_final.csv` holds `x`, `f`, `D`, `N` and the column sums of `Z`, `A` and `L` from the run used for the 2026 baseline. `scripts/verify_outputs.py` compares a new run with it at a relative tolerance of 1e-9.

## Known limitations

- `452000/US-CA` has zero output but receives 0.22 MMT CO2e from the inventory allocation. This amount is not represented in `D`.
- `331110/US-CA` has zero output (see `census_overrides.csv`) but non-zero `Z` and `f`.
- Step 2 rescales the columns of `A` whose sum exceeds 1 to 0.999 (101 columns). `Z` is not rescaled, so `A` differs from `Z / x` for those columns.
- About 0.005 MMT CO2e of the inventory (NAICS 51511) is not mapped to a BEA sector.
