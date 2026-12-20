"""Read-only integrity diagnostics for DataVista SQLite databases."""

import json
import sqlite3
from collections import defaultdict
from pathlib import Path

from datavista import create_app
from datavista.extensions import db

TENANT_TABLES = (
    "users",
    "customers",
    "products",
    "sellers",
    "orders",
    "order_items",
    "payments",
    "reviews",
    "dataset_imports",
    "imported_sales",
    "stored_objects",
    "company_invites",
    "subscriptions",
    "audit_logs",
    "scheduled_reports",
    "error_events",
)

EXPECTED_GLOBAL_TABLES = ("companies", "schema_migrations", "auth_rate_limits")

BUSINESS_RELATIONSHIPS = (
    ("orders", "customer_id", "customers", "id"),
    ("order_items", "order_id", "orders", "id"),
    ("order_items", "product_id", "products", "id"),
    ("order_items", "seller_id", "sellers", "id"),
    ("payments", "order_id", "orders", "id"),
    ("reviews", "order_id", "orders", "id"),
    ("imported_sales", "dataset_import_id", "dataset_imports", "id"),
    ("stored_objects", "dataset_import_id", "dataset_imports", "id"),
    ("stored_objects", "created_by_user_id", "users", "id"),
    ("scheduled_reports", "dataset_import_id", "dataset_imports", "id"),
    ("company_invites", "invited_by_user_id", "users", "id"),
    ("audit_logs", "actor_user_id", "users", "id"),
    ("error_events", "actor_user_id", "users", "id"),
)

REQUIRED_RELATIONSHIPS = (
    ("orders", "customer_id"),
    ("order_items", "order_id"),
    ("payments", "order_id"),
    ("reviews", "order_id"),
    ("imported_sales", "dataset_import_id"),
    ("scheduled_reports", "dataset_import_id"),
    ("company_invites", "invited_by_user_id"),
)

EXPECTED_UNIQUES = {
    "companies": (("slug",),),
    "users": (("email",),),
    "customers": (("external_id",),),
    "products": (("external_id",),),
    "sellers": (("external_id",),),
    "orders": (("external_id",),),
    "reviews": (("external_id",),),
    "company_invites": (("token_hash",), ("company_id", "email")),
    "subscriptions": (("company_id",), ("provider_customer_id",), ("provider_subscription_id",)),
    "order_items": (("order_id", "item_number"),),
    "payments": (("order_id", "sequence"),),
    "imported_sales": (("dataset_import_id", "source_row"),),
    "stored_objects": (("object_key",),),
    "scheduled_reports": (
        ("company_id", "dataset_import_id", "cadence", "period_start"),
    ),
}


