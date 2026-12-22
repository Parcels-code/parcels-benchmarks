"""Append one ASV run to the dashboard history (history.json on the gh-pages branch).

The dashboard (dashboard/index.html) plots the most recent runs from this file. The
history keeps every run, so it also serves as a permanent record of the results:
the workflow's artifacts expire after 90 days.

Only uses the standard library, so it runs without the pixi environment.
"""

import argparse
import hashlib
import itertools
import json
import re
from datetime import UTC, datetime
from pathlib import Path


def clean_param(value):
    """ASV stores parameters as their repr: "'as_file'", "<function AdvectionRK2_3D>"."""
    value = value.strip()
    if m := re.fullmatch(r"<(?:function|class) ([\w.]+)(?: at 0x[0-9a-f]+)?>", value):
        return m.group(1)
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def find_results_file(results_dir, commit):
    candidates = [
        p
        for p in Path(results_dir).glob(f"{commit[:8]}-*.json")
        if p.name != "machine.json"
    ]
    if len(candidates) != 1:
        raise SystemExit(
            f"Expected one results file for {commit[:8]} in {results_dir}, "
            f"found {[p.name for p in candidates]}"
        )
    return candidates[0]


def code_version(benchmarks_dir, name):
    """Fingerprint of the benchmark's module source.

    ASV's own benchmark version only hashes the benchmark method, so it misses
    changes to helpers or module constants (e.g. which data is loaded).
    """
    module = Path(benchmarks_dir) / f"{name.split('.')[0]}.py"
    if not module.exists():
        return None
    return hashlib.sha256(module.read_bytes()).hexdigest()[:12]


def read_run(results_file, benchmarks_file, benchmarks_dir):
    """Flatten an ASV results file to {key: {"value", "code"}} and benchmark metadata."""
    results = json.loads(Path(results_file).read_text())
    benchmarks = json.loads(Path(benchmarks_file).read_text())
    columns = results["result_columns"]

    values, meta = {}, {}
    for name, row in results["results"].items():
        row = dict(zip(columns, row, strict=False))  # ASV drops trailing empty columns
        info = benchmarks.get(name, {})
        param_names = info.get("param_names", [])
        params = row.get("params") or []
        combos = list(itertools.product(*params)) if params else [()]
        result = row.get("result")
        if not isinstance(result, list):
            result = [result] * len(combos)
        for combo, value in zip(combos, result, strict=True):
            label = ", ".join(
                f"{n}={clean_param(v)}" for n, v in zip(param_names, combo, strict=True)
            )
            key = f"{name}({label})" if label else name
            # NaN (skipped) and None (failed) both become null
            if isinstance(value, float) and value != value:
                value = None
            values[key] = {"value": value, "code": code_version(benchmarks_dir, name)}
            meta[key] = {
                "name": name,
                "params": label,
                "unit": info.get("unit", ""),
                "type": info.get("type", ""),
            }
    return values, meta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-dir", required=True, help="results/<machine>")
    parser.add_argument("--benchmarks-json", required=True)
    parser.add_argument(
        "--benchmarks-dir", required=True, help="the benchmarks/ that was run"
    )
    parser.add_argument("--history", required=True, help="history.json to update")
    parser.add_argument("--parcels-sha", required=True)
    parser.add_argument("--parcels-repo", required=True)
    parser.add_argument("--parcels-ref", required=True)
    parser.add_argument("--benchmarks-sha", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--run-url", required=True)
    parser.add_argument("--date", help="ISO 8601; default now")
    args = parser.parse_args()

    results_file = find_results_file(args.results_dir, args.parcels_sha)
    values, meta = read_run(results_file, args.benchmarks_json, args.benchmarks_dir)
    machine = json.loads((Path(args.results_dir) / "machine.json").read_text())

    history_path = Path(args.history)
    history = (
        json.loads(history_path.read_text())
        if history_path.exists()
        else {"runs": [], "benchmarks": {}}
    )
    if any(str(r["run_id"]) == str(args.run_id) for r in history["runs"]):
        print(f"Run {args.run_id} is already in {history_path}")
        return

    history["benchmarks"].update(meta)
    history["runs"].append(
        {
            "run_id": str(args.run_id),
            "run_url": args.run_url,
            "date": args.date or datetime.now(UTC).isoformat(timespec="seconds"),
            "machine": machine.get("machine", ""),
            "parcels_repo": args.parcels_repo,
            "parcels_ref": args.parcels_ref,
            "parcels_sha": args.parcels_sha,
            "benchmarks_sha": args.benchmarks_sha,
            "results": values,
        }
    )
    history["runs"].sort(key=lambda r: r["date"])
    history_path.write_text(json.dumps(history, indent=1) + "\n")
    print(f"Added run {args.run_id} ({len(values)} results) to {history_path}")


if __name__ == "__main__":
    main()
