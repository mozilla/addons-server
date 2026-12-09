# Thunderbird Add-ons Infra (Pulumi)

ECS Fargate infrastructure for addons-server stage and parallel production.
GitHub Actions previews and applies infrastructure changes. Both deployment
jobs use the Thunderbird Pulumi Cloud organization's GitHub OIDC issuer to
obtain short-lived credentials. Each job assumes its own AWS deployment role.

## Prerequisites

- Python 3.13+
- Pulumi CLI
- AWS credentials (local credentials only; CI uses OIDC)

## Setup

```bash
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pulumi login  # browser-based authn flow Pulumi Cloud

pulumi stack select thunderbird/thunderbird-addons/stage
```

## Stage deployment

A pull request targeting `master` builds the image and runs the application tests.
A push to `master` publishes the image and starts the stage deploy job in the same
workflow run. The job uses the pushed digest for web, search, worker, VersionCheck and
cron. It refreshes and previews the stage release resources, applies the saved
plan and checks the running tasks and `/__version__` against the publication.

### Web traffic and downloads

The stage ALBs send web, search and VersionCheck traffic to Caddy on port
8000. Each task runs Uvicorn on loopback port 8001 with four processes and
four WSGI threads per process. Caddy trusts forwarding headers from the ALB
subnets. Web and search wait up to 30 seconds for application response
headers. VersionCheck has no proxy header deadline. An outbound Django
call needs its own timeout to release a blocked thread. The FxA token and
profile calls allow three seconds to connect and ten seconds between reads.

In writable mode Django authorizes a download and returns an internal path
relative to the stage EFS mount. Caddy serves the file from its read-only
mount, preserving the attachment, content type and cache policy. The
bootstrap deployment uses container-local storage and Django streams its
files. A successful conditional download can therefore appear in the Caddy
access log with upstream status 200 and final status 304. Use the
`X-AMO-Request-ID` to correlate Caddy with application diagnostics.

Both stage listeners expose HTTPS. Cloudflare DNS-only CNAMEs point
`services-stage.thunderbird.net` to the stage web load balancer and
`versioncheck-stage.thunderbird.net` to the stage VersionCheck load balancer.
Both names are covered by the listener certificates' `*.thunderbird.net` entry.

Copy the [stage `user.js`](../../tests/ui/thunderbird-stage/user.js) into a
disposable Thunderbird profile before starting Thunderbird. It directs add-on
browsing, discovery, and foreground and background update checks to stage.

At production cutover, preserve the
existing VersionCheck port-80 redirect to `https://addons.thunderbird.net`
with the original path and query on the production ALB. Production task
sizing is a separate decision.

### Configure deployment access

The repository variable `AWS_ROLE_ARN` identifies the ECR publisher, which
trusts `refs/heads/master`. The `stage` GitHub environment allows `master`
and uses a separate role from `AWS_STAGE_DEPLOY_ROLE_ARN`.
Bootstrap that role in account `768512802988`, region `us-west-2`, from
`stage-deploy-role.yaml`. The template identifies the three stage private
subnets and the stage EFS mount security group. The deploy job manages the
filesystem, access point and mount targets. The mount security group and its
ingress rules are provisioned with the stage network.

Apply the template before merging the first search release. The deploy role
needs permission to create the stage search service, its target group and rules
on the stage web listener.

Pulumi deregisters the previous ECS task definition after replacing it.
AWS authorizes deregistration at the account and region level. The role can
deregister any task definition in `us-west-2`. Registration and tagging are
scoped to the `thunderbird-addons-stage-*` families.

```bash
aws cloudformation deploy --region us-west-2 \
  --stack-name thunderbird-addons-stage-gha-deploy \
  --template-file stage-deploy-role.yaml --capabilities CAPABILITY_NAMED_IAM
```

The stage stack uses Pulumi Cloud's service-managed encryption. Set
`ATN_STAGE_PREVIEW_ONLY=true` on the environment to run a publication through
preview only. Clearing the variable restores automatic deployment.

### Stage Django cache

The stage release manages a single private Memcached node and its security
group alongside the ECS task definitions. Pulumi sets `MEMCACHE_LOCATION`
from the node's address and port for web, worker, VersionCheck and cron.
Search uses the web task definition. Django reads this value at startup.
An endpoint change produces new task revisions in the same release.

### Stage search

Pulumi provisions `atn-stage-search`, a private single-node Elasticsearch 5.6
domain with HTTPS access from the stage task security groups. Pulumi supplies
`STAGE_SEARCH_URL` to the app tasks. The index uses one shard and zero replicas.

