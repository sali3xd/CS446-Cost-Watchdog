"""
Analyze Cost Watchdog experiment results.

Reads the newest results/raw_results_*.csv (or a path you pass) and writes, into results/:
  summary.csv                      p50 / p95 / min / max per arm, per run and pooled
  summary.md                       the same numbers as a Markdown table, ready for the report
  verdict.txt                      hypothesis verdict with the numbers behind it
  fig1_warm_duration_by_run.png    every warm scan, per run and arm (box + points)
  fig2_p50_p95.png                 pooled p50 / p95 per arm, with each run's value shown
  fig3_ecdf.png                    cumulative distribution of warm scan duration per arm
  fig4_cold_start.png              cold-start time (init + scan) per run and arm

Hypothesis tested:
  Raising Lambda memory from 128 MB to 512 MB cuts the p95 warm scan duration by at least 30%.
  Supported   = pooled reduction >= 30% AND every run's reduction >= 30%
  Refuted     = pooled reduction <  30% AND every run's reduction <  30%
  Conditional = anything in between (the runs disagree)

Usage:  python3 analyze.py [path/to/raw_results.csv]
Needs:  numpy, matplotlib   (pip3 install --user numpy matplotlib)
"""
import csv
import glob
import os
import sys

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

THRESHOLD = 0.30          # hypothesis threshold: at least 30% faster at p95
BASE, TREAT = 128, 512    # arms in MB
COLORS = {BASE: "#257de0", TREAT: "#f47230"}
LABELS = {BASE: "128 MB (baseline)", TREAT: "512 MB"}
PRICE_PER_GB_S = 0.0000166667   # Lambda x86 compute price, us-east-1
PRICE_PER_REQUEST = 0.20 / 1_000_000
TEXT, MUTED, GRID = "#1f2328", "#5b6470", "#e6e8eb"

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(HERE, "..", "results")


def load(path):
    rows = []
    with open(path) as f:
        for r in csv.DictReader(f):
            if r["error"]:
                continue
            rows.append({
                "run": int(r["run"]), "arm": int(r["arm_mb"]),
                "cold": r["cold"] == "True",
                "duration": float(r["duration_ms"]),
                "billed": float(r["billed_ms"]),
                "init": float(r["init_ms"]) if r["init_ms"] else 0.0,
                "found": r["idle_resources"],
            })
    return rows


def pct(values, q):
    return float(np.percentile(values, q))


