#!/bin/bash
# docker-entrypoint.sh
# Entrypoint script for ECS Fargate containers
#
# Service modes:
#   web          -- Run Uvicorn Django application (default)
#   caddy        -- Run the stage HTTP ingress and file server
#   worker       -- Run Celery worker
#   versioncheck -- Run VersionCheck with Uvicorn
#   scheduler    -- Run Celery beat scheduler
#   shell        -- Drop into bash shell
#   manage       -- Run Django management command
#
# Usage examples:
#   docker run image web
#   docker run image worker --queues default,priority
#   docker run image manage migrate
#
set -e

# Colour codes for logging (disabled if not a TTY)
if [ -t 1 ]; then
    RED='\033[0;31m'
    GREEN='\033[0;32m'
    YELLOW='\033[1;33m'
    NC='\033[0m'
else
    RED=''
    GREEN=''
    YELLOW=''
    NC=''
fi

log_info() {
    echo -e "${GREEN}[INFO]${NC} $1"
}

log_warn() {
    echo -e "${YELLOW}[WARN]${NC} $1"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

# Default values (can be overridden by environment variables)
: "${WEB_CONCURRENCY:=4}"
: "${PORT:=8000}"
: "${CELERY_CONCURRENCY:=4}"
: "${CELERY_QUEUES:=default,devhub,images,limited,priority,reviews}"
: "${CELERY_LOGLEVEL:=info}"
: "${DJANGO_SETTINGS_MODULE:=settings}"

export DJANGO_SETTINGS_MODULE

# Working directory
cd /data/olympia

prepare_stage_storage() {
    if [[ $DJANGO_SETTINGS_MODULE == settings_local_stage && ${BOOTSTRAP_SAFE:-true} == false ]]; then
        local root=${NETAPP_STORAGE_ROOT:?Writable stage tasks require NETAPP_STORAGE_ROOT}
        mkdir -p -- "$root"/{files/temp,guarded-addons,git-storage,cache} \
            "$root/shared_storage/tmp/packager" \
            "$root/shared_storage/uploads"/{addon_icons,collection_icons,previews,version-previews,userpics,reviewer_attachment}
    fi
}

# Function to run Django management commands
run_manage() {
    prepare_stage_storage
    log_info "Running management command: $*"
    exec python3 manage.py "$@"
}

# Web and VersionCheck both run bounded WSGI thread pools under Uvicorn.
start_uvicorn() {
    log_info "Starting $1 on port ${PORT} with ${WEB_CONCURRENCY} workers"
    local host=0.0.0.0
    local access_log=()
    if [[ ${ATN_CADDY_INGRESS:-} == 1 ]]; then
        host=127.0.0.1
        access_log=(--no-access-log)
    fi
    exec uvicorn "$1" --host "$host" --port "${PORT}" \
        --workers "${WEB_CONCURRENCY}" --http h11 --interface asgi3 \
        --timeout-keep-alive 65 --timeout-graceful-shutdown 25 \
        --lifespan off "${access_log[@]}" "${@:2}"
}

start_caddy() {
    # Search and web share a task definition. ECS identifies the actual service.
    if [[ ${ATN_SERVICE:-web} == web && -n ${ECS_CONTAINER_METADATA_URI_V4:-} ]]; then
        local service_name
        service_name=$(curl -fsS --max-time 3 "${ECS_CONTAINER_METADATA_URI_V4}/task" |
            python3 -c 'import json, sys; print(json.load(sys.stdin).get("ServiceName", ""))') || service_name=
        if [[ "$service_name" == *-search ]]; then
            export ATN_SERVICE=search
        fi
    fi
    exec python3 -u -m services.wsgi.access_log
}

start_web() {
    prepare_stage_storage
    python3 manage.py update_product_details || log_warn "Failed to update product details"
    start_uvicorn olympia.asgi:application --h11-max-incomplete-event-size 32768 "$@"
}

start_versioncheck() {
    start_uvicorn services.wsgi.versioncheck:asgi_application "$@"
}

# Function to start Celery worker
start_worker() {
    prepare_stage_storage
    log_info "Starting Celery worker..."
    log_info "Concurrency: ${CELERY_CONCURRENCY}, Queues: ${CELERY_QUEUES}, Loglevel: ${CELERY_LOGLEVEL}"

    exec celery \
        -A olympia.amo.celery \
        worker \
        --loglevel=${CELERY_LOGLEVEL} \
        --concurrency=${CELERY_CONCURRENCY} \
        -Q "${CELERY_QUEUES}" \
        "$@"
}

# Function to start Celery beat scheduler
start_scheduler() {
    log_info "Starting Celery beat scheduler..."

    exec celery \
        -A olympia.amo.celery \
        beat \
        --loglevel=${CELERY_LOGLEVEL} \
        "$@"
}

# Main entrypoint logic
main() {
    SERVICE_MODE="${1:-web}"

    log_info "Service mode: ${SERVICE_MODE}"
    log_info "Django settings: ${DJANGO_SETTINGS_MODULE}"

    case "${SERVICE_MODE}" in
        web)
            shift || true
            start_web "$@"
            ;;
        caddy)
            start_caddy
            ;;
        versioncheck)
            shift || true
            start_versioncheck "$@"
            ;;
        worker)
            shift || true
            start_worker "$@"
            ;;
        scheduler|beat)
            shift || true
            start_scheduler "$@"
            ;;
        shell)
            log_info "Starting shell..."
            exec /bin/bash
            ;;
        manage)
            shift
            run_manage "$@"
            ;;
        *)
            # If the command doesn't match a known service, run it directly
            log_info "Running command: $*"
            exec "$@"
            ;;
    esac
}

main "$@"
