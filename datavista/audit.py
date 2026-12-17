"""Tenant-scoped records for important user and system actions."""

from flask import g

from .extensions import db
from .models import AuditLog


def record_audit(action, resource_type, resource_id=None, details=None):
    details = details or {}
    user = getattr(g, "current_user", None)
    company_id = user.company_id if user is not None else details.get("company_id")
    if company_id is None:
        raise ValueError("Audit events require a company context.")
    safe_details = dict(details or {})
    safe_details.pop("company_id", None)
    db.session.add(
        AuditLog(
            company_id=company_id,
            actor_user_id=user.id if user is not None else None,
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id) if resource_id is not None else None,
            details=safe_details or None,
        )
    )
