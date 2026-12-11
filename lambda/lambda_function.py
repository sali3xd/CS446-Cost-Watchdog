"""
AWS Cost Watchdog
Finds idle AWS resources and emails an estimated monthly cost report via SNS.
Read-only: this code never stops, deletes, or changes anything.
"""
import os
import re
from datetime import datetime, timezone

import boto3

SNS_TOPIC_ARN = os.environ["SNS_TOPIC_ARN"]
HOURS_PER_MONTH = 730

# Approximate us-east-1 prices in USD (check aws.amazon.com/pricing for your region)
EBS_PRICE_PER_GB_MONTH = {"gp3": 0.08, "gp2": 0.10, "io1": 0.125, "io2": 0.125,
                          "st1": 0.045, "sc1": 0.015, "standard": 0.05}
ELASTIC_IP_PER_HOUR = 0.005
LOAD_BALANCER_PER_HOUR = 0.0225

ec2 = boto3.client("ec2")
elbv2 = boto3.client("elbv2")
sns = boto3.client("sns")

NOW = None


def idle_time(start):
    """Turn a start datetime into a readable '3d 4h' string."""
    if start is None:
        return "unknown"
    delta = NOW - start
    return f"{delta.days}d {delta.seconds // 3600}h"


def get_name(tags):
    for tag in tags or []:
        if tag["Key"] == "Name":
            return tag["Value"]
    return "(no name)"


def volume_cost(volume):
    rate = EBS_PRICE_PER_GB_MONTH.get(volume["VolumeType"], 0.10)
    return volume["Size"] * rate


# 1) Stopped EC2 instances: compute is free while stopped, but their disks still cost money
def find_stopped_instances():
    results = []
    pages = ec2.get_paginator("describe_instances").paginate(
        Filters=[{"Name": "instance-state-name", "Values": ["stopped"]}])
    for page in pages:
        for reservation in page["Reservations"]:
            for inst in reservation["Instances"]:
                volume_ids = [m["Ebs"]["VolumeId"]
                              for m in inst.get("BlockDeviceMappings", []) if "Ebs" in m]
                cost = 0.0
                if volume_ids:
                    vols = ec2.describe_volumes(VolumeIds=volume_ids)["Volumes"]
                    cost = sum(volume_cost(v) for v in vols)

                # StateTransitionReason looks like: "User initiated (2026-11-01 12:00:00 GMT)"
                stopped_at = None
                match = re.search(r"\((\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) GMT\)",
                                  inst.get("StateTransitionReason", ""))
                if match:
                    stopped_at = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S") \
                        .replace(tzinfo=timezone.utc)

                results.append({
                    "type": "Stopped EC2 instance",
                    "id": f"{inst['InstanceId']} ({get_name(inst.get('Tags'))}, {inst['InstanceType']})",
                    "idle_for": idle_time(stopped_at),
                    "monthly_cost": cost,
                })
    return results


# 2) EBS volumes not attached to anything
def find_unattached_volumes():
    results = []
    pages = ec2.get_paginator("describe_volumes").paginate(
        Filters=[{"Name": "status", "Values": ["available"]}])
    for page in pages:
        for vol in page["Volumes"]:
            results.append({
                "type": "Unattached EBS volume",
                "id": f"{vol['VolumeId']} ({vol['Size']} GB {vol['VolumeType']})",
                "idle_for": idle_time(vol["CreateTime"]) + " since created",
                "monthly_cost": volume_cost(vol),
            })
    return results


# 3) Elastic IPs not attached to an instance
def find_unused_elastic_ips():
    results = []
    for addr in ec2.describe_addresses()["Addresses"]:
        if "AssociationId" not in addr:
            results.append({
                "type": "Unused Elastic IP",
                "id": addr["PublicIp"],
                "idle_for": "unknown",
                "monthly_cost": ELASTIC_IP_PER_HOUR * HOURS_PER_MONTH,
            })
    return results


# 4) Load balancers with no healthy targets ("dead" load balancers)
def find_dead_load_balancers():
    results = []
    for page in elbv2.get_paginator("describe_load_balancers").paginate():
        for lb in page["LoadBalancers"]:
            groups = elbv2.describe_target_groups(LoadBalancerArn=lb["LoadBalancerArn"])["TargetGroups"]
            healthy = 0
            for tg in groups:
                health = elbv2.describe_target_health(TargetGroupArn=tg["TargetGroupArn"])
                healthy += sum(1 for t in health["TargetHealthDescriptions"]
                               if t["TargetHealth"]["State"] == "healthy")
            if healthy == 0:
                results.append({
                    "type": "Load balancer with no healthy targets",
                    "id": lb["LoadBalancerName"],
                    "idle_for": idle_time(lb["CreatedTime"]) + " since created",
                    "monthly_cost": LOAD_BALANCER_PER_HOUR * HOURS_PER_MONTH,
                })
    return results


def build_report(findings):
    total = sum(f["monthly_cost"] for f in findings)
    lines = ["AWS Cost Watchdog Report",
             f"Scan time: {NOW.strftime('%Y-%m-%d %H:%M UTC')}",
             f"Idle resources found: {len(findings)}",
             f"Estimated monthly cost if left running: ${total:.2f}",
             "", "-" * 50]
    for f in findings:
        lines += [f"Type:        {f['type']}",
                  f"Resource:    {f['id']}",
                  f"Idle for:    {f['idle_for']}",
                  f"Est. cost:   ${f['monthly_cost']:.2f}/month",
                  "-" * 50]
    lines.append("Nothing was stopped or deleted. Review these resources in the AWS Console.")
    return "\n".join(lines), total


def lambda_handler(event, context):
    global NOW
    NOW = datetime.now(timezone.utc)

    findings = (find_stopped_instances() + find_unattached_volumes()
                + find_unused_elastic_ips() + find_dead_load_balancers())

    if not findings:
        print("No idle resources found. No email sent.")
        return {"idle_resources": 0, "monthly_cost": 0}

    report, total = build_report(findings)
    print(report)

    # The experiment sends {"dry_run": true} so 100+ test scans don't flood the inbox.
    # Scheduled runs from EventBridge send no such flag, so they always email.
    dry_run = isinstance(event, dict) and event.get("dry_run") is True
    if not dry_run:
        sns.publish(TopicArn=SNS_TOPIC_ARN,
                    Subject=f"AWS Cost Watchdog: {len(findings)} idle resources (~${total:.2f}/mo)",
                    Message=report)
    return {"idle_resources": len(findings), "monthly_cost": round(total, 2), "dry_run": dry_run}
