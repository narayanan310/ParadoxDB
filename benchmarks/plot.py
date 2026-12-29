"""Plot measured coverage and modeled cost with bootstrap intervals."""

import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parent.parent / "results")
    options = parser.parse_args()

    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    data = json.loads((options.output / "processed/summary.json").read_text())
    rows = data["methods"]
    names = [row["name"] for row in rows]
    means = [row["mean_cost"] for row in rows]
    def _ci(row):
        return row.get("stratified_cost_ci95") or row["cost_ci95"]
    def _cov(row):
        return row["per_decision_coverage"] if "per_decision_coverage" in row else row["coverage"]
    errors = [[max(0, row["mean_cost"] - _ci(row)[0]) for row in rows],
              [max(0, _ci(row)[1] - row["mean_cost"]) for row in rows]]
    figure, (coverage, cost) = plt.subplots(1, 2, figsize=(10, 5), layout="constrained")
    suite = data.get("suite", "warehouse")
    figure.suptitle(f"ParadoxDB {suite} evaluation · {data['runs']} seeded fixtures · {data['engine']}")
    bars = coverage.barh(names, [100 * _cov(row) for row in rows], color="#507c65")
    for bar, row in zip(bars, rows):
        if row["incorrect"]:
            coverage.text(min(bar.get_width(), 98), bar.get_y() + bar.get_height() / 2,
                          f" {row['incorrect']} wrong", va="center", ha="right", color="white", fontsize=8)
    coverage.set(xlabel="Decisions returned (%)", xlim=(0, 100), title="Decision coverage")
    coverage.invert_yaxis()
    cost.barh(names, means, xerr=errors, capsize=3, color="#355745")
    cost.set(xlabel="Cost units (mean and 95% bootstrap interval)", title="Modeled acquisition cost")
    cost.invert_yaxis()
    folder = options.output / "figures"
    folder.mkdir(parents=True, exist_ok=True)
    figure.savefig(folder / "coverage-and-cost.png", dpi=190)


if __name__ == "__main__":
    main()
