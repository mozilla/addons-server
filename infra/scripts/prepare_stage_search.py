"""Initialize private stage search and switch its Celery worker first."""

import os
from pathlib import Path
import subprocess
import sys

import boto3
from botocore.exceptions import ClientError
import yaml


WORKER = "thunderbird-addons-stage-worker"
TASK_FAMILY = "thunderbird-addons-stage-search-bootstrap"
CONTAINER = "search-bootstrap"
STARTED_BY = "atn-stage-search-bootstrap"
LOG_GROUP = "/ecs/thunderbird-addons-stage-cron"
WORKER_SCALING = {
    "ServiceNamespace": "ecs",
    "ScalableDimension": "ecs:service:DesiredCount",
    "ResourceId": f"service/{WORKER}/{WORKER}",
}
SCALING_PAUSED = dict.fromkeys(
    ("DynamicScalingInSuspended", "DynamicScalingOutSuspended", "ScheduledScalingSuspended"), True
)


def worker_service(ecs):
    service, = ecs.describe_services(cluster=WORKER, services=[WORKER])["services"]
    return service


def task_container(ecs, task_definition, name):
    task = ecs.describe_task_definition(taskDefinition=task_definition)["taskDefinition"]
    container, = (item for item in task["containerDefinitions"] if item["name"] == name)
    return task["taskDefinitionArn"], container


def search_endpoint(container):
    return next((item["value"] for item in container["environment"] if item["name"] == "STAGE_SEARCH_URL"), None)


def start_task(ecs, service, task_definition, command):
    result = ecs.run_task(
        cluster=WORKER,
        taskDefinition=task_definition,
        launchType="FARGATE",
        networkConfiguration=service["networkConfiguration"],
        startedBy=STARTED_BY,
        overrides={"containerOverrides": [{"name": CONTAINER, "command": command}]},
    )
    if result["failures"]:
        raise SystemExit(f"Could not start the stage search task: {result['failures']}")
    task, = result["tasks"]
    return task["taskArn"]


def wait_for_tasks(ecs, task_arns, attempts):
    for start in range(0, len(task_arns), 100):
        ecs.get_waiter("tasks_stopped").wait(
            cluster=WORKER, tasks=task_arns[start:start + 100],
            WaiterConfig={"Delay": 15, "MaxAttempts": attempts},
        )


def check_bootstrap(ecs, service, task_definition, command):
    # A cancelled release can leave a task running. Wait, then always use this release's image.
    wait_for_tasks(ecs, ecs.list_tasks(cluster=WORKER, startedBy=STARTED_BY)["taskArns"], 180)
    task_arn = start_task(ecs, service, task_definition, command)
    print(f"Waiting for stage search task {task_arn}", flush=True)
    wait_for_tasks(ecs, [task_arn], 180)
    task, = ecs.describe_tasks(cluster=WORKER, tasks=[task_arn])["tasks"]
    container = next((item for item in task["containers"] if item["name"] == CONTAINER), {})
    if container.get("exitCode") == 0:
        print("The stage search catalog is ready.")
        return

    task_id = task_arn.rsplit("/", 1)[-1]
    try:
        logs = boto3.client("logs").get_log_events(
            logGroupName=LOG_GROUP, logStreamName=f"{CONTAINER}/{CONTAINER}/{task_id}", limit=30
        )
        for event in logs["events"]:
            print(event["message"])
    except ClientError as exc:
        print(f"Could not read the stage search task log: {exc}")
    raise SystemExit(f"Stage search initialization failed: {task.get('stoppedReason')}")


