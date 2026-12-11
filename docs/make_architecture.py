"""Draws docs/architecture.png. Run: python3 make_architecture.py"""
import os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch

NAVY, INK, MUTED, ORANGE, BLUE, LINE, BG = "#0F1B2D", "#14213D", "#4A5568", "#F47230", "#257DE0", "#C9CFD8", "#FFFFFF"

fig, ax = plt.subplots(figsize=(13, 7.2), dpi=170)
ax.set_xlim(0, 13)
ax.set_ylim(0, 7.2)
ax.axis("off")
fig.patch.set_facecolor(BG)


def box(x, y, w, h, title, sub, edge=INK, fill="#F7F8FA", dashed=False):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.12",
                                linewidth=1.8, edgecolor=edge, facecolor=fill,
                                linestyle=(0, (5, 3)) if dashed else "solid"))
    ax.text(x + w / 2, y + h * 0.64, title, ha="center", va="center", fontsize=12.5,
            fontweight="bold", color=INK)
    ax.text(x + w / 2, y + h * 0.30, sub, ha="center", va="center", fontsize=9.5, color=MUTED)
    return (x, y, w, h)


def arrow(p, q, label="", color=INK, style="-|>", ls="solid", lx=0, ly=0.14):
    ax.add_patch(FancyArrowPatch(p, q, arrowstyle=style, mutation_scale=14, linewidth=1.6,
                                 color=color, linestyle=ls, shrinkA=2, shrinkB=2))
    if label:
        ax.text((p[0] + q[0]) / 2 + lx, (p[1] + q[1]) / 2 + ly, label, ha="center", va="bottom",
                fontsize=9, color=color)


ax.text(0.3, 6.85, "AWS Cost Watchdog: architecture", fontsize=16, fontweight="bold", color=INK)
ax.text(0.3, 6.5, "Region us-east-1. Solid arrows = production path; dashed = experiment path.",
        fontsize=10, color=MUTED)

# AWS account boundary
ax.add_patch(FancyBboxPatch((0.25, 0.3), 10.3, 5.9, boxstyle="round,pad=0.02,rounding_size=0.15",
                            linewidth=1.2, edgecolor=LINE, facecolor="none"))
ax.text(0.45, 5.95, "AWS account", fontsize=10, color=MUTED, fontweight="bold")

eb = box(0.6, 3.7, 2.2, 1.2, "EventBridge", "rule: rate(1 hour)")
lam = box(4.0, 3.7, 2.6, 1.2, "Lambda", "cost-watchdog\nPython 3.12 + boto3")
sns = box(7.8, 3.7, 2.3, 1.2, "SNS", "topic:\ncost-watchdog-alerts")
inbox = box(11.0, 3.7, 1.8, 1.2, "Email", "cost report", edge=MUTED, fill=BG)
iam = box(3.75, 5.15, 3.1, 0.8, "IAM role", "read-only Describe* + 1 Publish", edge=ORANGE, fill=BG, dashed=True)
apis = box(3.2, 1.55, 4.2, 1.25, "EC2 + ELB APIs (read only)",
           "Describe: Instances, Volumes, Addresses,\nLoadBalancers, TargetGroups, TargetHealth")
logs = box(7.8, 1.55, 2.3, 1.25, "CloudWatch Logs", "print output +\nREPORT line per run")
shell = box(0.6, 0.7, 2.2, 1.6, "CloudShell", "run_experiment.py\nsets memory 128 / 512 MB\ninvokes with dry_run", edge=BLUE, fill=BG)

arrow((2.8, 4.3), (4.0, 4.3), "triggers")
arrow((6.6, 4.3), (7.8, 4.3), "publish")
arrow((10.1, 4.3), (11.0, 4.3), "email")
arrow((5.3, 5.15), (5.3, 4.9), color=ORANGE, style="-")
arrow((5.3, 3.7), (5.3, 2.8), "describe calls", lx=0.75, ly=-0.05)
arrow((6.6, 3.85), (7.9, 2.8), "logs", lx=0.35, ly=0.05)
arrow((1.7, 2.3), (4.0, 3.85), "invoke (dry_run)\n+ read REPORT", color=BLUE, ls=(0, (5, 3)), lx=-0.55, ly=0.1)

out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "architecture.png")
fig.savefig(out, bbox_inches="tight", facecolor=BG)
print("wrote", out)
