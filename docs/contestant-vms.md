# How contestant VMs work

A player clicks a button and gets a VM of their own in AWS, with the radio game and four Linux desktops in it. This is what happens in between, and what to check when it doesn't.

## The parts

| Part | Where it is |
|---|---|
| The scoreboard, and the poller that reads the replies | [`plugins/rfctf_vms`](../plugins/rfctf_vms), both in the scoreboard's container |
| The request queue and the reply queue | AWS SQS, both FIFO |
| The Lambda `provisionContestant`, which creates, reboots and destroys VMs | AWS. Its code isn't in this repository. |
| What runs on a VM when it boots | [rfctf-container](https://github.com/rfhs/rfctf-container), `startup/*.start` |
| The containers contestants log in to (Pentoo, Kali, Parrot, BlackArch) | rfctf-container, `contestant_containers/`: a `Dockerfile` and a `build-` script for each |
| The containers that run the radio game | rfctf-container, `infrastructure_containers/`, and the openwrt image that `startup/01_openwrt.start` starts |
| Preparing the image (AMI) that VMs start from | rfctf-container, `misc/first_install` sets a machine up, `misc/image-prep` cleans it, `misc/rfctf_status` says whether it's ready to be imaged |

## Starting a VM

```
player ──> scoreboard ──request queue──> Lambda ──creates──> VM
              ^                                              │
              └── poller <────────── reply queue ────────────┘
```

1. The scoreboard makes up a host name and an SSH key pair, saves the VM as `provisioning`, and puts a `create-host` message in the request queue.
2. SQS hands the message to the Lambda, which creates an EC2 instance from it. The Lambda **never answers**. It leaves the VM what it needs in `/etc/rfctf-contestant`: the reply queue, its full name, its transaction ID and the password for its desktops. It also leaves the script with which the VM [deletes itself](#after-the-game), and has cloud-init write the SSH keys for the containers to `/var/cache/rfhs-rfctf/key/authorized_keys`: the player's, then those of the accounts under "SSH keys to import".
3. The VM boots and runs rfctf-container's startup scripts in order of their numbers:
   - `00_aws_set_dns` waits until cloud-init is done, then points the VM's name at its address in Route 53.
   - `00_docker_check` and `00_radio_init` prepare Docker and the virtual radios.
   - `01_openwrt` and `02_rfctf-client` start the radio game, `03` to `06` the four contestant containers.
   - `97_nginx_proxy` and `98_nginx_proxy_ssl` start the web proxy, get its certificate and put the password in front of the desktops. A VM without a password serves no desktops.
   - `99_notify-scoreboard` puts a message in the reply queue.
4. The poller reads that message, saves the VM's address and marks it `ready`. The player's page now shows the address and the key.

**Restart** sends `reboot-host`. The Lambda reboots the VM, or starts it if it was powered off. The startup scripts run on every boot, so the VM reports in again and becomes `ready` again. **Destroy** sends `destroy-host` and forgets the VM at once; nothing answers that.

Because each boot reports in once, the scoreboard counts these messages as **boots** on Admin Panel → VMs. A reboot from inside the VM counts too. A boot that never gets as far as reporting in doesn't.

## The messages

The scoreboard, the Lambda with its script, and `99_notify-scoreboard.start` have to agree on these. Changing one means changing all that use it.

### Requests: JSON

```json
{
  "transaction-id": "7d1c1b52-5f0c-4b8e-9a5b-3f3f5f1f0a01",
  "hostname": "alpha-bravo",
  "action": "create-host",
  "sshpubkey": "ssh-ed25519 AAAA... player@alpha-bravo",
  "desktop-password": "three-random-words",
  "ssh-import-ids": ["gh:someone", "lp:someone-else"],
  "image-id": "ami-0123456789abcdef0",
  "instance-type": "t3.large",
  "domain-name": "contestant.example.com",
  "hosted-zone": "Z0123456789ABCDEFGHIJ",
  "response-queue": "https://sqs.us-east-1.amazonaws.com/123456789012/replies.fifo",
  "self-destruct-at": 1786384800,
  "scoreboard-uid": "42"
}
```

| Field | In | Meaning |
|---|---|---|
| `transaction-id` | all | Identifies the VM for as long as it exists. The Lambda puts it on the instance as a tag and finds it by that. |
| `hostname` | all | The name without the domain |
| `action` | all | `create-host`, `reboot-host` or `destroy-host` |
| `scoreboard-uid` | all | The player's user ID, as a string. Only a tag on the instance. |
| `sshpubkey` | `create-host` | The public half of the key the player downloads |
| `desktop-password` | `create-host` | For the graphical desktops, with the user name `player`. The Lambda leaves it in `/etc/rfctf-contestant`. |
| `self-destruct-at` | `create-host` | When the VM has to delete itself, in Unix time, or `null` for never. The Lambda creates nothing if that time has passed. |
| the other six | `create-host` | The [settings](#settings) at that moment. The Lambda has none of its own: if one is missing or malformed, it fails before creating anything. |

### Replies: one line, separated by commas

```
7d1c1b52-5f0c-4b8e-9a5b-3f3f5f1f0a01,alpha-bravo.contestant.example.com,working,192.0.2.10,us-east-1a,i-0123456789abcdef0
```

Transaction ID, full name, what happened, public address, availability zone, instance ID. The scoreboard uses the first three, and refuses a full name other than the one it gave the VM. What happened is one of:

- `working`: the VM has booted. Sent by `99_notify-scoreboard.start`.
- `self-destruct`: the VM is about to delete itself, and the scoreboard forgets it. Sent by the script from the Lambda.

When it isn't that simple:

- A reply for a transaction it doesn't know is dropped: that VM was destroyed in the meantime.
- A malformed reply is logged and dropped.
- A reply that arrives while the scoreboard is down waits in the queue.

## Settings

All on Admin Panel → VMs: the AMI, VM size, domain, Route 53 zone, SSH keys to import, cleanup hours and the two queues. They are used for VMs started from then on. `scoreboard.env` only has how to reach AWS: `AWS_REGION`, `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`.

- Without both queues the feature is off, and players don't see it. If anything else but the SSH keys is missing, no VM can be started, and the page says what's missing. Restart and destroy still work.
- The queues can't be changed while there are VMs, because those report to the old one.
- **Only one scoreboard may read a reply queue.** Two of them take each other's messages, and VMs stay `provisioning` forever. A test scoreboard needs queues, and a Lambda, of its own.
- An AMI made before the desktops had a password ignores it, and **leaves them open to everybody**. Make a new one from a current rfctf-container.
- Everyone whose SSH keys are imported gets root on new VMs and in the containers on them. If there are none, only the player can log in, and only to the containers. Keys are fetched once, when a VM is created.
- The settings are in the database, so an image upgrade keeps them, and importing a CTFd export replaces them with what the export has.
- **A backup or export takes the queues along.** Before a test scoreboard that can reach AWS gets a copy of the real data, know that it will read the real reply queue, and that its buttons act on real VMs.

## After the game

Every VM is told when it is created to delete itself 24 hours (Cleanup hours) after the game's end. It does that on its own, whether the scoreboard still exists or not: at that time it makes sure that AWS will let it, sends the `self-destruct` message, and terminates itself, disk included. The scoreboard sends nothing.

- **The time is fixed when the VM is created.** Moving the game's end, or changing the cleanup hours, doesn't affect VMs that already exist.
- With no game end set, or when that time has already passed, as between two events, a VM is told **never**. It runs until someone destroys it.
- **Powering a VM off doesn't delete it.** Restart starts it again. While it is off it can't watch the clock; it deletes itself when it is next started after its time.
- If AWS refuses for ten minutes, the VM powers itself off, so that only its disk still costs money.
- A VM that is still there 15 minutes after its time is marked **overdue** on Admin Panel → VMs. Destroy it there. `/var/log/rfctf-self-destruct.log` on the VM says what went wrong.

## A VM never becomes ready

Work from the scoreboard outwards:

1. **Admin Panel → VMs**: is anything missing or malformed? Is another scoreboard reading the same reply queue?
2. **`docker logs scoreboard`**, lines starting with `[vm-poller]`: does it reach the queue?
3. **The Lambda's log in CloudWatch**: an error there names the field it didn't like, or what EC2 refused, such as an AMI or a VM size that isn't available. SQS delivers a failed request again.
4. **The VM**, if it exists in EC2 (its `transaction-id` tag is in the Lambda's log): log in as an admin, then
   - `rfctf_status` shows cloud-init's state, `/etc/rfctf-contestant` and the containers;
   - `/var/log/cloud-init-output.log` shows whether the keys were imported;
   - `journalctl -b -u rc-local` (Ubuntu) shows the startup scripts. `99_notify-scoreboard` runs last, so a script that hangs before it keeps the VM from reporting in.

## What each part may do in AWS

| Who | Needs |
|---|---|
| The scoreboard's key or role | `sqs:SendMessage` on the request queue; `sqs:ReceiveMessage` and `sqs:DeleteMessage` on the reply queue |
| The Lambda's role | to read the request queue; `ec2:RunInstances`, `ec2:CreateTags`, `ec2:DescribeInstances`, `ec2:RebootInstances`, `ec2:StartInstances`, `ec2:TerminateInstances`; `iam:PassRole` for the VMs' role |
| The VMs' role | `ec2:DescribeTags`; `route53:ChangeResourceRecordSets` on the hosted zone; `sqs:SendMessage` on the reply queue; `ec2:TerminateInstances` on itself only |

Terminating needs a condition. Without it, whoever gets hold of one VM's AWS credentials could delete them all:

```json
{
  "Effect": "Allow",
  "Action": "ec2:TerminateInstances",
  "Resource": "arn:aws:ec2:*:*:instance/*",
  "Condition": {"StringLike": {"aws:userid": "*:${ec2:InstanceID}"}}
}
```

DNS can be limited to the VMs' own domain, so that nobody can redirect other names in the zone. The name in the condition is lower case:

```json
{
  "Effect": "Allow",
  "Action": "route53:ChangeResourceRecordSets",
  "Resource": "arn:aws:route53:::hostedzone/<zone>",
  "Condition": {
    "ForAllValues:StringLike": {"route53:ChangeResourceRecordSetsNormalizedRecordNames": ["*.contestant.example.com"]},
    "ForAllValues:StringEquals": {
      "route53:ChangeResourceRecordSetsRecordTypes": ["A"],
      "route53:ChangeResourceRecordSetsActions": ["UPSERT"]
    }
  }
}
```

Whether contestants can get at this role at all is up to the Lambda: see [security.md](security.md#aws).

Check the first of the two from a VM. Neither command deletes anything. The first has to end in `DryRunOperation`, the second, with another VM's instance ID, in `UnauthorizedOperation`:

```sh
aws --region <region> ec2 terminate-instances --dry-run --instance-ids <this VM>
aws --region <region> ec2 terminate-instances --dry-run --instance-ids <another VM>
```

A new reply queue, domain or hosted zone needs the VMs' role to allow it, too. Any scoreboard admin can choose the VM size, and with it the cost; a condition on `ec2:InstanceType` in the Lambda's role limits that.
