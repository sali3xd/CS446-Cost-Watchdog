# AWS Cost Watchdog

CS 446 final project · Isaac Calangan, Mir Basir, Johan Salinas

Cost Watchdog scans an AWS account every hour, finds idle resources (stopped EC2 instances, unattached EBS volumes, unused Elastic IPs, and load balancers with no healthy targets), estimates what they will cost per month if left running, and emails a report. It only reads, so it never stops or deletes anything.

![Architecture](docs/architecture.png)

| Service | Why we chose it |
|---|---|
| **EventBridge** | Built-in scheduler (`rate(1 hour)`); no server or cron box to keep running. |
| **Lambda** | Runs the scan for a few seconds an hour and costs almost nothing; no server to patch. |
| **SNS** | Sends the email report with one API call; more subscribers can be added without code changes. |
| **IAM** | A least-privilege role: Describe calls plus Publish to one topic. A bug can't change or delete resources. |

## Repository layout

```
lambda/lambda_function.py            the scanner (deployed to Lambda)
iam/watchdog-policy.json             inline policy for the Lambda role
experiment/setup_test_resources.sh   creates a stopped t3.micro + a 1 GB unattached volume
experiment/run_experiment.py         runs the 128 MB vs 512 MB experiment, writes results/raw_results_*.csv
experiment/analyze.py                p50/p95, verdict, and figures from the raw CSV
experiment/teardown_test_resources.sh deletes everything tagged Project=cost-watchdog-test
docs/make_architecture.py            draws docs/architecture.png
results/                             experiment output (CSV, summary tables, figures)
```

## Deploy (AWS Console, region us-east-1)

1. **SNS:** create a Standard topic `cost-watchdog-alerts`, add an Email subscription, and confirm it from your inbox. Copy the topic ARN.
2. **Lambda:** create function `cost-watchdog`, Python 3.12, "Create a new role with basic Lambda permissions". Paste `lambda/lambda_function.py` and click Deploy. Set timeout to 1 min and add the environment variable `SNS_TOPIC_ARN` = your topic ARN.
3. **IAM:** open the function's role and add an inline policy from `iam/watchdog-policy.json`, with your topic ARN in place of `PASTE_YOUR_SNS_TOPIC_ARN_HERE`.
4. **EventBridge:** add a trigger to the function: EventBridge, new rule `cost-watchdog-hourly`, schedule `rate(1 hour)`.

The function emails only when it finds idle resources. Invoking it with `{"dry_run": true}` runs the full scan but skips the email (used by the experiment).

## Run the experiment (AWS CloudShell)

```bash
git clone <this repo> && cd cost-watchdog/experiment
chmod +x *.sh

# 0. Pause the hourly rule so scheduled runs don't mix into the data
aws events disable-rule --name cost-watchdog-hourly

# 1. Create the two idle test resources (~3 min)
./setup_test_resources.sh

# 2. Run the experiment: 3 runs x 2 arms x (1 cold + 30 warm) = 186 invocations (~6 min)
python3 run_experiment.py

# 3. Analyze
pip3 install --user numpy matplotlib
python3 analyze.py

# 4. Tear down and confirm
./teardown_test_resources.sh
aws lambda invoke --function-name cost-watchdog --payload '{"dry_run": true}' \
  --cli-binary-format raw-in-base64-out /dev/stdout     # expect "idle_resources": 0
aws events enable-rule --name cost-watchdog-hourly      # or delete the stack, see below
```

`run_experiment.py` restores the function's original memory size when it finishes, even if it fails partway.

**Cost of the experiment:** 186 short Lambda invocations cost well under one cent. The test resources cost about $0.72/month (about 2 cents a day) while they exist.

## Tear down everything after the demo

1. `./teardown_test_resources.sh`
2. Delete the EventBridge rule `cost-watchdog-hourly`
3. Delete the Lambda function `cost-watchdog` and its log group `/aws/lambda/cost-watchdog`
4. Delete the SNS topic `cost-watchdog-alerts`
5. Delete the IAM role the Lambda console created (`cost-watchdog-role-...`)

## Limitations

- Prices are hardcoded us-east-1 list prices, not pulled from the Pricing API.
- Scans one region (the one the function runs in).
- "Idle for" is exact for stopped instances. AWS doesn't record when a volume was detached or a load balancer lost its targets, so those show time since creation.
- If idle resources persist, the hourly rule sends the same report every hour.
