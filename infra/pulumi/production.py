"""Resources and inputs specific to the parallel production deployment."""

import json
from urllib.parse import quote, urlsplit

import pulumi
import pulumi_aws as aws
import pulumi_random as random
from tb_pulumi.fargate import FargateServiceAlb

SECRET_PREFIX = "atn/prod/fargate"
DATABASE_KEYS = ("host", "port", "username", "password")


def runtime_boundary(project):
    return (
        f"arn:aws:iam::{project.aws_account_id}:policy/"
        f"{project.name_prefix}-runtime-boundary"
    )


def secret_resources(project, writable):
    prefix = (
        f"arn:aws:secretsmanager:{project.aws_region}:{project.aws_account_id}:secret:"
    )
    paths = [
        *(
            f"atn/prod/{name}"
            for name in (
                "django_secret_key",
                "email_url",
                "fxa",
                "inbound_email",
                "recaptcha",
            )
        ),
        *(
            f"{SECRET_PREFIX}/{name}"
            for name in ("api_key_secret", "celery_broker", "mysql_ro")
        ),
    ]
    if writable:
        paths.append(f"{SECRET_PREFIX}/mysql")
    return [f"{prefix}{path}-??????" for path in paths]


def network(project, config):
    vpc = aws.ec2.get_vpc(id=config["vpc_id"])
    public_subnets = [
        aws.ec2.Subnet.get(f"{project.name_prefix}-existing-public-{index}", subnet_id)
        for index, subnet_id in enumerate(config["public_subnet_ids"])
    ]
    # This provider version predates regional NAT in aws.ec2.NatGateway.
    # Cloud Control supports automatic AZ coverage and address allocation.
    nat = aws.cloudcontrol.Resource(
        f"{project.name_prefix}-nat",
        type_name="AWS::EC2::NatGateway",
        desired_state=json.dumps(
            {
                "AvailabilityMode": "regional",
                "ConnectivityType": "public",
                "VpcId": vpc.id,
                "Tags": [
                    {"Key": key, "Value": value}
                    for key, value in project.common_tags.items()
                ],
            }
        ),
    )
    route_table = aws.ec2.RouteTable(
        f"{project.name_prefix}-private",
        vpc_id=vpc.id,
        routes=[
            {
                "cidr_block": "0.0.0.0/0",
                "nat_gateway_id": nat.properties.apply(
                    lambda properties: json.loads(properties)["NatGatewayId"]
                ),
            }
        ],
        tags=project.common_tags,
    )
    private_subnets = []
    routes = []
    for zone, cidr in config["private_subnets"].items():
        name = f"{project.name_prefix}-private-{zone}"
        subnet = aws.ec2.Subnet(
            name,
            vpc_id=vpc.id,
            availability_zone=zone,
            cidr_block=cidr,
            map_public_ip_on_launch=False,
            tags={**project.common_tags, "Name": name},
        )
        private_subnets.append(subnet)
        routes.append(
            aws.ec2.RouteTableAssociation(
                name,
                subnet_id=subnet.id,
                route_table_id=route_table.id,
            )
        )
    return vpc, public_subnets, private_subnets, routes


def allow_backend_access(project, config, container_sgs):
    rules = []
    for backend, spec in config.items():
        for security_group in spec["security_groups"]:
            for service in spec["services"]:
                rules.append(
                    aws.vpc.SecurityGroupIngressRule(
                        f"{project.name_prefix}-{backend}-{security_group}-{service}",
                        security_group_id=security_group,
                        referenced_security_group_id=container_sgs[service]
                        .resources["sg"]
                        .id,
                        ip_protocol="tcp",
                        from_port=spec["port"],
                        to_port=spec["port"],
                        tags=project.common_tags,
                    )
                )
    return rules


def data_access(project, role_name, role_type, config, access_point, writable):
    fs_arn = (
        f"arn:aws:elasticfilesystem:{project.aws_region}:{project.aws_account_id}"
        f":file-system/{config['filesystem_id']}"
    )
    bucket_arn = f"arn:aws:s3:::{config['stats_bucket']}"
    efs_actions = ["elasticfilesystem:ClientMount"]
    if writable:
        efs_actions.append("elasticfilesystem:ClientWrite")
    deny_writes = (
        []
        if writable
        else [
            {
                "Effect": "Deny",
                "Action": "elasticfilesystem:ClientWrite",
                "Resource": fs_arn,
            }
        ]
    )
    return aws.iam.RolePolicy(
        f"{project.name_prefix}-{role_type}-data",
        role=role_name,
        policy=access_point.arn.apply(
            lambda arn: json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Action": efs_actions,
                            "Resource": fs_arn,
                            "Condition": {
                                "StringEquals": {
                                    "elasticfilesystem:AccessPointArn": arn
                                }
                            },
                        },
                        *deny_writes,
                        {
                            "Effect": "Allow",
                            "Action": "s3:ListBucket",
                            "Resource": bucket_arn,
                        },
                        {
                            "Effect": "Allow",
                            "Action": "s3:GetObject",
                            "Resource": f"{bucket_arn}/amo_stats/*",
                        },
                    ],
                }
            )
        ),
    )


