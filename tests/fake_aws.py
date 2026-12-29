"""Stands in for AWS: creates the queues in a moto server, then answers every
request the way the VM would. Prints "ready" once it can be used.

    fake_aws.py <moto endpoint> <queue name prefix>
"""
import json
import sys
import uuid

import boto3

endpoint, prefix = sys.argv[1:]
sqs = boto3.client("sqs", endpoint_url=endpoint, region_name="us-east-1", aws_access_key_id="test", aws_secret_access_key="test")
requests, _ = (
    sqs.create_queue(QueueName=f"{prefix}-{kind}.fifo", Attributes={"FifoQueue": "true"})["QueueUrl"]
    for kind in ("queue", "response")
)
told = {}
print("ready", flush=True)
while True:
    for message in sqs.receive_message(QueueUrl=requests, WaitTimeSeconds=1).get("Messages", []):
        request = json.loads(message["Body"])
        print(message["Body"], flush=True)
        txid = request["transaction-id"]
        if request["action"] == "create-host":
            told[txid] = (request["response-queue"], f"{request['hostname']}.{request['domain-name']}")
        if request["action"] in ("create-host", "reboot-host"):
            queue, fqdn = told[txid]
            sqs.send_message(
                QueueUrl=queue,
                MessageBody=f"{txid},{fqdn},working,192.0.2.1,us-east-1,i-0123",
                MessageGroupId=str(uuid.uuid4()),
                MessageDeduplicationId=str(uuid.uuid4()),
            )
        sqs.delete_message(QueueUrl=requests, ReceiptHandle=message["ReceiptHandle"])