def stop_worker(ecs, scaling):
    print("Pausing the stage worker while the private catalog builds.", flush=True)
    scaling.register_scalable_target(**WORKER_SCALING, MinCapacity=0, SuspendedState=SCALING_PAUSED)
    task_arns = ecs.list_tasks(cluster=WORKER, serviceName=WORKER)["taskArns"]
    ecs.update_service(cluster=WORKER, service=WORKER, desiredCount=0)
    ecs.get_waiter("services_stable").wait(cluster=WORKER, services=[WORKER])
    # ECS can report a stable service before tasks with desired status STOPPED exit.
    paginator = ecs.get_paginator("list_tasks")
    for page in paginator.paginate(cluster=WORKER, serviceName=WORKER, desiredStatus="STOPPED"):
        if page["taskArns"]:
            stopped_tasks = ecs.describe_tasks(cluster=WORKER, tasks=page["taskArns"])["tasks"]
            # Completed tasks age out of ECS history and would fail the waiter.
            task_arns.extend(task["taskArn"] for task in stopped_tasks if task["lastStatus"] != "STOPPED")
    wait_for_tasks(ecs, list(dict.fromkeys(task_arns)), 24)
    service = worker_service(ecs)
    if service["desiredCount"] or service["runningCount"] or service["pendingCount"]:
        raise SystemExit("The old stage worker did not stop.")


def restore_worker(ecs, scaling, desired_count):
    config = yaml.safe_load(Path(__file__).resolve().parents[1].joinpath("pulumi/config.stage.yaml").read_text())
    worker = config["resources"]["tb:autoscale:EcsServiceAutoscaler"]["worker"]
    suspend = worker.get("suspend", False)
    minimum = worker["min_capacity"]
    maximum = worker["max_capacity"]
    ecs.update_service(cluster=WORKER, service=WORKER, desiredCount=max(minimum, min(maximum, desired_count)))
    scaling.register_scalable_target(
        **WORKER_SCALING,
        MinCapacity=minimum,
        MaxCapacity=maximum,
        SuspendedState={
            "DynamicScalingInSuspended": suspend or worker.get("disable_scale_in", False),
            "DynamicScalingOutSuspended": suspend,
            "ScheduledScalingSuspended": suspend,
        },
    )


def main(worker_release):
    ecs = boto3.client("ecs")
    scaling = boto3.client("application-autoscaling")
    service = worker_service(ecs)
    task_definition, bootstrap = task_container(ecs, TASK_FAMILY, CONTAINER)
    _, worker = task_container(ecs, service["taskDefinition"], "worker")
    digest = os.environ["ATN_STAGE_IMAGE_DIGEST"]
    endpoint = search_endpoint(bootstrap)
    if not endpoint or not bootstrap["image"].endswith("@" + digest):
        raise SystemExit("Stage search task does not use the release image and private endpoint.")

    target, = scaling.describe_scalable_targets(
        ServiceNamespace="ecs", ResourceIds=[WORKER_SCALING["ResourceId"]],
        ScalableDimension=WORKER_SCALING["ScalableDimension"],
    )["ScalableTargets"]
    paused = target["MinCapacity"] == 0 and target["SuspendedState"] == SCALING_PAUSED
    switch_backend = search_endpoint(worker) != endpoint
    command = bootstrap["command"]
    try:
        if switch_backend:
            stop_worker(ecs, scaling)
        check_bootstrap(ecs, service, task_definition,
                        command + ["--rebuild"] if switch_backend else command)
        if switch_backend:
            subprocess.run(worker_release, check=True)
            ecs.get_waiter("services_stable").wait(cluster=WORKER, services=[WORKER])
            updated_service = worker_service(ecs)
            _, updated_worker = task_container(ecs, updated_service["taskDefinition"], "worker")
            if (any(updated_service[count] for count in ("desiredCount", "runningCount", "pendingCount"))
                    or search_endpoint(updated_worker) != endpoint):
                raise SystemExit("The stage worker did not switch to private search at zero capacity.")
    finally:
        if switch_backend or paused:
            restore_worker(ecs, scaling, service["desiredCount"])

    if switch_backend or paused:
        ecs.get_waiter("services_stable").wait(cluster=WORKER, services=[WORKER])
        _, worker = task_container(ecs, worker_service(ecs)["taskDefinition"], "worker")
        if search_endpoint(worker) != endpoint:
            raise SystemExit("The stage worker did not switch to private search.")


if __name__ == "__main__":
    main(sys.argv[1:])