def _quote(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def _tables(connection):
    return {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }


def _columns(connection, table):
    return [dict(row) for row in connection.execute(f"PRAGMA table_info({_quote(table)})")]


def _foreign_keys(connection, table):
    return [dict(row) for row in connection.execute(f"PRAGMA foreign_key_list({_quote(table)})")]


def _has_foreign_key(connection, table, column, parent_table, parent_column):
    return any(
        foreign_key["from"] == column
        and foreign_key["table"] == parent_table
        and foreign_key["to"] == parent_column
        for foreign_key in _foreign_keys(connection, table)
    )


def _has_composite_tenant_foreign_key(connection, table, column, parent_table):
    grouped = defaultdict(list)
    for foreign_key in _foreign_keys(connection, table):
        grouped[foreign_key["id"]].append(foreign_key)
    expected_columns = {("company_id", "company_id"), (column, "id")}
    return any(
        len(foreign_keys) == 2
        and { (item["from"], item["to"]) for item in foreign_keys }
        == expected_columns
        and all(item["table"] == parent_table for item in foreign_keys)
        for foreign_keys in grouped.values()
    )


def _unique_indexes(connection, table):
    indexes = {}
    for index in connection.execute(f"PRAGMA index_list({_quote(table)})"):
        if not index["unique"]:
            continue
        columns = tuple(
            row["name"]
            for row in connection.execute(
                f"PRAGMA index_info({_quote(index['name'])})"
            )
        )
        indexes.setdefault(columns, []).append(index["name"])
    return indexes


def _count(connection, sql):
    return int(connection.execute(sql).fetchone()[0])


def audit_connection(connection):
    """Return aggregate schema and data findings without modifying the connection."""
    connection.row_factory = sqlite3.Row
    tables = _tables(connection)
    table_details = {}
    for table in sorted(tables):
        columns = _columns(connection, table)
        indexes = []
        for index in connection.execute(f"PRAGMA index_list({_quote(table)})"):
            index_columns = [
                row["name"]
                for row in connection.execute(
                    f"PRAGMA index_info({_quote(index['name'])})"
                )
            ]
            indexes.append(
                {
                    "name": index["name"],
                    "unique": bool(index["unique"]),
                    "columns": index_columns,
                }
            )
        triggers = [
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='trigger' AND tbl_name=? ORDER BY name",
                (table,),
            )
        ]
        table_details[table] = {
            "rows": _count(connection, f"SELECT COUNT(*) FROM {_quote(table)}"),
            "columns": [
                {
                    "name": column["name"],
                    "type": column["type"],
                    "not_null": bool(column["notnull"]),
                    "primary_key": bool(column["pk"]),
                    "default": column["dflt_value"],
                }
                for column in columns
            ],
            "foreign_keys": _foreign_keys(connection, table),
            "indexes": indexes,
            "triggers": triggers,
        }

    missing_tenant_tables = sorted(set(TENANT_TABLES) - tables)
    missing_global_tables = sorted(set(EXPECTED_GLOBAL_TABLES) - tables)
    null_company_counts = {}
    invalid_company_counts = {}
    nullable_company_columns = []
    missing_company_foreign_keys = []
    for table in TENANT_TABLES:
        if table not in tables:
            continue
        columns = {column["name"]: column for column in _columns(connection, table)}
        if "company_id" not in columns:
            null_company_counts[table] = None
            missing_company_foreign_keys.append(table)
            continue
        null_company_counts[table] = _count(
            connection,
            f"SELECT COUNT(*) FROM {_quote(table)} WHERE company_id IS NULL",
        )
        if not columns["company_id"]["notnull"]:
            nullable_company_columns.append(table)
        if "companies" in tables:
            invalid_company_counts[table] = _count(
                connection,
                f"SELECT COUNT(*) FROM {_quote(table)} AS child "
                "LEFT JOIN companies AS parent ON parent.id=child.company_id "
                "WHERE child.company_id IS NOT NULL AND parent.id IS NULL",
            )
        if not _has_foreign_key(connection, table, "company_id", "companies", "id"):
            missing_company_foreign_keys.append(table)

    orphan_relationship_counts = {}
    cross_tenant_relationship_counts = {}
    missing_business_foreign_keys = []
    missing_composite_tenant_foreign_keys = []
    for child, child_column, parent, parent_column in BUSINESS_RELATIONSHIPS:
        label = f"{child}.{child_column}->{parent}.{parent_column}"
        if child not in tables or parent not in tables:
            orphan_relationship_counts[label] = None
            cross_tenant_relationship_counts[label] = None
            missing_business_foreign_keys.append(label)
            continue
        child_columns = {column["name"] for column in _columns(connection, child)}
        parent_columns = {column["name"] for column in _columns(connection, parent)}
        if child_column not in child_columns or parent_column not in parent_columns:
            orphan_relationship_counts[label] = None
            cross_tenant_relationship_counts[label] = None
            missing_business_foreign_keys.append(label)
            continue
        orphan_relationship_counts[label] = _count(
            connection,
            f"SELECT COUNT(*) FROM {_quote(child)} AS child "
            f"LEFT JOIN {_quote(parent)} AS parent "
            f"ON parent.{_quote(parent_column)}=child.{_quote(child_column)} "
            f"WHERE child.{_quote(child_column)} IS NOT NULL "
            f"AND parent.{_quote(parent_column)} IS NULL",
        )
        if "company_id" in child_columns and "company_id" in parent_columns:
            cross_tenant_relationship_counts[label] = _count(
                connection,
                f"SELECT COUNT(*) FROM {_quote(child)} AS child "
                f"JOIN {_quote(parent)} AS parent "
                f"ON parent.{_quote(parent_column)}=child.{_quote(child_column)} "
                f"WHERE child.{_quote(child_column)} IS NOT NULL "
                "AND child.company_id IS NOT NULL AND parent.company_id IS NOT NULL "
                "AND child.company_id != parent.company_id",
            )
        else:
            cross_tenant_relationship_counts[label] = None
        if not _has_foreign_key(
            connection, child, child_column, parent, parent_column
        ):
            missing_business_foreign_keys.append(label)
        if not _has_composite_tenant_foreign_key(
            connection, child, child_column, parent
        ):
            missing_composite_tenant_foreign_keys.append(label)

    tenant_parent_tables = sorted({relationship[2] for relationship in BUSINESS_RELATIONSHIPS})
    missing_tenant_parent_keys = []
    for table in tenant_parent_tables:
        if table not in tables or not {"company_id", "id"}.issubset(
            {column["name"] for column in _columns(connection, table)}
        ):
            missing_tenant_parent_keys.append(table)
        elif ("company_id", "id") not in _unique_indexes(connection, table):
            missing_tenant_parent_keys.append(table)

    required_relationship_nulls = {}
    for table, column in REQUIRED_RELATIONSHIPS:
        if table in tables and column in {
            item["name"] for item in _columns(connection, table)
        }:
            required_relationship_nulls[f"{table}.{column}"] = _count(
                connection,
                f"SELECT COUNT(*) FROM {_quote(table)} WHERE {_quote(column)} IS NULL",
            )

    missing_unique_constraints = []
    duplicate_identifier_groups = {}
    for table, unique_groups in EXPECTED_UNIQUES.items():
        if table not in tables:
            continue
        actual = _unique_indexes(connection, table)
        columns = {column["name"] for column in _columns(connection, table)}
        for group in unique_groups:
            label = f"{table}({','.join(group)})"
            if not set(group).issubset(columns):
                missing_unique_constraints.append(label)
                duplicate_identifier_groups[label] = None
                continue
            if group not in actual:
                missing_unique_constraints.append(label)
            where = " AND ".join(f"{_quote(column)} IS NOT NULL" for column in group)
            group_by = ", ".join(_quote(column) for column in group)
            duplicate_identifier_groups[label] = _count(
                connection,
                f"SELECT COUNT(*) FROM (SELECT 1 FROM {_quote(table)} "
                f"WHERE {where} GROUP BY {group_by} HAVING COUNT(*) > 1)",
            )

    integrity_results = [
        row[0] for row in connection.execute("PRAGMA integrity_check").fetchall()
    ]
    foreign_key_violations = [
        dict(row) for row in connection.execute("PRAGMA foreign_key_check").fetchall()
    ]
    foreign_key_violation_counts = {}
    for violation in foreign_key_violations:
        table = violation["table"]
        foreign_key_violation_counts[table] = (
            foreign_key_violation_counts.get(table, 0) + 1
        )
    migration_history = []
    if "schema_migrations" in tables:
        migration_history = [
            dict(row)
            for row in connection.execute(
                "SELECT revision, applied_at FROM schema_migrations "
                "ORDER BY applied_at, revision"
            )
        ]

    legacy_company_id = None
    legacy_workspace_counts = {}
    if "companies" in tables and "slug" in {
        column["name"] for column in _columns(connection, "companies")
    }:
        row = connection.execute(
            "SELECT id FROM companies WHERE slug='legacy-workspace'"
        ).fetchone()
        if row:
            legacy_company_id = row["id"]
    for table in TENANT_TABLES:
        if table in tables and legacy_company_id is not None and "company_id" in {
            column["name"] for column in _columns(connection, table)
        }:
            legacy_workspace_counts[table] = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM {_quote(table)} WHERE company_id=?",
                    (legacy_company_id,),
                ).fetchone()[0]
            )

    legacy_user_rows = None
    legacy_user_email_overlap_count = None
    if "user" in tables:
        legacy_user_rows = table_details["user"]["rows"]
        if "users" in tables:
            legacy_user_email_overlap_count = _count(
                connection,
                'SELECT COUNT(*) FROM "user" AS legacy '
                "JOIN users AS active ON lower(legacy.email)=lower(active.email)",
            )

    blockers = []
    if missing_tenant_tables:
        blockers.append({"type": "missing_tenant_tables", "tables": missing_tenant_tables})
    missing_critical_global_tables = sorted(
        set(missing_global_tables) - {"auth_rate_limits"}
    )
    if missing_critical_global_tables:
        blockers.append(
            {
                "type": "missing_critical_global_tables",
                "tables": missing_critical_global_tables,
            }
        )
    for table, count in null_company_counts.items():
        if count is None or count:
            blockers.append(
                {"type": "null_or_missing_company_id", "table": table, "count": count}
            )
    for table, count in invalid_company_counts.items():
        if count:
            blockers.append(
                {"type": "invalid_company_reference", "table": table, "count": count}
            )
    for label, count in orphan_relationship_counts.items():
        if count is None or count:
            blockers.append(
                {"type": "orphan_relationship", "relationship": label, "count": count}
            )
    for label, count in cross_tenant_relationship_counts.items():
        if count is None or count:
            blockers.append(
                {"type": "cross_tenant_relationship", "relationship": label, "count": count}
            )
    for label, count in required_relationship_nulls.items():
        if count:
            blockers.append(
                {"type": "null_required_relationship", "relationship": label, "count": count}
            )
    for label, count in duplicate_identifier_groups.items():
        if count is None or count:
            blockers.append(
                {"type": "duplicate_or_unverifiable_identifier", "identifier": label, "count": count}
            )
    if integrity_results != ["ok"]:
        blockers.append(
            {"type": "integrity_check_failed", "results": integrity_results}
        )
    if foreign_key_violations:
        blockers.append(
            {
                "type": "foreign_key_check_failed",
                "count": len(foreign_key_violations),
                "by_table": foreign_key_violation_counts,
            }
        )

    tenant_row_counts = {
        table: table_details[table]["rows"]
        for table in TENANT_TABLES
        if table in table_details
    }
    return {
        "tables": table_details,
        "tenant_row_counts": tenant_row_counts,
        "tenant_owned_total": sum(tenant_row_counts.values()),
        "companies_count": table_details.get("companies", {}).get("rows"),
        "missing_global_tables": missing_global_tables,
        "missing_tenant_tables": missing_tenant_tables,
        "null_company_counts": null_company_counts,
        "invalid_company_counts": invalid_company_counts,
        "nullable_company_columns": nullable_company_columns,
        "missing_company_foreign_keys": sorted(set(missing_company_foreign_keys)),
        "orphan_relationship_counts": orphan_relationship_counts,
        "cross_tenant_relationship_counts": cross_tenant_relationship_counts,
        "missing_business_foreign_keys": sorted(set(missing_business_foreign_keys)),
        "missing_composite_tenant_foreign_keys": sorted(
            set(missing_composite_tenant_foreign_keys)
        ),
        "missing_tenant_parent_keys": missing_tenant_parent_keys,
        "required_relationship_nulls": required_relationship_nulls,
        "missing_unique_constraints": sorted(set(missing_unique_constraints)),
        "duplicate_identifier_groups": duplicate_identifier_groups,
        "integrity_check": integrity_results,
        "foreign_key_violation_count": len(foreign_key_violations),
        "foreign_key_violation_counts": foreign_key_violation_counts,
        "migration_history": migration_history,
        "legacy_workspace_counts": legacy_workspace_counts,
        "legacy_user_rows": legacy_user_rows,
        "legacy_user_email_overlap_count": legacy_user_email_overlap_count,
        "blocking_data_findings": blockers,
        "ownership_preflight_passed": not blockers,
    }


