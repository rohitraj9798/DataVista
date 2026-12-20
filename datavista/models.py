"""SQLAlchemy models for DataVista and the Olist public dataset."""

import re
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import and_, Index, text
from sqlalchemy.orm import foreign, validates
from werkzeug.utils import secure_filename

from .database_types import UTCDateTime
from .extensions import db


_HEX_CHARACTERS_SQL = (
    "'0', '1', '2', '3', '4', '5', '6', '7', '8', '9', "
    "'a', 'b', 'c', 'd', 'e', 'f', 'A', 'B', 'C', 'D', 'E', 'F'"
)


def _hex_string_check(column_name, length):
    allowed = f"({column_name} IS NULL OR (length({column_name}) = {length} AND "
    characters = " AND ".join(
        f"substr({column_name}, {position}, 1) IN ({_HEX_CHARACTERS_SQL})"
        for position in range(1, length + 1)
    )
    return f"{allowed}{characters}))"


def _object_key_check():
    prefix = (
        "'tenants/' || CAST(company_id AS VARCHAR) "
        "|| '/temporary-uploads/'"
    )
    prefix_length = f"length({prefix})"
    characters = " AND ".join(
        "substr(object_key, "
        f"{prefix_length} + {position}, 1) IN ({_HEX_CHARACTERS_SQL})"
        for position in range(1, 33)
    )
    return (
        f"length(object_key) = {prefix_length} + 32 "
        f"AND substr(object_key, 1, {prefix_length}) = {prefix} "
        f"AND {characters}"
    )


