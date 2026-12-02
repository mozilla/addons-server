# Thunderbird Add-ons Infra (Pulumi)

ECS Fargate infrastructure for addons-server (stage environment)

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

A pull request targeting `stage` builds the image and runs the application tests.
A push to `stage` publishes the image and starts the deploy job in the same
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

Both stage listeners expose HTTPS. At production cutover, preserve the
existing VersionCheck port-80 redirect to `https://addons.thunderbird.net`
with the original path and query on the production ALB. Production task
sizing is a separate decision.

### Configure deployment access

The repository variable `AWS_ROLE_ARN` identifies the ECR publisher. The
`stage` GitHub environment allows the `stage` branch and has no required
reviewers. Its `AWS_STAGE_DEPLOY_ROLE_ARN` variable identifies a separate role.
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

The environment secret `PULUMI_ACCESS_TOKEN` grants update access to
`thunderbird/thunderbird-addons/stage`. This stack uses Pulumi Cloud's
service-managed encryption. Set `ATN_STAGE_PREVIEW_ONLY=true` on the environment
to run a publication through preview only. Clearing the variable restores
automatic deployment.

### Stage Memcached cutover

From the reviewed checkout in `infra/pulumi`, set `ATN_STAGE_IMAGE_DIGEST`
to the deployed image digest and record the current version of
`atn/stage/cache_host`. Before merging, use stage operator credentials to
provision the cache and store the single node's `host:port` in that secret.

```bash
export AWS_DEFAULT_REGION=us-west-2
stack=thunderbird/thunderbird-addons/stage
prefix='urn:pulumi:stage::thunderbird-addons::'
targets=(
  --target "${prefix}aws:ec2/securityGroup:SecurityGroup::thunderbird-addons-stage-memcached"
  --target "${prefix}aws:elasticache/cluster:Cluster::thunderbird-addons-stage-memcached"
)
pulumi preview --stack "$stack" "${targets[@]}"
pulumi up --stack "$stack" "${targets[@]}" &&
endpoint=$(pulumi stack output memcached_endpoint --stack "$stack") &&
  aws secretsmanager put-secret-value \
    --secret-id atn/stage/cache_host --secret-string "$endpoint"
```

The release workflow rolls the application tasks on merge, and Django reads
the new endpoint at startup. To roll back, restore the previous secret version
to `AWSCURRENT` and recycle the stage web, search, worker and VersionCheck tasks.
Cron reads the current endpoint on its next launch.

### First rollout

1. Recover the dedicated `atn-stage-rabbitmq` broker in place using its
   supported instance type in `config.stage.yaml`. Schedule the change for
   maintenance or reboot that broker to apply it. Wait for `RUNNING` and
   run `python ../scripts/preflight_check.py --check broker` in the
   infrastructure virtualenv. The deploy job checks the stage secret's AMQPS
   endpoint against this broker before applying.
2. Leave `ATN_STAGE_WRITABLE` unset for the first deployment. Web and worker
   mount the dedicated stage EFS at `/var/addons` and initially use
   `/tmp/storage` as their application storage root. VersionCheck uses read-only
   credentials. The deployment sets the desired count to one task per service.
   Application Auto Scaling can adjust capacity between deployments.
   The 16 cron schedules stay disabled.
3. From the stage task network, run `manage ro_healthcheck --json` with the
   deployed worker image. Verify the stage database schema, cache and search
   aliases, broker/vhost and mounted EFS before enabling writes. Rows copied
   from the legacy database can refer to files absent from stage storage.
4. Set the environment variable `ATN_STAGE_WRITABLE=true` and rerun **only
   the deploy job** for the current stage publication. Use `gh run rerun
   <run-id> --job <deploy-job-id>` to keep its image digest. Web and worker
   can now write to stage. VersionCheck stays read-only. The variable persists
   for subsequent releases.
5. Once the new image is running, record the current and pending version IDs
   of `atn/stage/fxa`, then promote the verified stage-client version and
   recycle the stage tasks. Check the anonymous redirect and registered
   callback. A tester with a Mozilla Accounts staging account completes
   login and logout in their browser. To undo the credential switch, restore
   the recorded current version and recycle the tasks.
6. Correct the Scheduler role's cluster condition before enabling any jobs.
   From the reviewed stage checkout, set `ATN_STAGE_IMAGE_DIGEST` to the
   published digest and `ATN_STAGE_WRITABLE` to the environment's mode.
   Preview and apply only the policy with operator credentials. The CI deploy
   role can update the stage schedules and pass their role. IAM policy editing
   is an operator operation.

   ```bash
   stack=thunderbird/thunderbird-addons/stage
   policy='urn:pulumi:stage::thunderbird-addons::aws:iam/policy:Policy::thunderbird-addons-stage-scheduler-policy'
   pulumi preview --stack "$stack" --target "$policy"
   pulumi up --stack "$stack" --target "$policy"
   ```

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
