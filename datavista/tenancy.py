"""Application-level tenant scoping for every ORM query and write."""

from flask import current_app, has_app_context, has_request_context, session
from sqlalchemy import event
from sqlalchemy.orm import Session, with_loader_criteria

from .models import (
    AuditLog,
    CompanyInvite,
    ErrorEvent,
    ImportedSale,
    Order,
    OrderItem,
    Payment,
    Review,
    ScheduledReport,
    StoredObject,
    TenantScopedMixin,
    User,
)


class TenantIsolationError(PermissionError):
    """Raised when a request attempts to read or write another company's data."""


_RELATED_TENANT_RECORDS = {
    Order: (("customer", "customer_id", "customers"),),
    OrderItem: (
        ("order", "order_id", "orders"),
        ("product", "product_id", "products"),
        ("seller", "seller_id", "sellers"),
    ),
    Payment: (("order", "order_id", "orders"),),
    Review: (("order", "order_id", "orders"),),
    ImportedSale: (("dataset_import", "dataset_import_id", "dataset_imports"),),
    ScheduledReport: (("dataset_import", "dataset_import_id", "dataset_imports"),),
    StoredObject: (
        ("dataset_import", "dataset_import_id", "dataset_imports"),
        ("created_by", "created_by_user_id", "users"),
    ),
    CompanyInvite: (("invited_by", "invited_by_user_id", "users"),),
    AuditLog: (("actor", "actor_user_id", "users"),),
    ErrorEvent: (("actor", "actor_user_id", "users"),),
}


def current_company_id():
    if not has_request_context():
        return None
    value = session.get("company_id")
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _check_related_records(session_, entity, company_id):
    for relation_name, foreign_key, table_name in _RELATED_TENANT_RECORDS.get(
        type(entity), ()
    ):
        related = getattr(entity, relation_name, None)
        if related is not None and related.company_id != company_id:
            raise TenantIsolationError("Cross-company relationships are not permitted.")
        record_id = getattr(entity, foreign_key)
        if record_id is None:
            continue
        table = entity.metadata.tables[table_name]
        related_company = session_.execute(
            table.select()
            .with_only_columns(table.c.company_id)
            .where(table.c.id == record_id)
        ).scalar_one_or_none()
        if related_company is not None and related_company != company_id:
            raise TenantIsolationError("Cross-company relationships are not permitted.")


@event.listens_for(Session, "do_orm_execute")
def _scope_orm_queries(execute_state):
    if not execute_state.is_select or execute_state.is_column_load or execute_state.is_relationship_load:
        return
    company_id = current_company_id()
    if company_id is None:
        return
    execute_state.statement = execute_state.statement.options(
        with_loader_criteria(
            TenantScopedMixin,
            lambda entity: entity.company_id == company_id,
            include_aliases=True,
        ),
        with_loader_criteria(
            User,
            lambda entity: entity.company_id == company_id,
            include_aliases=True,
        ),
    )


@event.listens_for(Session, "before_flush")
def _enforce_tenant_writes(session_, flush_context, instances):
    company_id = current_company_id()
    testing_company_id = None
    if has_app_context() and current_app.config.get("TESTING"):
        testing_company_id = current_app.config.get("TEST_COMPANY_ID")

    tenant_entities = []
    for entity in session_.new.union(session_.dirty):
        if not isinstance(entity, TenantScopedMixin) and not isinstance(entity, User):
            continue
        entity_company_id = entity.company_id
        if entity_company_id is None and testing_company_id:
            entity.company_id = testing_company_id
            entity_company_id = testing_company_id
        elif entity_company_id is None and company_id is not None:
            entity.company_id = company_id
            entity_company_id = company_id

        if entity_company_id is None:
            raise TenantIsolationError("A company is required for this record.")
        if company_id is not None and entity_company_id != company_id:
            raise TenantIsolationError("Cross-company writes are not permitted.")
        if entity_company_id != entity.company_id:
            raise TenantIsolationError("Cross-company writes are not permitted.")
        if isinstance(entity, StoredObject):
            entity.validate_object_key_for_tenant()
        tenant_entities.append((entity, entity_company_id))

    for entity, entity_company_id in tenant_entities:
        _check_related_records(session_, entity, entity_company_id)