def fargate_service(
    project,
    name,
    config,
    public_subnets,
    private_subnets,
    alb_sgs,
    task_sgs,
    environment,
    dependencies,
    ignore_desired_count,
):
    """Create the service with separate ALB and ECS subnet lists."""
    tags = project.common_tags
    cluster = aws.ecs.Cluster(
        name,
        name=name,
        settings=[{"name": "containerInsights", "value": "enabled"}],
        tags=tags,
    )
    endpoint_config = config.get("services", {})
    alb = None
    load_balancers = []
    if endpoint_config:
        alb = FargateServiceAlb(
            f"{name}-fargateservicealb",
            project,
            subnets=public_subnets,
            exclude_from_project=True,
            internal=False,
            security_groups=alb_sgs,
            services=endpoint_config,
            tags=tags,
        )
        load_balancers = [
            {
                "target_group_arn": alb.resources["target_groups"][key].arn,
                "container_name": endpoint["container_name"],
                "container_port": endpoint["container_port"],
            }
            for key, endpoint in endpoint_config.items()
        ]
        dependencies = [*dependencies, *alb.resources["listeners"].values()]
        for key, load_balancer in alb.resources["albs"].items():
            pulumi.export(f"{key}_origin_dns", load_balancer.dns_name)

    execution_role = aws.iam.Role(
        f"{name}-execution",
        name=f"{name}-execution",
        tags=tags,
        permissions_boundary=runtime_boundary(project),
        assume_role_policy=json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Principal": {"Service": "ecs-tasks.amazonaws.com"},
                        "Action": "sts:AssumeRole",
                    }
                ],
            }
        ),
    )
    execution_policy = aws.iam.RolePolicyAttachment(
        f"{name}-execution",
        role=execution_role.name,
        policy_arn="arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy",
    )
    logs = aws.cloudwatch.LogGroup(
        name,
        name=f"/ecs/{name}",
        retention_in_days=30,
        tags=tags,
    )
    task_config = config["task_definition"]
    containers = task_config.pop("container_definitions")
    for container_name, container in containers.items():
        container["name"] = container_name
        if container_name != "caddy":
            container["environment"].extend(environment)
        container["logConfiguration"] = {
            "logDriver": "awslogs",
            "options": {
                "awslogs-group": logs.name,
                "awslogs-region": project.aws_region,
                "awslogs-stream-prefix": "ecs",
            },
        }
    task = aws.ecs.TaskDefinition(
        f"{name}-taskdef",
        family=name,
        tags=tags,
        execution_role_arn=execution_role.arn,
        container_definitions=pulumi.Output.json_dumps(list(containers.values())),
        skip_destroy=True,
        opts=pulumi.ResourceOptions(depends_on=[execution_policy]),
        **task_config,
    )
    service = aws.ecs.Service(
        name,
        name=name,
        cluster=cluster.arn,
        task_definition=task.arn,
        desired_count=config["desired_count"],
        launch_type="FARGATE",
        deployment_circuit_breaker={"enable": True, "rollback": True},
        health_check_grace_period_seconds=config.get(
            "health_check_grace_period_seconds"
        ),
        network_configuration={
            "subnets": [subnet.id for subnet in private_subnets],
            "security_groups": task_sgs,
            "assign_public_ip": False,
        },
        load_balancers=load_balancers or None,
        tags=tags,
        opts=pulumi.ResourceOptions(
            depends_on=dependencies,
            ignore_changes=["desired_count"] if ignore_desired_count else None,
        ),
    )
    return {
        "cluster": cluster,
        "service": service,
        "task_definition": task,
        "fargate_service_alb": alb,
    }


def create_secret(project, name, value, *, existing_arn=None):
    secret = aws.secretsmanager.Secret(
        f"{project.name_prefix}-{name}",
        name=f"{SECRET_PREFIX}/{name}",
        tags=project.common_tags,
        opts=pulumi.ResourceOptions(protect=True, import_=existing_arn),
    )
    return aws.secretsmanager.SecretVersion(
        f"{project.name_prefix}-{name}",
        secret_id=secret.id,
        secret_string=value,
    )


def app_secrets(project, config, services_enabled, writable):
    def database_value(value):
        if not isinstance(value, dict) or set(value) != set(DATABASE_KEYS):
            raise ValueError(
                "Database credentials require host, port, username and password"
            )
        if not all(value[key] for key in DATABASE_KEYS):
            raise ValueError("Database credentials must have nonempty fields")
        return json.dumps(value)

    credentials = []
    for name, option, required in (
        ("mysql_ro", "readerDatabase", services_enabled),
        ("mysql", "writerDatabase", writable),
    ):
        value = (
            config.require_secret_object(option)
            if required
            else config.get_secret_object(option)
        )
        if value is not None:
            credentials.append(
                create_secret(project, name, value.apply(database_value))
            )
    key = (
        config.require_secret("apiKeySecret")
        if services_enabled
        else config.get_secret("apiKeySecret")
    )
    if key is not None:
        credentials.append(create_secret(project, "api_key_secret", key))
    return credentials


def broker_password(project):
    return random.RandomPassword(
        f"{project.name_prefix}-mq-password", length=40, special=False
    ).result


def broker_endpoints(instances, scheme):
    prefix = f"{scheme}://"
    return [
        endpoint
        for instance in instances or ()
        for endpoint in instance.get("endpoints") or ()
        if endpoint.startswith(prefix)
    ]


def broker_url(username, password, instances):
    endpoints = broker_endpoints(instances, "amqps")
    if not endpoints:
        raise ValueError("RabbitMQ did not return an AMQPS endpoint")
    endpoint = urlsplit(endpoints[0])
    return f"amqps://{quote(username, safe='')}:{quote(password, safe='')}@{endpoint.netloc}//"
