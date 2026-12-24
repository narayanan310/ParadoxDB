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
    errors = [[max(0, row["mean_cost"] - row["cost_ci95"][0]) for row in rows],
              [max(0, row["cost_ci95"][1] - row["mean_cost"]) for row in rows]]
    figure, (coverage, cost) = plt.subplots(1, 2, figsize=(10, 5), layout="constrained")
    figure.suptitle(f"ParadoxDB warehouse evaluation · {data['runs']} seeded fixtures · {data['engine']}")
    coverage.barh(names, [100 * row["coverage"] for row in rows], color="#507c65")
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