class Company(db.Model):
    __tablename__ = "companies"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    slug = db.Column(db.String(140), nullable=False, unique=True, index=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    created_at = db.Column(
        UTCDateTime(), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    users = db.relationship("User", back_populates="company")


class TenantScopedMixin:
    company_id = db.Column(
        db.Integer, db.ForeignKey("companies.id"), nullable=False, index=True
    )


class User(db.Model):
    __tablename__ = "users"
    __table_args__ = (
        db.CheckConstraint(
            "role IN ('admin', 'business_owner', 'data_analyst', 'viewer')",
            name="ck_users_role",
        ),
        db.UniqueConstraint("company_id", "id", name="uq_users_company_id_id"),
        Index("ix_users_email", text("lower(trim(email))"), unique=True),
    )

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    email = db.Column(db.String(120), nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    company_id = db.Column(
        db.Integer, db.ForeignKey("companies.id"), nullable=False, index=True
    )
    role = db.Column(
        db.String(24),
        nullable=False,
        default="business_owner",
        server_default="business_owner",
    )
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    created_at = db.Column(
        UTCDateTime(), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    company = db.relationship("Company", back_populates="users")


class Customer(TenantScopedMixin, db.Model):
    __tablename__ = "customers"
    __table_args__ = (
        db.UniqueConstraint("company_id", "id", name="uq_customers_company_id_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    external_id = db.Column(db.String(64), unique=True, index=True)
    customer_unique_id = db.Column(db.String(64), index=True)
    region = db.Column(db.String(40), index=True)
    zip_code_prefix = db.Column(db.String(10))
    city = db.Column(db.String(100))
    state = db.Column(db.String(2))
    orders = db.relationship(
        "Order",
        back_populates="customer",
        primaryjoin=lambda: and_(
            Customer.company_id == Order.company_id,
            Customer.id == foreign(Order.customer_id),
        ),
    )


class Product(TenantScopedMixin, db.Model):
    __tablename__ = "products"
    __table_args__ = (
        db.UniqueConstraint("company_id", "id", name="uq_products_company_id_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    external_id = db.Column(db.String(64), unique=True, index=True)
    name = db.Column(db.String(120))
    category = db.Column(db.String(100), index=True)
    price = db.Column(db.Float)
    est_cost = db.Column(db.Float)
    order_items = db.relationship(
        "OrderItem",
        back_populates="product",
        primaryjoin=lambda: and_(
            Product.company_id == OrderItem.company_id,
            Product.id == foreign(OrderItem.product_id),
        ),
    )


class Seller(TenantScopedMixin, db.Model):
    __tablename__ = "sellers"
    __table_args__ = (
        db.UniqueConstraint("company_id", "id", name="uq_sellers_company_id_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    external_id = db.Column(db.String(64), unique=True, nullable=False, index=True)
    zip_code_prefix = db.Column(db.String(10))
    city = db.Column(db.String(100))
    state = db.Column(db.String(2))
    order_items = db.relationship(
        "OrderItem",
        back_populates="seller",
        primaryjoin=lambda: and_(
            Seller.company_id == OrderItem.company_id,
            Seller.id == foreign(OrderItem.seller_id),
        ),
    )


class Order(TenantScopedMixin, db.Model):
    __tablename__ = "orders"
    __table_args__ = (
        db.UniqueConstraint("company_id", "id", name="uq_orders_company_id_id"),
        db.ForeignKeyConstraint(
            ["company_id", "customer_id"],
            ["customers.company_id", "customers.id"],
            name="fk_orders_company_customer",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    external_id = db.Column(db.String(64), unique=True, index=True)
    customer_id = db.Column(db.Integer, nullable=False, index=True)
    order_date = db.Column(db.Date, index=True)
    status = db.Column(db.String(40))
    purchase_timestamp = db.Column(UTCDateTime())
    approved_at = db.Column(UTCDateTime())
    shipped_at = db.Column(UTCDateTime())
    delivered_at = db.Column(UTCDateTime())
    estimated_delivery_at = db.Column(UTCDateTime())
    customer = db.relationship(
        "Customer",
        back_populates="orders",
        primaryjoin=lambda: and_(
            Order.company_id == Customer.company_id,
            foreign(Order.customer_id) == Customer.id,
        ),
    )
    items = db.relationship(
        "OrderItem",
        back_populates="order",
        cascade="all, delete-orphan",
        primaryjoin=lambda: and_(
            Order.company_id == OrderItem.company_id,
            Order.id == foreign(OrderItem.order_id),
        ),
    )
    payments = db.relationship("Payment", back_populates="order", cascade="all, delete-orphan")
    reviews = db.relationship("Review", back_populates="order", cascade="all, delete-orphan")


class OrderItem(TenantScopedMixin, db.Model):
    __tablename__ = "order_items"
    __table_args__ = (
        db.UniqueConstraint("order_id", "item_number", name="uq_order_item_number"),
        db.ForeignKeyConstraint(
            ["company_id", "order_id"],
            ["orders.company_id", "orders.id"],
            name="fk_order_items_company_order",
        ),
        db.ForeignKeyConstraint(
            ["company_id", "product_id"],
            ["products.company_id", "products.id"],
            name="fk_order_items_company_product",
        ),
        db.ForeignKeyConstraint(
            ["company_id", "seller_id"],
            ["sellers.company_id", "sellers.id"],
            name="fk_order_items_company_seller",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, nullable=False, index=True)
    product_id = db.Column(db.Integer, index=True)
    seller_id = db.Column(db.Integer, index=True)
    item_number = db.Column(db.Integer)
    qty = db.Column(db.Integer, nullable=False, default=1)
    price = db.Column(db.Float)
    freight_value = db.Column(db.Float)
    order = db.relationship(
        "Order",
        back_populates="items",
        primaryjoin=lambda: and_(
            OrderItem.company_id == Order.company_id,
            foreign(OrderItem.order_id) == Order.id,
        ),
    )
    product = db.relationship(
        "Product",
        back_populates="order_items",
        primaryjoin=lambda: and_(
            OrderItem.company_id == Product.company_id,
            foreign(OrderItem.product_id) == Product.id,
        ),
    )
    seller = db.relationship(
        "Seller",
        back_populates="order_items",
        primaryjoin=lambda: and_(
            OrderItem.company_id == Seller.company_id,
            foreign(OrderItem.seller_id) == Seller.id,
        ),
    )


class Payment(TenantScopedMixin, db.Model):
    __tablename__ = "payments"
    __table_args__ = (
        db.UniqueConstraint("order_id", "sequence", name="uq_payment_order_sequence"),
        db.ForeignKeyConstraint(
            ["company_id", "order_id"],
            ["orders.company_id", "orders.id"],
            name="fk_payments_company_order",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, nullable=False, index=True)
    sequence = db.Column(db.Integer, nullable=False, default=1)
    payment_type = db.Column(db.String(40))
    installments = db.Column(db.Integer)
    value = db.Column(db.Float)
    order = db.relationship("Order", back_populates="payments")


class Review(TenantScopedMixin, db.Model):
    __tablename__ = "reviews"
    __table_args__ = (
        db.ForeignKeyConstraint(
            ["company_id", "order_id"],
            ["orders.company_id", "orders.id"],
            name="fk_reviews_company_order",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    external_id = db.Column(db.String(64), unique=True, index=True)
    order_id = db.Column(db.Integer, nullable=False, index=True)
    score = db.Column(db.Integer)
    title = db.Column(db.Text)
    message = db.Column(db.Text)
    created_at = db.Column(UTCDateTime())
    answered_at = db.Column(UTCDateTime())
    order = db.relationship("Order", back_populates="reviews")


class DatasetImport(TenantScopedMixin, db.Model):
    """Records data provenance; synthetic data is explicitly marked."""

    __tablename__ = "dataset_imports"
    __table_args__ = (
        db.UniqueConstraint(
            "company_id", "id", name="uq_dataset_imports_company_id_id"
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    dataset_name = db.Column(db.String(160), nullable=False)
    source_url = db.Column(db.String(500))
    original_filename = db.Column(db.String(255))
    dataset_type = db.Column(
        db.String(24), nullable=False, default="olist", server_default="olist"
    )
    status = db.Column(
        db.String(16), nullable=False, default="completed", server_default="completed"
    )
    is_synthetic = db.Column(db.Boolean, nullable=False, default=False)
    records_imported = db.Column(db.Integer, nullable=False, default=0)
    quality_score = db.Column(db.Float)
    quality_report = db.Column(db.JSON)
    error_message = db.Column(db.String(500))
    imported_at = db.Column(
        UTCDateTime(), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    sales_rows = db.relationship(
        "ImportedSale", back_populates="dataset_import", cascade="all, delete-orphan"
    )


def _new_stored_object_key(context):
    company_id = context.get_current_parameters().get("company_id")
    if company_id is None:
        raise ValueError("A company is required to generate an object key.")
    return StoredObject.new_object_key(company_id)


class StoredObject(TenantScopedMixin, db.Model):
    """Tenant-owned metadata for short-lived uploaded objects.

    The storage key identifies an object; it is not an authorization credential.
    """

    __tablename__ = "stored_objects"
    __table_args__ = (
        db.CheckConstraint(
            _object_key_check(),
            name="ck_stored_objects_object_key_format",
        ),
        db.CheckConstraint(
            "storage_provider = 'cloudflare_r2'",
            name="ck_stored_objects_storage_provider",
        ),
        db.CheckConstraint(
            "purpose = 'temporary_upload'",
            name="ck_stored_objects_purpose",
        ),
        db.CheckConstraint(
            "lifecycle_status IN "
            "('pending', 'uploaded', 'processing', 'consumed', "
            "'delete_pending', 'deleted', 'failed')",
            name="ck_stored_objects_lifecycle_status",
        ),
        db.CheckConstraint(
            "verified_size_bytes IS NULL OR verified_size_bytes >= 0",
            name="ck_stored_objects_verified_size",
        ),
        db.CheckConstraint(
            _hex_string_check("checksum_sha256", 64),
            name="ck_stored_objects_checksum_sha256_hex",
        ),
        db.CheckConstraint(
            "expires_at > created_at",
            name="ck_stored_objects_expiry_after_creation",
        ),
        db.CheckConstraint(
            "lifecycle_status NOT IN ('uploaded', 'processing', 'consumed') OR "
            "(upload_completed_at IS NOT NULL AND "
            "verified_content_type IS NOT NULL AND verified_size_bytes IS NOT NULL)",
            name="ck_stored_objects_uploaded_metadata",
        ),
        db.CheckConstraint(
            "lifecycle_status != 'consumed' OR import_completed_at IS NOT NULL",
            name="ck_stored_objects_consumed_timestamp",
        ),
        db.CheckConstraint(
            "lifecycle_status != 'deleted' OR deleted_at IS NOT NULL",
            name="ck_stored_objects_deleted_timestamp",
        ),
        db.UniqueConstraint("object_key", name="uq_stored_objects_object_key"),
        db.ForeignKeyConstraint(
            ["company_id", "dataset_import_id"],
            ["dataset_imports.company_id", "dataset_imports.id"],
            name="fk_stored_objects_company_dataset",
        ),
        db.ForeignKeyConstraint(
            ["company_id", "created_by_user_id"],
            ["users.company_id", "users.id"],
            name="fk_stored_objects_company_creator",
        ),
        db.Index(
            "ix_stored_objects_lifecycle_expires_at",
            "lifecycle_status",
            "expires_at",
        ),
        db.Index(
            "ix_stored_objects_processing_lease",
            "lifecycle_status",
            "processing_lease_expires_at",
        ),
        db.Index(
            "ix_stored_objects_cleanup_reconciliation",
            "lifecycle_status",
            "cleanup_reconciled_at",
            "deleted_at",
        ),
    )

    _LIFECYCLE_TRANSITIONS = {
        "pending": frozenset({"uploaded", "delete_pending", "failed"}),
        "uploaded": frozenset({"processing", "delete_pending", "failed"}),
        "processing": frozenset({"uploaded", "consumed", "delete_pending", "failed"}),
        "consumed": frozenset({"delete_pending"}),
        "delete_pending": frozenset({"deleted"}),
        "failed": frozenset({"delete_pending"}),
        "deleted": frozenset(),
    }

    @staticmethod
    def new_object_key(company_id):
        return f"tenants/{company_id}/temporary-uploads/{uuid4().hex}"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id", name="fk_stored_objects_company"),
        nullable=False,
        index=True,
    )
    dataset_import_id = db.Column(db.Integer, index=True)
    created_by_user_id = db.Column(db.Integer, index=True)
    object_key = db.Column(
        db.String(512), nullable=False, default=_new_stored_object_key
    )
    storage_provider = db.Column(
        db.String(32),
        nullable=False,
        default="cloudflare_r2",
        server_default="cloudflare_r2",
    )
    purpose = db.Column(
        db.String(32),
        nullable=False,
        default="temporary_upload",
        server_default="temporary_upload",
    )
    lifecycle_status = db.Column(
        db.String(24),
        nullable=False,
        default="pending",
        server_default="pending",
    )
    original_filename = db.Column(db.String(255))
    verified_content_type = db.Column(db.String(127))
    verified_size_bytes = db.Column(db.BigInteger)
    checksum_sha256 = db.Column(db.String(64))
    processing_claim_id = db.Column(db.String(36))
    processing_lease_expires_at = db.Column(UTCDateTime())
    processing_attempts = db.Column(
        db.Integer, nullable=False, default=0, server_default="0"
    )
    created_at = db.Column(
        UTCDateTime(), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    expires_at = db.Column(UTCDateTime(), nullable=False)
    upload_completed_at = db.Column(UTCDateTime())
    import_completed_at = db.Column(UTCDateTime())
    deleted_at = db.Column(UTCDateTime())
    cleanup_reconciled_at = db.Column(UTCDateTime())

    @validates("object_key")
    def _validate_object_key(self, key, value):
        if not isinstance(value, str) or len(value) > 512:
            raise ValueError("The stored object key is invalid.")
        match = re.fullmatch(
            r"tenants/([1-9][0-9]*)/temporary-uploads/([0-9a-f]{32})",
            value,
        )
        if match is None or (
            self.company_id is not None
            and int(match.group(1)) != self.company_id
        ):
            raise ValueError(
                "The stored object key must match its tenant and generated-key format."
            )
        return value

    def validate_object_key_for_tenant(self):
        if self.object_key is None:
            self.object_key = self.new_object_key(self.company_id)
        self._validate_object_key("object_key", self.object_key)

    @validates("original_filename")
    def _sanitize_original_filename(self, key, value):
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("The original filename must be text.")
        safe_name = secure_filename(value)
        if not safe_name or len(safe_name) > 255:
            raise ValueError("The original filename is invalid.")
        return safe_name

    @validates("verified_content_type")
    def _validate_verified_content_type(self, key, value):
        if value is None:
            return None
        if (
            not isinstance(value, str)
            or len(value) > 127
            or not re.fullmatch(
                r"[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+",
                value,
            )
        ):
            raise ValueError("The verified content type is invalid.")
        return value.lower()

    @validates("checksum_sha256")
    def _validate_checksum_sha256(self, key, value):
        if value is None:
            return None
        if not isinstance(value, str) or not re.fullmatch(
            r"[0-9a-fA-F]{64}", value
        ):
            raise ValueError(
                "The SHA-256 checksum must contain 64 hexadecimal characters."
            )
        return value.lower()

    @validates("processing_attempts")
    def _validate_processing_attempts(self, key, value):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("The processing attempt count must be a non-negative integer.")
        return value

    @validates("lifecycle_status")
    def _validate_lifecycle_status(self, key, value):
        if value not in self._LIFECYCLE_TRANSITIONS:
            raise ValueError("The stored object lifecycle status is invalid.")
        previous_status = self.lifecycle_status or "pending"
        if value == previous_status:
            return value
        if (
            not getattr(self, "_transition_in_progress", False)
            or value not in self._LIFECYCLE_TRANSITIONS[previous_status]
        ):
            raise ValueError(
                f"Stored object cannot transition from {previous_status} to {value}."
            )
        return value

    def transition_to(self, lifecycle_status, at=None):
        """Validate a lifecycle transition and set its corresponding timestamp."""
        current_status = self.lifecycle_status or "pending"
        if lifecycle_status not in self._LIFECYCLE_TRANSITIONS:
            raise ValueError("The stored object lifecycle status is invalid.")
        if lifecycle_status not in self._LIFECYCLE_TRANSITIONS[current_status]:
            raise ValueError(
                f"Stored object cannot transition from {current_status} "
                f"to {lifecycle_status}."
            )

        timestamp = at or datetime.now(timezone.utc)
        self._transition_in_progress = True
        try:
            self.lifecycle_status = lifecycle_status
        finally:
            self._transition_in_progress = False
        if lifecycle_status == "uploaded":
            self.upload_completed_at = timestamp
        elif lifecycle_status == "consumed":
            self.import_completed_at = timestamp
        elif lifecycle_status == "deleted":
            self.deleted_at = timestamp
        if lifecycle_status != "processing":
            self.processing_claim_id = None
            self.processing_lease_expires_at = None


class ImportedSale(TenantScopedMixin, db.Model):
    """A normalized transaction row belonging to one uploaded CSV dataset."""

    __tablename__ = "imported_sales"
    __table_args__ = (
        db.UniqueConstraint(
            "dataset_import_id", "source_row", name="uq_imported_sale_source_row"
        ),
        db.ForeignKeyConstraint(
            ["company_id", "dataset_import_id"],
            ["dataset_imports.company_id", "dataset_imports.id"],
            name="fk_imported_sales_company_dataset",
            ondelete="CASCADE",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    dataset_import_id = db.Column(db.Integer, nullable=False, index=True)
    source_row = db.Column(db.Integer, nullable=False)
    order_key = db.Column(db.String(160), nullable=False, index=True)
    customer_key = db.Column(db.String(160), index=True)
    order_date = db.Column(db.Date, nullable=False, index=True)
    product_key = db.Column(db.String(160), nullable=False, index=True)
    product_name = db.Column(db.String(255), nullable=False)
    category = db.Column(db.String(160), index=True)
    region = db.Column(db.String(100), index=True)
    city = db.Column(db.String(100))
    state = db.Column(db.String(100))
    status = db.Column(db.String(40), nullable=False, default="unknown")
    payment_type = db.Column(db.String(40), index=True)
    quantity = db.Column(db.Integer, nullable=False)
    unit_price = db.Column(db.Float, nullable=False)
    unit_cost = db.Column(db.Float)
    discount_amount = db.Column(db.Float)
    shipping_fee = db.Column(db.Float)
    revenue = db.Column(db.Float, nullable=False)
    profit = db.Column(db.Float)
    order_month = db.Column(db.String(7), nullable=False, index=True)
    order_year = db.Column(db.Integer, nullable=False, index=True)
    dataset_import = db.relationship("DatasetImport", back_populates="sales_rows")


class CompanyInvite(TenantScopedMixin, db.Model):
    __tablename__ = "company_invites"
    __table_args__ = (
        db.CheckConstraint(
            "role IN ('admin', 'business_owner', 'data_analyst', 'viewer')",
            name="ck_company_invites_role",
        ),
        db.UniqueConstraint("company_id", "email", name="uq_company_invites_company_email"),
        db.ForeignKeyConstraint(
            ["company_id", "invited_by_user_id"],
            ["users.company_id", "users.id"],
            name="fk_company_invites_company_inviter",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), nullable=False, index=True)
    role = db.Column(db.String(24), nullable=False)
    token_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    invited_by_user_id = db.Column(db.Integer, nullable=False)
    created_at = db.Column(
        UTCDateTime(), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    expires_at = db.Column(UTCDateTime(), nullable=False)
    accepted_at = db.Column(UTCDateTime())


class Subscription(TenantScopedMixin, db.Model):
    __tablename__ = "subscriptions"
    __table_args__ = (
        db.UniqueConstraint("company_id", name="uq_subscriptions_company"),
        db.CheckConstraint(
            "status IN ('trialing', 'active', 'past_due', 'canceled')",
            name="ck_subscriptions_status",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    plan = db.Column(db.String(32), nullable=False, default="free", server_default="free")
    status = db.Column(
        db.String(24), nullable=False, default="trialing", server_default="trialing"
    )
    billing_provider = db.Column(db.String(32))
    provider_customer_id = db.Column(db.String(160), unique=True)
    provider_subscription_id = db.Column(db.String(160), unique=True)
    current_period_start = db.Column(UTCDateTime())
    current_period_end = db.Column(UTCDateTime())
    trial_ends_at = db.Column(UTCDateTime())
    created_at = db.Column(
        UTCDateTime(), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    updated_at = db.Column(
        UTCDateTime(),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class AuditLog(TenantScopedMixin, db.Model):
    __tablename__ = "audit_logs"
    __table_args__ = (
        db.ForeignKeyConstraint(
            ["company_id", "actor_user_id"],
            ["users.company_id", "users.id"],
            name="fk_audit_logs_company_actor",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    actor_user_id = db.Column(db.Integer)
    action = db.Column(db.String(80), nullable=False, index=True)
    resource_type = db.Column(db.String(80), nullable=False)
    resource_id = db.Column(db.String(160))
    details = db.Column(db.JSON)
    created_at = db.Column(
        UTCDateTime(), nullable=False, default=lambda: datetime.now(timezone.utc), index=True
    )


class ScheduledReport(TenantScopedMixin, db.Model):
    __tablename__ = "scheduled_reports"
    __table_args__ = (
        db.UniqueConstraint(
            "company_id",
            "dataset_import_id",
            "cadence",
            "period_start",
            name="uq_scheduled_report_period",
        ),
        db.CheckConstraint(
            "cadence IN ('daily', 'weekly', 'monthly')",
            name="ck_scheduled_report_cadence",
        ),
        db.ForeignKeyConstraint(
            ["company_id", "dataset_import_id"],
            ["dataset_imports.company_id", "dataset_imports.id"],
            name="fk_scheduled_reports_company_dataset",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    dataset_import_id = db.Column(db.Integer, nullable=False, index=True)
    cadence = db.Column(db.String(16), nullable=False)
    period_start = db.Column(db.Date, nullable=False)
    period_end = db.Column(db.Date, nullable=False)
    report_data = db.Column(db.JSON, nullable=False)
    created_at = db.Column(
        UTCDateTime(), nullable=False, default=lambda: datetime.now(timezone.utc)
    )


class ErrorEvent(TenantScopedMixin, db.Model):
    __tablename__ = "error_events"
    __table_args__ = (
        db.ForeignKeyConstraint(
            ["company_id", "actor_user_id"],
            ["users.company_id", "users.id"],
            name="fk_error_events_company_actor",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    actor_user_id = db.Column(db.Integer)
    trace_id = db.Column(db.String(40), nullable=False, index=True)
    route = db.Column(db.String(200), nullable=False)
    error_type = db.Column(db.String(160), nullable=False)
    occurred_at = db.Column(
        UTCDateTime(), nullable=False, default=lambda: datetime.now(timezone.utc), index=True
    )


class AuthRateLimit(db.Model):
    """Temporary authentication throttle state, keyed by an opaque HMAC digest."""

    __tablename__ = "auth_rate_limits"

    key_hash = db.Column(db.String(64), primary_key=True)
    attempts = db.Column(db.Integer, nullable=False)
    window_started_at = db.Column(UTCDateTime(), nullable=False)
    blocked_until = db.Column(UTCDateTime())
    expires_at = db.Column(UTCDateTime(), nullable=False, index=True)
