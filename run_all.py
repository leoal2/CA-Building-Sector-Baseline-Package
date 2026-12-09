"""Run Steps 1 to 4, then check the final workbook against validation/reference_final.csv.

The console shows the step messages; the full output, including useeior's
model-build log, is written to outputs/intermediate/run_all.log.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent
LOG = REPO / "outputs" / "intermediate" / "run_all.log"
STEPS = [
    "step1_build_economic_weights.py",
    "step2_build_detail_matrices.py",
    "step3_build_emissions_vectors.py",
    "step4_export_final.py",
]
# useeior INFO lines go to the log only, except download notices
R_INFO = re.compile(r"^\d{4}-\d{2}-\d{2} [\d:.]+ INFO::(?!.*download)", re.IGNORECASE)


def run(script: str, log) -> None:
    banner = f"\n{'=' * 80}\n{script}\n{'=' * 80}\n"
    print(banner, end="", flush=True)
    log.write(banner)
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    proc = subprocess.Popen([sys.executable, str(REPO / "scripts" / script)], cwd=REPO, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for raw in proc.stdout:
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        log.write(line + "\n")
        if line and not R_INFO.match(line):
            print(line, flush=True)
    if proc.wait() != 0:
        raise SystemExit(f"{script} failed (exit code {proc.returncode}); see {LOG}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--from-step", type=int, choices=range(1, 5), default=1,
                   help="start at this step; earlier outputs must already exist")
    p.add_argument("--skip-check", action="store_true", help="do not compare with the reference")
    a = p.parse_args()

    t0 = datetime.now()
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "w", encoding="utf-8") as log:
        log.write(f"run started {t0:%Y-%m-%d %H:%M:%S}\n")
        for script in STEPS[a.from_step - 1:]:
            run(script, log)
        if not a.skip_check:
            run("verify_outputs.py", log)
        done = f"\nDone in {datetime.now() - t0}. Result: {REPO / 'outputs' / 'ca_detailed_matrices.xlsx'}\n"
        print(done, end="")
        log.write(done)


if __name__ == "__main__":
    main()