def audit_sqlite_database(path):
    """Inspect an existing SQLite file using a read-only, query-only connection."""
    database_path = Path(path).expanduser().resolve()
    if not database_path.is_file():
        raise FileNotFoundError(f"SQLite database not found: {database_path}")
    uri = f"{database_path.as_uri()}?mode=ro"
    try:
        with sqlite3.connect(uri, uri=True) as connection:
            connection.execute("PRAGMA query_only=ON")
            return audit_connection(connection)
    except sqlite3.DatabaseError as error:
        raise RuntimeError(
            f"Could not run read-only SQLite diagnostics for {database_path}: {error}"
        ) from error


def configured_sqlite_path():
    """Resolve the configured application database without initializing it."""
    app = create_app({"AUTO_INIT_DB": False, "SEED_DEMO_DATA": False})
    with app.app_context():
        if db.engine.dialect.name != "sqlite":
            raise RuntimeError("Tenant integrity diagnostics currently support SQLite only.")
        database = db.engine.url.database
        if not database or database == ":memory:" or database.startswith("file:"):
            raise RuntimeError(
                "Diagnostics require a file-backed SQLite DATABASE_URL."
            )
        return Path(database).expanduser().resolve()


def main():
    path = configured_sqlite_path()
    print(json.dumps({"database": str(path), **audit_sqlite_database(path)}, indent=2))


if __name__ == "__main__":
    main()
