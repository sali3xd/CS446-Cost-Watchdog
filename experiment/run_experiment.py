"""
Cost Watchdog experiment: does giving the Lambda function more memory make the scan faster?

Arms (independent variable): Lambda memory size, 128 MB (baseline) vs 512 MB (treatment).
Runs: 3. In each run, each arm gets 1 cold-start invocation + N warm invocations.
Arm order alternates between runs (128 first, then 512 first, then 128 first)
so a slow period in AWS doesn't always land on the same arm.

Every invocation sends {"dry_run": true}, so the function scans normally but skips the email.

Measured per invocation (from the Lambda REPORT log line, which AWS writes after every run):
  duration_ms, billed_ms, init_ms (cold starts only), max_mem_mb
plus client_ms: wall-clock round trip measured by this script.

Usage (AWS CloudShell, us-east-1):
  python3 run_experiment.py                      # defaults: function cost-watchdog, 3 runs, 30 warm each
  python3 run_experiment.py --warm 30 --runs 5   # bigger experiment

The script restores the function's original memory size when it finishes, even on error.
"""
import argparse
import base64
import csv
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

import boto3

ARMS_MB = [128, 512]
REPORT_PATTERNS = {
    "duration_ms": r"\tDuration: ([\d.]+) ms",
    "billed_ms": r"Billed Duration: (\d+) ms",
    "memory_mb": r"Memory Size: (\d+) MB",
    "max_mem_mb": r"Max Memory Used: (\d+) MB",
    "init_ms": r"Init Duration: ([\d.]+) ms",
}
FIELDS = ["run", "arm_mb", "arm_position", "seq", "cold", "duration_ms", "billed_ms",
          "init_ms", "max_mem_mb", "client_ms", "idle_resources", "error", "timestamp_utc"]


def parse_report(log_tail):
    """Pull the numbers out of the REPORT line in the last 4 KB of the log."""
    out = {}
    report = next((ln for ln in log_tail.splitlines() if ln.startswith("REPORT")), "")
    for key, pattern in REPORT_PATTERNS.items():
        m = re.search(pattern, report)
        out[key] = float(m.group(1)) if m else None
    return out


def set_memory(lam, fn, mb):
    lam.update_function_configuration(FunctionName=fn, MemorySize=mb)
    lam.get_waiter("function_updated_v2").wait(FunctionName=fn)


def invoke_once(lam, fn):
    start = time.perf_counter()
    resp = lam.invoke(FunctionName=fn, InvocationType="RequestResponse", LogType="Tail",
                      Payload=json.dumps({"dry_run": True}).encode())
    client_ms = (time.perf_counter() - start) * 1000
    payload = json.loads(resp["Payload"].read() or b"{}")
    log_tail = base64.b64decode(resp.get("LogResult", "")).decode(errors="replace")
    report = parse_report(log_tail)
    return {
        "client_ms": round(client_ms, 2),
        "duration_ms": report["duration_ms"],
        "billed_ms": report["billed_ms"],
        "init_ms": report["init_ms"],
        "max_mem_mb": report["max_mem_mb"],
        "memory_mb": report["memory_mb"],
        "idle_resources": payload.get("idle_resources") if isinstance(payload, dict) else None,
        "error": resp.get("FunctionError", ""),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--function", default="cost-watchdog")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--warm", type=int, default=30, help="warm invocations per arm per run")
    ap.add_argument("--pause", type=float, default=1.0, help="seconds between invocations")
    ap.add_argument("--expected", type=int, default=2, help="idle resources the scan should find")
    ap.add_argument("--outdir", default=os.path.join(os.path.dirname(__file__), "..", "results"))
    args = ap.parse_args()

    lam = boto3.client("lambda")
    original_mb = lam.get_function_configuration(FunctionName=args.function)["MemorySize"]

    os.makedirs(args.outdir, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = os.path.abspath(os.path.join(args.outdir, f"raw_results_{stamp}.csv"))

    total = args.runs * len(ARMS_MB) * (args.warm + 1)
    print(f"Function: {args.function} (memory now {original_mb} MB)")
    print(f"Plan: {args.runs} runs x {len(ARMS_MB)} arms x (1 cold + {args.warm} warm) = {total} invocations")
    print(f"Writing: {out_path}\n")

    wrong_counts = 0
    try:
        with open(out_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS)
            writer.writeheader()
            for run in range(1, args.runs + 1):
                order = ARMS_MB if run % 2 == 1 else list(reversed(ARMS_MB))
                for position, mb in enumerate(order, start=1):
                    print(f"Run {run}, arm {mb} MB: setting memory...", flush=True)
                    set_memory(lam, args.function, mb)  # config change forces a fresh (cold) environment
                    for seq in range(0, args.warm + 1):
                        r = invoke_once(lam, args.function)
                        if r["memory_mb"] is not None and int(r["memory_mb"]) != mb:
                            sys.exit(f"Memory mismatch: expected {mb}, REPORT says {r['memory_mb']}. Stopping.")
                        if r["idle_resources"] != args.expected:
                            wrong_counts += 1
                        writer.writerow({
                            "run": run, "arm_mb": mb, "arm_position": position, "seq": seq,
                            "cold": r["init_ms"] is not None,
                            "duration_ms": r["duration_ms"], "billed_ms": r["billed_ms"],
                            "init_ms": r["init_ms"], "max_mem_mb": r["max_mem_mb"],
                            "client_ms": r["client_ms"], "idle_resources": r["idle_resources"],
                            "error": r["error"],
                            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        })
                        f.flush()
                        kind = "cold" if r["init_ms"] is not None else "warm"
                        print(f"  #{seq:02d} {kind}: {r['duration_ms']} ms, found {r['idle_resources']}")
                        time.sleep(args.pause)
    finally:
        print(f"\nRestoring memory to {original_mb} MB...")
        set_memory(lam, args.function, original_mb)

    print(f"\nDone. Results: {out_path}")
    if wrong_counts:
        print(f"WARNING: {wrong_counts} scans did not find exactly {args.expected} idle resources.")
    else:
        print(f"Every scan found exactly {args.expected} idle resources.")
    print("Next: python3 analyze.py")


if __name__ == "__main__":
    main()
