#!/usr/bin/env bash
# Deletes every resource tagged Project=cost-watchdog-test (instances and volumes).
# Only touches resources with that tag, so nothing else in the account is affected.
set -euo pipefail
REGION="${AWS_REGION:-us-east-1}"
FILTER='Name=tag:Project,Values=cost-watchdog-test'

INSTANCES=$(aws ec2 describe-instances --region "$REGION" \
  --filters "$FILTER" "Name=instance-state-name,Values=pending,running,stopping,stopped" \
  --query 'Reservations[].Instances[].InstanceId' --output text)
if [ -n "$INSTANCES" ]; then
  echo "Terminating instances: $INSTANCES"
  aws ec2 terminate-instances --region "$REGION" --instance-ids $INSTANCES >/dev/null
  aws ec2 wait instance-terminated --region "$REGION" --instance-ids $INSTANCES
else
  echo "No test instances found."
fi

VOLUMES=$(aws ec2 describe-volumes --region "$REGION" --filters "$FILTER" \
  --query 'Volumes[].VolumeId' --output text)
for V in $VOLUMES; do
  echo "Deleting volume $V"
  aws ec2 delete-volume --region "$REGION" --volume-id "$V"
done
[ -z "$VOLUMES" ] && echo "No test volumes found."

echo "Teardown complete. Run the Lambda once more: it should report 0 idle resources."
