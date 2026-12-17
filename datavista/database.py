"""Database creation and compatibility migrations."""

from flask import current_app, has_app_context
from sqlalchemy import MetaData, Table, insert, inspect, literal, select

from .extensions import db
from .models import (
    Company,
    Customer,
    DatasetImport,
    ImportedSale,
    Order,
    OrderItem,
    Payment,
    Product,
    Review,
    Seller,
    User,
    Subscription,
)

_LEGACY_COLUMNS = {
    "customers": {
        "external_id": "VARCHAR(64)",
        "customer_unique_id": "VARCHAR(64)",
        "zip_code_prefix": "VARCHAR(10)",
        "city": "VARCHAR(100)",
        "state": "VARCHAR(2)",
    },
    "products": {"external_id": "VARCHAR(64)"},
    "orders": {
        "external_id": "VARCHAR(64)",
        "purchase_timestamp": "DATETIME",
        "approved_at": "DATETIME",
        "shipped_at": "DATETIME",
        "delivered_at": "DATETIME",
        "estimated_delivery_at": "DATETIME",
    },
    "order_items": {
        "item_number": "INTEGER",
        "seller_id": "INTEGER",
        "freight_value": "FLOAT",
    },
    "users": {"role": "VARCHAR(24) NOT NULL DEFAULT 'business_owner'"},
    "dataset_imports": {
        "original_filename": "VARCHAR(255)",
        "dataset_type": "VARCHAR(24) NOT NULL DEFAULT 'olist'",
        "status": "VARCHAR(16) NOT NULL DEFAULT 'completed'",
        "quality_score": "FLOAT",
        "quality_report": "JSON",
        "error_message": "VARCHAR(500)",
    },
    "imported_sales": {
        "payment_type": "VARCHAR(40)",
        "city": "VARCHAR(100)",
        "state": "VARCHAR(100)",
        "discount_amount": "FLOAT",
        "shipping_fee": "FLOAT",
    },
}


def _migrate_existing_schema():
    engine = db.engine
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    with engine.begin() as connection:
        for table_name, columns in _LEGACY_COLUMNS.items():
            if table_name not in tables:
                continue
            present = {column["name"] for column in inspector.get_columns(table_name)}
            for column_name, sql_type in columns.items():
                if column_name not in present:
                    connection.exec_driver_sql(
                        f"ALTER TABLE {table_name} ADD COLUMN {column_name} {sql_type}"
                    )

        if "dataset_imports" in tables:
            connection.exec_driver_sql(
                "UPDATE dataset_imports SET dataset_type = 'synthetic' "
                "WHERE is_synthetic = 1"
            )

        if "user" in tables and "users" in tables:
            legacy_user = Table("user", MetaData(), autoload_with=connection)
            legacy_company = connection.exec_driver_sql(
                "SELECT id FROM companies WHERE slug = 'legacy-workspace'"
            ).first()
            company_count = connection.exec_driver_sql(
                "SELECT COUNT(*) FROM companies"
            ).scalar_one()
            if (
                connection.exec_driver_sql("SELECT COUNT(*) FROM users").scalar_one()
                == 0
                and legacy_company is not None
                and company_count == 1
            ):
                connection.execute(
                    insert(User.__table__).from_select(
                        ["id", "name", "email", "password_hash", "company_id"],
                        select(
                            legacy_user.c.id,
                            legacy_user.c.name,
                            legacy_user.c.email,
                            legacy_user.c.password_hash,
                            literal(legacy_company.id),
                        ),
                    )
                )

    for table in db.Model.metadata.tables.values():
        if table.name not in tables:
            continue
        columns = {column["name"] for column in inspector.get_columns(table.name)}
        for index in table.indexes:
            if all(column.name in columns for column in index.columns):
                index.create(bind=engine, checkfirst=True)


def initialize_database(seed_demo=False):
    """Create missing tables, adapt the original Phase 0 schema and seed if asked."""
    from . import models  # noqa: F401

    if db.engine.dialect.name != "sqlite":
        raise RuntimeError(
            "initialize_database() is SQLite-only. Use Alembic for PostgreSQL; "
            "no database changes were applied."
        )

    db.create_all()
    _migrate_existing_schema()
    from .schema_migrations import upgrade_tenant_schema

    upgrade_tenant_schema(db.engine)

    for table in db.Model.metadata.tables.values():
        for index in table.indexes:
            index.create(bind=db.engine, checkfirst=True)

    if has_app_context() and current_app.config.get("TESTING"):
        company = Company.query.filter_by(slug="test-workspace").first()
        if company is None:
            company = Company(name="Test Workspace", slug="test-workspace")
            db.session.add(company)
            db.session.commit()
        if not Subscription.query.filter_by(company_id=company.id).first():
            db.session.add(
                Subscription(
                    company_id=company.id,
                    plan="free",
                    status="active",
                )
            )
            db.session.commit()
        current_app.config["TEST_COMPANY_ID"] = company.id

    if Product.query.first() and not DatasetImport.query.first():
        db.session.add(
            DatasetImport(
                dataset_name="Synthetic demo dataset (Phase 0)",
                source_url="Generated locally by DataVista",
                dataset_type="synthetic",
                is_synthetic=True,
                records_imported=Product.query.count(),
                company_id=Product.query.first().company_id,
            )
        )
        db.session.commit()

    business_data_models = (
        Customer,
        Order,
        OrderItem,
        Payment,
        Product,
        Review,
        Seller,
        DatasetImport,
        ImportedSale,
    )
    if seed_demo and not any(model.query.first() for model in business_data_models):
        from .demo_data import seed_demo_data

        seed_demo_data()