def style(ax):
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=10)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else max(
        glob.glob(os.path.join(RESULTS, "raw_results_*.csv")), key=os.path.getmtime, default=None)
    if not path:
        sys.exit("No results/raw_results_*.csv found. Run run_experiment.py first.")
    rows = load(path)
    runs = sorted({r["run"] for r in rows})
    warm = {(a, k): [r["duration"] for r in rows if r["arm"] == a and r["run"] == k and not r["cold"]]
            for a in (BASE, TREAT) for k in runs}
    pooled = {a: [d for k in runs for d in warm[(a, k)]] for a in (BASE, TREAT)}

    # ---------- summary table ----------
    table = []
    for a in (BASE, TREAT):
        for k in runs + ["all"]:
            v = pooled[a] if k == "all" else warm[(a, k)]
            table.append({"arm_mb": a, "run": k, "n": len(v), "p50_ms": round(pct(v, 50), 1),
                          "p95_ms": round(pct(v, 95), 1), "min_ms": round(min(v), 1),
                          "max_ms": round(max(v), 1)})
    with open(os.path.join(RESULTS, "summary.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(table[0]))
        w.writeheader()
        w.writerows(table)

    # ---------- hypothesis ----------
    def reduction(b, t, q):
        return 1 - pct(t, q) / pct(b, q)
    red_p95 = reduction(pooled[BASE], pooled[TREAT], 95)
    red_p50 = reduction(pooled[BASE], pooled[TREAT], 50)
    run_red = {k: reduction(warm[(BASE, k)], warm[(TREAT, k)], 95) for k in runs}

    rng = np.random.default_rng(446)
    b, t = np.array(pooled[BASE]), np.array(pooled[TREAT])
    boots = [1 - np.percentile(rng.choice(t, t.size), 95) / np.percentile(rng.choice(b, b.size), 95)
             for _ in range(5000)]
    ci_lo, ci_hi = np.percentile(boots, [2.5, 97.5])

    if red_p95 >= THRESHOLD and all(v >= THRESHOLD for v in run_red.values()):
        verdict = "SUPPORTED"
    elif red_p95 < THRESHOLD and all(v < THRESHOLD for v in run_red.values()):
        verdict = "REFUTED"
    else:
        verdict = "CONDITIONAL"

    cost = {}
    for a in (BASE, TREAT):
        billed = [r["billed"] for r in rows if r["arm"] == a and not r["cold"]]
        cost[a] = (np.median(billed) / 1000) * (a / 1024) * PRICE_PER_GB_S * 1_000_000 \
            + PRICE_PER_REQUEST * 1_000_000
    cold = {(a, k): [r["init"] + r["duration"] for r in rows if r["arm"] == a and r["run"] == k and r["cold"]]
            for a in (BASE, TREAT) for k in runs}
    found = sorted({r["found"] for r in rows})

    lines = [
        f"Data file: {os.path.basename(path)}",
        f"Hypothesis: 512 MB cuts p95 warm scan duration by >= {THRESHOLD:.0%} vs 128 MB.",
        "",
        f"Pooled p95: 128 MB = {pct(pooled[BASE], 95):.1f} ms, 512 MB = {pct(pooled[TREAT], 95):.1f} ms"
        f"  ->  reduction {red_p95:.1%} (95% bootstrap CI {ci_lo:.1%} to {ci_hi:.1%})",
        f"Pooled p50: 128 MB = {pct(pooled[BASE], 50):.1f} ms, 512 MB = {pct(pooled[TREAT], 50):.1f} ms"
        f"  ->  reduction {red_p50:.1%}",
        "Per-run p95 reduction: " + ", ".join(f"run {k}: {v:.1%}" for k, v in run_red.items()),
        "",
        f"VERDICT: {verdict}",
        "",
        "Cost per 1 million warm scans (median billed duration, compute + request fee):",
        f"  128 MB: ${cost[BASE]:.2f}    512 MB: ${cost[TREAT]:.2f}",
        "Cold start (init + scan), ms: " + "; ".join(
            f"{a} MB run {k}: {cold[(a, k)][0]:.0f}" for a in (BASE, TREAT) for k in runs if cold[(a, k)]),
        f"Idle-resource counts returned across all scans: {found}",
        f"Warm samples per arm: 128 MB n={len(pooled[BASE])}, 512 MB n={len(pooled[TREAT])}",
    ]
    report = "\n".join(lines)
    print(report)
    with open(os.path.join(RESULTS, "verdict.txt"), "w") as f:
        f.write(report + "\n")

    md = ["| Arm | Run | n | p50 (ms) | p95 (ms) | min (ms) | max (ms) |",
          "|---|---|---|---|---|---|---|"]
    md += [f"| {r['arm_mb']} MB | {r['run']} | {r['n']} | {r['p50_ms']} | {r['p95_ms']} | "
           f"{r['min_ms']} | {r['max_ms']} |" for r in table]
    with open(os.path.join(RESULTS, "summary.md"), "w") as f:
        f.write("\n".join(md) + "\n")

    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 11, "text.color": TEXT,
                         "axes.labelcolor": MUTED})

    # ---------- fig 1: every warm scan, per run ----------
    fig, ax = plt.subplots(figsize=(9, 5), dpi=160)
    style(ax)
    for i, k in enumerate(runs):
        for j, a in enumerate((BASE, TREAT)):
            x = i * 3 + j
            v = warm[(a, k)]
            ax.boxplot([v], positions=[x], widths=0.55, showfliers=False, patch_artist=True,
                       boxprops=dict(facecolor="none", edgecolor=COLORS[a], linewidth=1.5),
                       medianprops=dict(color=COLORS[a], linewidth=2),
                       whiskerprops=dict(color=COLORS[a]), capprops=dict(color=COLORS[a]))
            jitter = rng.uniform(-0.18, 0.18, len(v))
            ax.scatter(x + jitter, v, s=14, color=COLORS[a], alpha=0.55, linewidths=0, zorder=3)
    ax.set_xticks([i * 3 + 0.5 for i in range(len(runs))], [f"Run {k}" for k in runs])
    ax.set_ylabel("Warm scan duration (ms)")
    ax.set_ylim(bottom=0)
    ax.set_title("Warm scan duration by run and memory size", loc="left", fontsize=13, color=TEXT)
    for a in (BASE, TREAT):
        ax.scatter([], [], color=COLORS[a], label=LABELS[a])
    ax.legend(frameon=False, loc="upper right", labelcolor=TEXT)
    fig.tight_layout()
    fig.savefig(os.path.join(RESULTS, "fig1_warm_duration_by_run.png"))
    plt.close(fig)

    # ---------- fig 2: pooled p50 / p95 with run-to-run spread ----------
    fig, ax = plt.subplots(figsize=(8, 5), dpi=160)
    style(ax)
    for qi, q in enumerate((50, 95)):
        for j, a in enumerate((BASE, TREAT)):
            x = qi * 3 + j
            val = pct(pooled[a], q)
            per_run = [pct(warm[(a, k)], q) for k in runs]
            ax.bar(x, val, width=0.8, color=COLORS[a], edgecolor="white", linewidth=2)
            ax.vlines(x, min(per_run), max(per_run), color=TEXT, linewidth=1.5, zorder=3)
            ax.scatter([x] * len(per_run), per_run, s=22, color="white", edgecolors=TEXT, zorder=4)
            ax.annotate(f"{val:.0f} ms", (x, max(val, max(per_run))), textcoords="offset points",
                        xytext=(0, 6), ha="center", fontsize=10, color=TEXT)
    ax.set_xticks([0.5, 3.5], ["p50 (median)", "p95"])
    ax.set_ylabel("Warm scan duration (ms)")
    ax.set_title("Pooled p50 and p95 (bars) with each run's value (dots)", loc="left",
                 fontsize=13, color=TEXT)
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color=COLORS[a], label=LABELS[a]) for a in (BASE, TREAT)],
              frameon=False, loc="upper left", labelcolor=TEXT)
    ax.margins(y=0.15)
    fig.tight_layout()
    fig.savefig(os.path.join(RESULTS, "fig2_p50_p95.png"))
    plt.close(fig)

    # ---------- fig 3: ECDF ----------
    fig, ax = plt.subplots(figsize=(9, 5), dpi=160)
    style(ax)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    for a in (BASE, TREAT):
        v = np.sort(pooled[a])
        ax.step(v, np.arange(1, v.size + 1) / v.size, where="post", color=COLORS[a], linewidth=2,
                label=LABELS[a])
        p95 = pct(v, 95)
        ax.plot([p95], [0.95], "o", color=COLORS[a], markersize=8, markeredgecolor="white",
                markeredgewidth=2, zorder=4)
        ax.annotate(f"p95 {p95:.0f} ms", (p95, 0.95), textcoords="offset points", xytext=(8, -14),
                    fontsize=10, color=TEXT)
    ax.axhline(0.5, color=MUTED, linewidth=0.8, linestyle=":")
    ax.axhline(0.95, color=MUTED, linewidth=0.8, linestyle=":")
    ax.set_xlabel("Warm scan duration (ms)")
    ax.set_ylabel("Share of scans at or below")
    ax.set_ylim(0, 1.02)
    ax.set_title("Cumulative distribution of warm scan duration (all runs)", loc="left",
                 fontsize=13, color=TEXT)
    ax.legend(frameon=False, loc="lower right", labelcolor=TEXT)
    fig.tight_layout()
    fig.savefig(os.path.join(RESULTS, "fig3_ecdf.png"))
    plt.close(fig)

    # ---------- fig 4: cold starts ----------
    fig, ax = plt.subplots(figsize=(8, 4.5), dpi=160)
    style(ax)
    width = 0.38
    for j, a in enumerate((BASE, TREAT)):
        xs = [i + (j - 0.5) * width for i in range(len(runs))]
        vals = [cold[(a, k)][0] if cold[(a, k)] else 0 for k in runs]
        ax.bar(xs, vals, width=width - 0.02, color=COLORS[a], edgecolor="white", linewidth=2,
               label=LABELS[a])
        for x, v in zip(xs, vals):
            ax.annotate(f"{v:.0f}", (x, v), textcoords="offset points", xytext=(0, 4), ha="center",
                        fontsize=9, color=TEXT)
    ax.set_xticks(range(len(runs)), [f"Run {k}" for k in runs])
    ax.set_ylabel("Cold start: init + scan (ms)")
    ax.set_title("Cold-start time per run (first scan after each memory change)", loc="left",
                 fontsize=13, color=TEXT)
    ax.legend(frameon=False, loc="upper right", labelcolor=TEXT)
    ax.margins(y=0.15)
    fig.tight_layout()
    fig.savefig(os.path.join(RESULTS, "fig4_cold_start.png"))
    plt.close(fig)

    print(f"\nWrote summary.csv, summary.md, verdict.txt and 4 figures to {os.path.abspath(RESULTS)}")


if __name__ == "__main__":
    main()