When the endpoint changes, the workflow pauses stage's Celery worker while an
ECS task builds the public Thunderbird and SeaMonkey catalog and cross-app
static themes from stage MySQL. The task verifies the index count and publishes
the alias. The workflow starts the worker on the new endpoint so it can process
queued changes, then updates the web and search services. Later releases verify
the existing alias and check the public search API after ECS stabilizes. Stage
keeps statistics indexing disabled.

Apply the updated `stage-deploy-role.yaml` separately before merging the first
dedicated search release. The permissions cover the stage domain, its security
group and the catalog initialization task.

### Writable stage

`Pulumi.stage.yaml` enables writes for web, search, worker and cron in the
normal stage release. VersionCheck uses the read-only MySQL credential.
Writable tasks create the application directories on dedicated stage EFS
at `/var/addons` during startup. Historical database rows can reference
packages absent from stage EFS.

Stage sign-in uses the staging Mozilla Accounts client and provider URLs in
the version of `atn/stage/fxa` pinned in `settings_local_stage.py`. Update
that version ID when rotating the stage client.

Add-on search uses `addons_tbstage`. Per-add-on statistics return empty
series on stage and skip indexing. Site-wide reports read MySQL.

After deployment, sign in with a Mozilla Accounts staging user, save a profile
edit, and upload a stage-owned add-on. Verify worker validation, publication,
search and the downloaded package hash.

### Enabling scheduled jobs

The 16 schedules are disabled. Before enabling jobs, include the Scheduler
policy in the stage workflow's deployment targets and grant the stage deploy
role permission to update that policy. Apply the stage deploy role template
separately.

## Scheduled Tasks

16 cron jobs run via EventBridge Scheduler (all `DISABLED` by default):

| Task | Schedule | Command |
|------|----------|---------|
| auto-approve | Every 5 min | `manage auto_approve` |
| addon-last-updated | Hourly (:20) | `manage addon_last_updated` |
| info-request-warning | Hourly (:15) | `manage send_info_request_warning` |
| update-addon-appsupport | Hourly (:45) | `manage update_addon_appsupport` |
| cleanup-extracted-file | Hourly (:50) | `manage cleanup_extracted_file` |
| unhide-disabled-files | Hourly (:55) | `manage unhide_disabled_files` |
| hide-disabled-files | 05:25, 17:25 UTC | `manage hide_disabled_files` |
| cleanup-image-files | 06:25, 18:25 UTC | `manage cleanup_image_files` |
| update-user-ratings | 01:00 UTC | `manage update_user_ratings` |
| gc | 22:00 UTC | `manage gc` |
| dump-apps | 01:30 UTC | `manage dump_apps` |
| update-product-details | 01:45 UTC | `manage update_product_details` |
| add-latest-appversion | 02:00 UTC | `manage add_latest_appversion` |
| category-totals | 14:30 UTC | `manage category_totals` |
| update-global-totals | 00:40 UTC | `manage update_addon_hotness` |
| update-addon-daily-users | 00:20 UTC | `manage update_addon_daily_users` |

## Image Tagging

- `stage-latest` -- current stage build
- `sha-{commit}` -- per-commit builds
- ECR lifecycle: keep 50 tagged images, expire untagged after 7 days

## Secrets

No secrets are stored in the repository.

Application expects Secrets Manager paths under `atn/stage/*`:
- Database credentials (RW and RO variants)
- Django secret key
- External service configuration

See `settings_local_stage.py` for full mapping.

## Post-Deployment Verification

The search service runs one copy of the web task on the web cluster. The web
ALB forwards the search, tag, autocomplete and recommendation routes from
`config.stage.yaml` to its target group. During initial creation those routes
can return 503 until the first search task passes its health check. All other
routes keep the existing web target. To roll routing back, use stage operator
credentials to remove the search listener rules so the default listener action
forwards those paths to web. Revert the routing configuration before redeploying.

### ECS Services

```bash
for svc in web search worker versioncheck; do
  cluster=$svc
  if [[ $svc == search ]]; then cluster=web; fi
  echo "=== $svc ==="
  aws ecs describe-services \
    --cluster "thunderbird-addons-stage-${cluster}" \
    --services "thunderbird-addons-stage-${svc}" \
    --region us-west-2 \
    --query 'services[0].[desiredCount,runningCount,status]' \
    --output text
done
```

### Scheduled Tasks

