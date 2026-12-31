# Security

Attacking the scoreboard is part of the game. This is what keeps players apart, what has to be set up outside this repository, and what is left open on purpose. [`tests/plugins/test_access.py`](../tests/plugins/test_access.py) checks the first part on every push.

## What protects what

| What | How |
|---|---|
| Admin pages | Each one requires an admin. A test calls every route there is, CTFd's included, as a visitor, as a player and with a player's API token. A route that answers and isn't on its list makes the test fail |
| A player's VM, SSH key and desktop password | The player's pages only ever use the logged-in user; there is no ID to change. Players get the key and the password only while the game runs |
| The VM's desktops | User `player` and a random password for each VM, shown on My VM. The VM serves no desktops if it wasn't given one |
| The VM's name on My VM | A VM can only report under the name it was created with |
| The database, Redis | Only reachable inside the container |

## Check before a game

### AWS

The VMs' role may write to the reply queue and change DNS records, so contestants must not get hold of its credentials. The Lambda has to start VMs with a metadata hop limit of 1; an AMI can otherwise raise it to 2, which lets containers in.

```sh
# 1. In a contestant container: has to time out, not print a token
curl -m 5 -X PUT -H "X-aws-ec2-metadata-token-ttl-seconds: 60" http://169.254.169.254/latest/api/token

# 2. All VMs' hop limits: 1 everywhere
aws ec2 describe-instances --filters Name=tag:component,Values=contestant \
  --query 'Reservations[].Instances[].[InstanceId,MetadataOptions.HttpPutResponseHopLimit]' --output table
# To set it on a VM that is already running
aws ec2 modify-instance-metadata-options --instance-id <id> --http-put-response-hop-limit 1

# 3. The VMs' security groups
aws ec2 describe-security-groups --group-ids <id>... \
  --query 'SecurityGroups[].IpPermissions[].[FromPort,ToPort,IpRanges[].CidrIp,UserIdGroupPairs[].GroupId]' --output json
```

Open to everyone should be 80, 443, 2201 to 2204 and 8443 to 8446. Port 22 is for the staff's addresses. 8801 to 8804 must be closed: they are the desktops without the login. Nothing should be open from the VMs' own security group.

The roles should allow what [contestant-vms.md](contestant-vms.md#what-each-part-may-do-in-aws) lists and no more.

### The scoreboard

Who is an admin, and what visitors can see:

```sh
docker exec scoreboard mariadb --defaults-file=/etc/scoreboard/my.cnf ctfd -e "
  SELECT id, name, email FROM users WHERE type = 'admin';
  SELECT \`key\`, value FROM config WHERE \`key\` LIKE '%_visibility'
    OR \`key\` IN ('verify_emails', 'password_min_length', 'social_shares', 'team_size', 'num_users', 'num_teams');"
```

- `challenge_visibility` should be `private`. `password_min_length` is 0 unless set.
- `TRUSTED_HOSTS` in `scoreboard.env` has to name the scoreboard's host.
- **A scoreboard without data belongs to whoever opens it first**, as CTFd's setup page makes that person the admin. Set it up before it can be reached from outside.
- An export or a backup holds every VM's private key and desktop password. Keep it like a password.

## Left open on purpose

- **Nothing limits how many VMs a player creates**, one after the other, and every account may have one. Each costs money. Each also takes a new certificate, of which Let's Encrypt issues [50 a week for a whole domain](https://letsencrypt.org/docs/rate-limits/) unless it granted more. After that, new VMs get no working desktops. RFHS has a higher limit; if you don't, ask Let's Encrypt for one, or watch Admin Panel → VMs.
- Everyone behind one address shares CTFd's limit of 10 logins in 5 seconds. A player on the contest's network can use it up for the others.
- CTFd decides which versions of its libraries it uses, and some have known problems. None that was known in December 2026 lets a player in.
- A destroyed VM's DNS record stays, and AWS may give its address to somebody else.
