#!/usr/bin/env bash
# Creates the two cheap idle test resources from the professor's test plan:
#   1) a t3.micro instance, stopped right after it boots
#   2) a 1 GB gp3 EBS volume that is never attached
# Both are tagged Project=cost-watchdog-test so teardown can find them.
# Run in AWS CloudShell (us-east-1). Cost while they exist: about $0.72/month.
set -euo pipefail
REGION="${AWS_REGION:-us-east-1}"
TAG='Key=Project,Value=cost-watchdog-test'

echo "Launching t3.micro..."
INSTANCE_ID=$(aws ec2 run-instances --region "$REGION" \
  --image-id resolve:ssm:/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64 \
  --instance-type t3.micro --count 1 \
  --tag-specifications "ResourceType=instance,Tags=[{$TAG},{Key=Name,Value=watchdog-test-instance}]" \
  --query 'Instances[0].InstanceId' --output text)
echo "  $INSTANCE_ID"
aws ec2 wait instance-running --region "$REGION" --instance-ids "$INSTANCE_ID"

echo "Stopping it..."
aws ec2 stop-instances --region "$REGION" --instance-ids "$INSTANCE_ID" >/dev/null
aws ec2 wait instance-stopped --region "$REGION" --instance-ids "$INSTANCE_ID"

AZ=$(aws ec2 describe-instances --region "$REGION" --instance-ids "$INSTANCE_ID" \
  --query 'Reservations[0].Instances[0].Placement.AvailabilityZone' --output text)
echo "Creating 1 GB gp3 volume in $AZ..."
VOLUME_ID=$(aws ec2 create-volume --region "$REGION" --availability-zone "$AZ" \
  --size 1 --volume-type gp3 \
  --tag-specifications "ResourceType=volume,Tags=[{$TAG},{Key=Name,Value=watchdog-test-volume}]" \
  --query 'VolumeId' --output text)
aws ec2 wait volume-available --region "$REGION" --volume-ids "$VOLUME_ID"
echo "  $VOLUME_ID"

echo "Done. Stopped instance: $INSTANCE_ID   Unattached volume: $VOLUME_ID"
echo "Remember to run ./teardown_test_resources.sh when you are finished."