```bash
aws scheduler list-schedules \
  --group-name thunderbird-addons-stage-cron \
  --region us-west-2 \
  --query 'Schedules[*].[Name,State,ScheduleExpression]' \
  --output table
```

### RO Healthcheck

Run `manage ro_healthcheck --json` as a one-off task using the active
worker task definition, its private subnets and its security group. Override
the worker container command and set `BOOTSTRAP_SAFE=true`. Read the
task exit code and its CloudWatch log for individual backend results.

## Resources Created

- VPC with public/private subnets across 3 AZs peered to existing default VPC
- ECR repository with lifecycle policy
- 4 ECS Fargate services (web, search, worker, versioncheck) with ALBs where applicable
- ElastiCache Redis replication group
- Single-node ElastiCache Memcached cluster for Django
- 16 EventBridge scheduled tasks
- IAM roles (task execution, task, scheduler, OIDC for CI)
- CloudWatch log groups with KMS encryption
- VPC endpoints (ECR, SSM, Logs, Secrets Manager, S3)
- Application autoscaling targets with a minimum of one task

## Parallel production deployment

The `thunderbird/thunderbird-addons/prod` stack uses the existing VPC, EFS and
Elasticsearch. It provisions private Fargate services, HTTPS origins, Redis,
Memcached and RabbitMQ. The public DNS and CDN origins, live database and
production search indexes are managed outside the stack.

### Bootstrap the deployment role

Protect the `production` branch with reviewed pull requests. Configure the GitHub
`production` environment with deployment restricted to that branch.

Before merging the branch switch, replace `stage` with `master` in the stage
ECR publisher's IAM trust and in the `stage` environment's branch rules.
Replace `stage` with `production` in the `production` environment's branch
rules. Set up production branch protection before creating the branch. Seed
it from the reviewed `master` commit once stage passes.

Apply the template separately with IAM administrator credentials. GitHub
Actions can create the bounded application runtime roles. The deployment role
and its policies are managed by this template.

```bash
aws cloudformation deploy --region us-west-2 \
  --stack-name thunderbird-addons-prod-gha-deploy \
  --template-file prod-deploy-role.yaml --capabilities CAPABILITY_NAMED_IAM
```

### Deploy the stack and release images

Each push to `production` builds a new image, pushes it to the existing production ECR
and deploys its digest. The workflow checks the production EFS access point
with a standalone Fargate task. It checks the mount mode, directory access and
an existing package. In writable mode, it checks directory write permission.

When a service is enabled below its configured minimum, Pulumi requests that
minimum explicitly. Subsequent deployments preserve autoscaler-managed task
counts at or above the minimum. The production search service also preserves
its running capacity at or above the configured minimum. The workflow waits
for ECS stability and verifies the search task's write mode.

The workflow records the image digest in Parameter Store after ECS, EFS, cron
and search verification. It uses that digest for previews and to restore the
previous image if a rollout fails. A connection, rate limit, or gateway error
in the search probe fails the workflow with the running digest recorded. A manual
dispatch previews by default. Choose `apply` to build and deploy from
`production`.

### Rehearsal and cutover settings

Set `deployment.servicesEnabled`, `deployment.writable`,
`deployment.workersEnabled`, and `deployment.schedulesEnabled` through reviewed
changes to `config.prod.yaml`. To start a read-only rehearsal, set
`servicesEnabled` and use a migrated rehearsal database with a SELECT-only
user. Django reads these values from AWS Secrets Manager:

| Secret | Value | Required when |
| --- | --- | --- |
| `atn/prod/fargate/mysql_ro` | JSON with `host`, `port`, `username`, and `password` | Services are enabled |
| `atn/prod/fargate/api_key_secret` | Contents of the existing production `api_key_secret.key` | Services are enabled |
| `atn/prod/fargate/mysql` | JSON with `host`, `port`, `username`, and `password` | Writes are enabled |

The deploy job checks that the required secrets have an active version.
Read-only mode uses the reader for both Django aliases and mounts EFS read-only.

The web ALB accepts public HTTP and HTTPS. The main website uses the Cloudflare
proxy, and `reviewers.addons.thunderbird.net` connects directly through its
DNS-only alias. HTTP redirects to the main website over HTTPS. The VersionCheck
ALB accepts HTTPS from the CloudFront origin-facing prefix list and the cutover
probe host. From that host, use `curl --resolve` and the ALB ENI's private IP to
preserve the public Host and TLS SNI.
Follow the production cutover runbook for the release sequence. Enable writes only
after verifying the promoted database and EFS access. Enable workers after the
write transition and schedules after verifying the workers.
