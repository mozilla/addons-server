"""Apply the ATN cutover SQL to the detached, write-fenced migration replica."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import time


TARGET = "amo-tb-database-migration-prod"
SOURCE = "amo-tb-database-master-prod"
SCHEMA = "addons_mozilla_org"
REGION = "us-west-2"
ACCOUNT = "768512802988"
MIGRATIONS = Path(__file__).resolve().parents[2] / "src/olympia/migrations"
ADVANCE = {
    1050: ("content-optimization",),
    1051: (
        "akismet-addon-action",
        "akismet-collection-action",
        "akismet-rating-action",
    ),
    1058: ("2fa-for-developers",),
}
MISSING = (1049, 1052, 1053, 1054, 1055, 1056, 1059, 1060, 1061, 1062, 1065, 1066)


def aws(*args):
    return json.loads(
        subprocess.check_output(
            ["aws", "--region", REGION, *args, "--output", "json"],
            text=True,
        )
    )


def instance(identifier):
    (record,) = aws(
        "rds", "describe-db-instances", "--db-instance-identifier", identifier
    )["DBInstances"]
    return record


def migration(number):
    (path,) = MIGRATIONS.glob(f"{number}-*.sql")
    return path.read_text().strip()


class Database:
    def __init__(self, mysql, endpoint, ca, expected_uuid, tunnel_port):
        payload = aws(
            "secretsmanager",
            "get-secret-value",
            "--secret-id",
            "atn/prod/fargate/mysql",
        )
        secret = json.loads(payload["SecretString"])
        if (
            not payload["ARN"].startswith(f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:")
            or secret["host"] != endpoint["Address"]
            or str(secret.get("port")) != str(endpoint["Port"])
            or secret.get("database", SCHEMA) != SCHEMA
        ):
            raise RuntimeError(
                "The writer secret does not identify the cutover database"
            )
        self.uuid = expected_uuid
        self.command = [
            mysql,
            "--no-defaults",
            "--protocol=TCP",
            f"--host={endpoint['Address']}",
            f"--port={tunnel_port or endpoint['Port']}",
            "--ssl-mode=VERIFY_IDENTITY",
            f"--ssl-ca={ca}",
            "--connect-timeout=5",
            "--skip-reconnect",
            "--batch",
            "--raw",
            "--skip-column-names",
            f"--user={secret['username']}",
            f"--database={SCHEMA}",
        ]
        self.env = {**os.environ, "MYSQL_PWD": secret["password"]}

    def query(self, sql, *options, timeout=1800):
        return subprocess.run(
            [*self.command, *options],
            input=sql,
            text=True,
            stdout=subprocess.PIPE,
            env=self.env,
            check=True,
            timeout=timeout,
        ).stdout.strip()

    def check(self, condition):
        if self.query(f"SELECT IF(({condition}), 1, 0);") != "1":
            raise RuntimeError(f"SQL verification failed: {condition}")

    def apply(self, number, operation, sql):
        print(f"{number} {operation} started", flush=True)
        start = time.monotonic()
        # PREPARE fails closed if the session reached a different server.
        guard = f"""
            SET SESSION lock_wait_timeout=5, innodb_lock_wait_timeout=5;
            SET SESSION sql_mode='STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION';
            SET @guard=IF(@@server_uuid='{self.uuid}' AND @@global.read_only=0
              AND @@global.super_read_only=0 AND @@global.event_scheduler='OFF',
              'DO 0', 'SELECT * FROM information_schema.MIGRATION_GUARD_FAILED');
            PREPARE migration_guard FROM @guard;
            EXECUTE migration_guard;
            DEALLOCATE PREPARE migration_guard;
        """
        # Killing an SSH tunnel's client may leave DDL running on the server.
        output = self.query(guard + sql, "--show-warnings", timeout=None)
        if output:
            print(output, flush=True)
        print(
            f"{number} {operation} finished in {time.monotonic() - start:.1f}s",
            flush=True,
        )


def columns(table, *names, count=None, extra=""):
    names_sql = ",".join(f"'{name}'" for name in names)
    expected = len(names) if count is None else count
    return (
        f"(SELECT COUNT(*)={expected} FROM information_schema.COLUMNS "
        f"WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='{table}' "
        f"AND COLUMN_NAME IN ({names_sql}) {extra})"
    )


def absent(*tables):
    names_sql = ",".join(f"'{name}'" for name in tables)
    return (
        "(SELECT COUNT(*)=0 FROM information_schema.TABLES "
        f"WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME IN ({names_sql}))"
    )


def ledger(version):
    return f"(SELECT COUNT(*)=1 AND MIN(version)={version} FROM schema_version)"


def preflight(db):
    db.check(
        f"@@server_uuid='{db.uuid}' AND @@global.read_only=0 "
        "AND @@global.super_read_only=0 AND @@global.event_scheduler='OFF' "
        f"AND @@global.log_bin=1 AND {ledger(1071)}"
    )
    for names in ADVANCE.values():
        names_sql = ",".join(f"'{name}'" for name in names)
        db.check(
            f"(SELECT COUNT(DISTINCT name)={len(names)} FROM waffle_switch "
            f"WHERE active=0 AND name IN ({names_sql}))"
        )
    for table, name in (
        ("versions", "source_git_hash"),
        ("version_previews", "colors"),
        ("discovery_discoveryitem", "position_override"),
        ("addons_addonreviewerflags", "needs_sensitive_data_access_review"),
        ("editors_autoapprovalsummary", "has_sensitive_data_access"),
        ("addons", "requires_sensitive_data_access"),
    ):
        db.check(columns(table, name))


def normalize_collections(db):
    db.check(columns("collections", "uuid", extra="AND COLUMN_TYPE='char(36)'"))
    counts = (
        "SELECT COUNT(*), COALESCE(SUM(uuid IS NULL),0), "
        "COALESCE(SUM(uuid LIKE '%-%'),0), "
        "COALESCE(SUM(uuid IS NOT NULL AND NOT REGEXP_LIKE(uuid, "
        "'^([0-9a-fA-F]{32}|[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})$')),0) "
        "FROM collections;"
    )
    total, null, _, invalid = map(int, db.query(counts).split("\t"))
    if invalid:
        raise RuntimeError(f"{invalid} malformed collection UUIDs")
    db.check(
        "NOT EXISTS (SELECT REPLACE(uuid, '-', '') AS compact FROM collections "
        "WHERE uuid IS NOT NULL GROUP BY compact HAVING COUNT(*)>1 LIMIT 1)"
    )
    update, alter = migration(1064).split(";", 1)
    db.apply(1064, "normalize UUIDs", update + " WHERE uuid LIKE '%-%';")
    db.apply(1064, "narrow UUID column", alter)
    db.check(columns("collections", "uuid", extra="AND COLUMN_TYPE='char(32)'"))
    if tuple(map(int, db.query(counts).split("\t"))) != (total, null, 0, 0):
        raise RuntimeError("Collection UUID counts changed unexpectedly")


def migrate(db):
    preflight(db)
    normalize_collections(db)
    checks = {
        1049: columns("addons", "locale_disambiguation", count=0),
        1052: columns("addons", "contributions", extra="AND IS_NULLABLE='NO'"),
        1053: absent("compatibility_reports", "compat_totals"),
        1054: "NOT EXISTS (SELECT 1 FROM waffle_switch WHERE name='boost-webextensions-in-search')",
        1055: "NOT EXISTS (SELECT 1 FROM waffle_switch WHERE name='activate-basket-sync')",
        1056: "(SELECT COUNT(*)=15 FROM categories WHERE application_id=61 AND addontype_id=10 "
        "AND id BETWEEN 400 AND 428 AND MOD(id,2)=0)",
        1059: columns(
            "addons",
            "auto_repackage",
            "externalsoftware",
            extra="AND COLUMN_DEFAULT='0'",
        ),
        1060: absent(
            "collection_subscriptions",
            "collections_votes",
            "stats_addons_collections_counts",
            "stats_collections_counts",
            "stats_collections",
        )
        + " AND "
        + columns("collections", "icontype", count=0),
        1061: absent("addons_dependencies"),
        1062: columns("addons", "auto_repackage", "externalsoftware", count=0),
        1065: columns(
            "hubrsskeys",
            "rsskey",
            extra="AND COLUMN_TYPE='char(32)' AND IS_NULLABLE='YES'",
        ),
        1066: absent("addons_addonfeaturecompatibility"),
        1072: "EXISTS (SELECT 1 FROM waffle_switch WHERE name='return-to-amo' AND active=0)",
        1073: columns(
            "abuse_reports",
            "client_id",
            "addon_name",
            "addon_summary",
            "addon_version",
            "addon_signature",
            "application",
            "application_version",
            "application_locale",
            "operating_system",
            "operating_system_version",
            "install_date",
            "reason",
            "addon_install_origin",
            "addon_install_method",
            "addon_install_entry_point",
        ),
        1074: columns(
            "abuse_reports", "country_code", extra="AND COLUMN_TYPE='varchar(2)'"
        )
        + " AND "
        + columns("abuse_reports", "ip_address", extra="AND IS_NULLABLE='YES'"),
        1075: columns("abuse_reports", "report_entry_point")
        + " AND "
        + columns("abuse_reports", "addon_install_entry_point", count=0),
        1076: "NOT EXISTS (SELECT 1 FROM waffle_switch WHERE name='disallow-legacy-submissions')",
        1077: "EXISTS (SELECT 1 FROM waffle_sample WHERE name='activate-autograph-file-signing' AND percent=0)",
        1078: columns("categories", "name", count=0),
        1079: absent("webext_permission_descriptions_translation_id"),
    }
    for number in MISSING:
        db.apply(number, "SQL", migration(number))
        db.check(checks[number])
    for number in range(1072, 1080):
        db.check(ledger(number - 1))
        # MySQL commits DDL implicitly. Check the physical result before
        # updating the Schematic ledger, even for data-only files.
        db.apply(number, "SQL", migration(number))
        db.check(checks[number])
        db.apply(
            number,
            "record ledger",
            f"UPDATE schema_version SET version={number} WHERE version={number-1};",
        )
    db.check(ledger(1079))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--replica-uuid", required=True, help="UUID recorded before promotion"
    )
    parser.add_argument(
        "--mysql", help="MySQL 8 executable or SSH-tunnel client wrapper"
    )
    parser.add_argument(
        "--tunnel-port",
        type=int,
        help="Local SSH port. The --mysql wrapper must resolve the RDS hostname to loopback.",
    )
    parser.add_argument(
        "--ca", type=Path, required=True, help="AWS us-west-2 RDS CA bundle"
    )
    args = parser.parse_args()
    if not re.fullmatch(
        r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", args.replica_uuid
    ):
        parser.error("Invalid database UUID")
    if args.tunnel_port is not None:
        if not 1 <= args.tunnel_port <= 65535:
            parser.error("--tunnel-port must be between 1 and 65535")
        if not args.mysql:
            parser.error(
                "--tunnel-port requires a --mysql wrapper that maps the RDS host to loopback"
            )
    target = instance(TARGET)
    source = instance(SOURCE)
    endpoint = target.get("Endpoint")
    source_endpoint = source.get("Endpoint")
    if (
        target["DBInstanceArn"] != f"arn:aws:rds:{REGION}:{ACCOUNT}:db:{TARGET}"
        or not endpoint
        or not source_endpoint
        or endpoint["Address"] == source_endpoint["Address"]
        or target["ReadReplicaDBInstanceIdentifiers"]
        or target.get("ReadReplicaSourceDBInstanceIdentifier")
        or target["DBInstanceStatus"] != "available"
        or target.get("PendingModifiedValues")
        or target["EngineVersion"] != "8.4.13"
        or target["PubliclyAccessible"]
        or not target["StorageEncrypted"]
    ):
        raise RuntimeError(
            "The target must be the detached and encrypted MySQL 8.4.13 migration replica"
        )
    db = Database(
        args.mysql or "mysql",
        endpoint,
        args.ca,
        args.replica_uuid,
        args.tunnel_port,
    )
    migrate(db)


if __name__ == "__main__":
    main()
