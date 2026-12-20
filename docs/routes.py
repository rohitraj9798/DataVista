"""HTTP routes for the DataVista web application."""

import csv
import datetime as dt
import hashlib
import math
import re
import secrets
from functools import wraps

import pandas as pd
from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from datavista.analytics import (
    analytics_dashboard_data,
    csv_dataset_analysis,
    dataset_filter_options,
    dataset_sales_frame,
)
from datavista.audit import record_audit
from datavista.data_processing import (
    CSVValidationError,
    UploadTooLarge,
    prepare_upload,
    preview_payload,
)
from datavista.export_limits import (
    MAX_ANALYTICS_EXPORT_ROWS,
    MAX_EXCEL_EXPORT_ROWS,
    MAX_EXPORT_BYTES,
    MAX_PDF_SOURCE_ROWS,
    MAX_REPORT_EXPORT_ROWS,
    BoundedStringIO,
    ExportLimitExceeded,
    row_limit_message,
)
from datavista.executive_dashboard import executive_dashboard_overview
from datavista.extensions import db
from datavista.intelligence import (
    InvalidQuestionError,
    ask_business_analyst,
    business_health_score,
    smart_business_alerts,
)
from datavista.ml_analytics import (
    customer_churn_prediction,
    customer_segments,
    sales_forecast,
    what_if_scenario,
)
from datavista.rate_limiting import clear_rate_limit, consume_rate_limits
from datavista.models import (
    AuditLog,
    Company,
    CompanyInvite,
    DatasetImport,
    ErrorEvent,
    ImportedSale,
    Order,
    StoredObject,
    Subscription,
    User,
)
from datavista.object_storage import (
    ObjectNotFound,
    ObjectStorageError,
    ObjectTooLarge,
    StorageConfigurationError,
    get_object_storage,
)
from datavista.reporting import (
    REPORT_TYPES,
    build_excel_workbook,
    build_report,
    report_csv,
    report_pdf,
)
from datavista.temporary_uploads import (
    TemporaryUploadError,
    claim_upload,
    delete_pending_object,
    mark_delete_pending,
    presign_bounded_put,
    read_bounded_object,
    release_claim,
    utcnow,
    validate_upload_metadata,
)

web = Blueprint("web", __name__)
VALID_ROLES = frozenset({"admin", "business_owner", "data_analyst", "viewer"})
INVITABLE_ROLES = frozenset({"admin", "data_analyst", "viewer"})
EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def _is_api_request():
    return request.path.startswith("/api/")


def _rate_limit_headers(retry_after):
    return {"Retry-After": str(retry_after)}


def _client_address():
    return request.remote_addr or "unknown"


def _upload_limit_label():
    return f"{current_app.config['UPLOAD_MAX_FILE_BYTES'] / (1024 * 1024):.2f} MiB"


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user_id = session.get("uid")
        user = db.session.get(User, user_id) if isinstance(user_id, int) else None
        company = db.session.get(Company, user.company_id) if user else None
        if user is None or not user.is_active or company is None or not company.is_active:
            session.clear()
            if _is_api_request():
                return jsonify(error="Authentication required."), 401
            return redirect(url_for("web.login"))
        if session.get("company_id") not in {None, user.company_id}:
            session.clear()
            if _is_api_request():
                return jsonify(error="Authentication required."), 401
            return redirect(url_for("web.login"))
        session["company_id"] = user.company_id
        g.current_user = user
        return view(*args, **kwargs)

    return wrapped


def role_required(*allowed_roles):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            user = getattr(g, "current_user", None)
            if user is None or user.role not in allowed_roles:
                if _is_api_request():
                    return jsonify(error="You do not have permission to access this resource."), 403
                return render_template(
                    "error.html",
                    code=403,
                    message="You do not have permission to access this page.",
                ), 403
            return view(*args, **kwargs)

        return wrapped

    return decorator


@web.route("/")
def home():
    return render_template("landing.html")


@web.route("/health")
def health():
    try:
        db.session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        db.session.rollback()
        return jsonify(status="unavailable"), 503
    return jsonify(status="ok")


@web.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        retry_after = consume_rate_limits(
            [
                (
                    f"registration:ip:{_client_address()}",
                    current_app.config["AUTH_REGISTRATION_LIMIT"],
                    current_app.config["AUTH_REGISTRATION_WINDOW_SECONDS"],
                )
            ]
        )
        if retry_after:
            flash("Too many registration attempts. Please try again later.")
            return (
                render_template("auth.html", mode="register"),
                429,
                _rate_limit_headers(retry_after),
            )
        name = request.form.get("name", "").strip()
        company_name = request.form.get("company_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if (
            not name
            or len(name) > 80
            or not 2 <= len(company_name) <= 120
            or len(email) > 120
            or not EMAIL_PATTERN.fullmatch(email)
            or not 8 <= len(password) <= 128
        ):
            flash(
                "Enter a name, a valid email, company name, and password between 8 and 128 characters."
            )
        elif User.query.filter_by(email=email).first():
            flash("Unable to create an account with those details.")
        else:
            try:
                slug_base = re.sub(
                    r"[^a-z0-9]+", "-", company_name.casefold()
                ).strip("-")[:100] or "workspace"
                company = Company(
                    name=company_name,
                    slug=f"{slug_base}-{secrets.token_hex(4)}",
                )
                db.session.add(company)
                db.session.flush()
                owner = User(
                    name=name,
                    email=email,
                    company_id=company.id,
                    role="business_owner",
                    password_hash=generate_password_hash(password, method="scrypt"),
                )
                db.session.add(
                    owner
                )
                db.session.add(
                    Subscription(
                        company_id=company.id,
                        plan="free",
                        status="trialing",
                    )
                )
                record_audit(
                    "company.registered",
                    "company",
                    company.id,
                    details={"company_id": company.id, "owner_email": email},
                )
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                flash("Unable to create an account with those details.")
            else:
                flash("Account created. Sign in to continue.")
                return redirect(url_for("web.login"))
    return render_template("auth.html", mode="register")


@web.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        session.pop("uid", None)
        session.pop("company_id", None)
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        client_address = _client_address()
        account_ip_key = f"login:account-ip:{email[:254]}:{client_address}"
        retry_after = consume_rate_limits(
            [
                (
                    account_ip_key,
                    current_app.config["AUTH_LOGIN_ACCOUNT_IP_LIMIT"],
                    current_app.config["AUTH_LOGIN_WINDOW_SECONDS"],
                ),
                (
                    f"login:ip:{client_address}",
                    current_app.config["AUTH_LOGIN_IP_LIMIT"],
                    current_app.config["AUTH_LOGIN_WINDOW_SECONDS"],
                ),
            ]
        )
        if retry_after:
            flash("Too many sign-in attempts. Please try again later.")
            return (
                render_template("auth.html", mode="login"),
                429,
                _rate_limit_headers(retry_after),
            )
        user = User.query.filter_by(email=email).first()
        company = db.session.get(Company, user.company_id) if user else None
        if user and user.is_active and company and company.is_active and check_password_hash(
            user.password_hash, password
        ):
            clear_rate_limit(account_ip_key)
            record_audit(
                "auth.login",
                "user",
                user.id,
                details={"company_id": user.company_id},
            )
            db.session.commit()
            session.clear()
            session["uid"] = user.id
            session["company_id"] = user.company_id
            session.permanent = True
            return redirect(url_for("web.dashboard"))
        flash("Email or password is incorrect.")
    return render_template("auth.html", mode="login")


@web.post("/logout")
@login_required
def logout():
    record_audit("auth.logout", "user", g.current_user.id)
    db.session.commit()
    session.clear()
    return redirect(url_for("web.login"))


@web.route("/dashboard")
@login_required
def dashboard():
    completed_datasets = DatasetImport.query.filter_by(status="completed")
    source = (
        completed_datasets.filter_by(is_synthetic=False)
        .order_by(DatasetImport.imported_at.desc())
        .first()
    )
    if source is None:
        source = (
            completed_datasets.filter_by(is_synthetic=True)
            .order_by(DatasetImport.imported_at.desc())
            .first()
        )
    dataset_available = bool(source and not source.is_synthetic)
    if source and source.dataset_type == "csv":
        date_start, date_end = db.session.query(
            func.min(ImportedSale.order_date), func.max(ImportedSale.order_date)
        ).filter(ImportedSale.dataset_import_id == source.id).one()
    else:
        date_start, date_end = db.session.query(
            func.min(Order.order_date), func.max(Order.order_date)
        ).one()
    return render_template(
        "dashboard.html",
        name=g.current_user.name,
        role=g.current_user.role,
        data_source=source,
        dataset_id=source.id if dataset_available else "",
        dataset_type=source.dataset_type if source else "",
        date_start=date_start.isoformat() if dataset_available and date_start else "",
        date_end=date_end.isoformat() if dataset_available and date_end else "",
        dataset_available=dataset_available,
    )


@web.get("/api/me")
@login_required
def current_user():
    return jsonify(
        user={
            "id": g.current_user.id,
            "name": g.current_user.name,
            "email": g.current_user.email,
            "role": g.current_user.role,
        }
    )


@web.get("/api/admin/users")
@login_required
@role_required("admin")
def admin_users():
    users = User.query.order_by(User.id).all()
    return jsonify(
        users=[
            {"id": user.id, "name": user.name, "email": user.email, "role": user.role}
            for user in users
        ]
    )


@web.get("/operations")
@login_required
@role_required("admin")
def operations_page():
    return render_template("operations.html")


@web.get("/api/admin/operations")
@login_required
@role_required("admin")
def operations_status():
    try:
        db.session.execute(text("SELECT 1"))
        database_status = "ok"
    except SQLAlchemyError:
        db.session.rollback()
        database_status = "unavailable"
    recent_errors = (
        ErrorEvent.query.order_by(ErrorEvent.occurred_at.desc()).limit(20).all()
    )
    return jsonify(
        status="ok" if database_status == "ok" else "degraded",
        database=database_status,
        error_count=ErrorEvent.query.count(),
        audit_event_count=AuditLog.query.count(),
        recent_errors=[
            {
                "trace_id": item.trace_id,
                "route": item.route,
                "error_type": item.error_type,
                "occurred_at": item.occurred_at.isoformat(),
            }
            for item in recent_errors
        ],
    ), (200 if database_status == "ok" else 503)


@web.get("/api/admin/audit")
@login_required
@role_required("admin")
def audit_events():
    limit = request.args.get("limit", default=50, type=int)
    if limit is None or not 1 <= limit <= 100:
        return jsonify(error="limit must be between 1 and 100."), 400
    events = (
        AuditLog.query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(limit)
        .all()
    )
    return jsonify(
        events=[
            {
                "id": item.id,
                "actor_user_id": item.actor_user_id,
                "action": item.action,
                "resource_type": item.resource_type,
                "resource_id": item.resource_id,
                "created_at": item.created_at.isoformat(),
            }
            for item in events
        ]
    )


@web.patch("/api/admin/users/<int:user_id>/role")
@login_required
@role_required("admin")
def change_user_role(user_id):
    payload = request.get_json()
    if not isinstance(payload, dict) or payload.get("role") not in VALID_ROLES:
        return jsonify(error="Role must be admin, business_owner, data_analyst, or viewer."), 400

    user = db.session.get(User, user_id)
    if user is None:
        return jsonify(error="User not found."), 404
    requested_role = payload["role"]
    if (
        user.role == "admin"
        and requested_role != "admin"
        and User.query.filter_by(company_id=g.current_user.company_id, role="admin").count() == 1
    ):
        return jsonify(error="A company must retain at least one administrator."), 409

    previous_role = user.role
    user.role = requested_role
    record_audit(
        "company.user_role.changed",
        "user",
        user.id,
        details={"from_role": previous_role, "to_role": requested_role},
    )
    db.session.commit()
    return jsonify(user={"id": user.id, "email": user.email, "role": user.role})


@web.get("/api/company")
@login_required
def company_details():
    from datavista.billing import PLAN_LIMITS, company_usage

    subscription = Subscription.query.filter_by(
        company_id=g.current_user.company_id
    ).first()
    return jsonify(
        company={
            "id": g.current_user.company.id,
            "name": g.current_user.company.name,
            "slug": g.current_user.company.slug,
        },
        subscription=(
            {
                "plan": subscription.plan,
                "status": subscription.status,
                "limits": PLAN_LIMITS.get(subscription.plan),
                "usage": company_usage(g.current_user.company_id),
                "billing_provider": subscription.billing_provider,
                "period_end": (
                    subscription.current_period_end.isoformat()
                    if subscription.current_period_end
                    else None
                ),
            }
            if subscription
            else None
        ),
    )


@web.post("/api/company/invites")
@login_required
@role_required("admin", "business_owner")
def create_company_invite():
    client_address = _client_address()
    retry_after = consume_rate_limits(
        [
            (
                f"invitation-create:company:{g.current_user.company_id}:user:{g.current_user.id}",
                current_app.config["AUTH_INVITATION_CREATE_LIMIT"],
                current_app.config["AUTH_INVITATION_WINDOW_SECONDS"],
            ),
            (
                f"invitation-create:ip:{client_address}",
                current_app.config["AUTH_INVITATION_IP_LIMIT"],
                current_app.config["AUTH_INVITATION_WINDOW_SECONDS"],
            ),
        ]
    )
    if retry_after:
        return (
            jsonify(error="Too many invitation requests. Please try again later."),
            429,
            _rate_limit_headers(retry_after),
        )
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Send a JSON object with email and role."), 400
    email = payload.get("email")
    role = payload.get("role")
    if (
        not isinstance(email, str)
        or len(email.strip()) > 120
        or not EMAIL_PATTERN.fullmatch(email.strip().lower())
    ):
        return jsonify(error="Enter a valid email address."), 400
    if not isinstance(role, str) or role not in INVITABLE_ROLES:
        return jsonify(error="Choose admin, data_analyst, or viewer for the invitation."), 400
    email = email.strip().lower()
    existing_user = db.session.connection().execute(
        User.__table__.select()
        .with_only_columns(User.id)
        .where(User.email == email)
    ).first()
    if existing_user:
        return jsonify(error="This email already has a DataVista account."), 409

    token = secrets.token_urlsafe(32)
    invite = CompanyInvite(
        company_id=g.current_user.company_id,
        email=email,
        role=role,
        token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
        invited_by_user_id=g.current_user.id,
        expires_at=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
        + dt.timedelta(days=7),
    )
    db.session.add(invite)
    record_audit(
        "company.invite.created",
        "company_invite",
        details={"email": email, "role": role},
    )
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify(error="A pending invitation already exists for this email."), 409
    return jsonify(
        invite_id=invite.id,
        email=invite.email,
        role=invite.role,
        expires_at=invite.expires_at.isoformat(),
        invite_token=token,
        delivery="Share this one-time token with the invited user.",
    ), 201


@web.post("/api/company/invites/accept")
def accept_company_invite():
    retry_after = consume_rate_limits(
        [
            (
                f"invitation-accept:ip:{_client_address()}",
                current_app.config["AUTH_INVITATION_ACCEPT_LIMIT"],
                current_app.config["AUTH_INVITATION_WINDOW_SECONDS"],
            )
        ]
    )
    if retry_after:
        return (
            jsonify(error="Too many invitation requests. Please try again later."),
            429,
            _rate_limit_headers(retry_after),
        )
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Send the invitation token, name, email, and password."), 400
    token = payload.get("token")
    name = payload.get("name")
    email = payload.get("email")
    password = payload.get("password")
    if not isinstance(token, str) or not 20 <= len(token) <= 128:
        return jsonify(error="The invitation token is invalid or expired."), 400
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
        return jsonify(error="Enter a name between 1 and 80 characters."), 400
    if not isinstance(email, str) or not EMAIL_PATTERN.fullmatch(email.strip().lower()):
        return jsonify(error="Enter a valid email address."), 400
    email = email.strip().lower()
    if not isinstance(password, str) or not 8 <= len(password) <= 128:
        return jsonify(error="Password must contain 8 to 128 characters."), 400

    session.pop("company_id", None)
    session.pop("uid", None)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    invite = CompanyInvite.query.filter_by(token_hash=token_hash).first()
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    if (
        invite is None
        or invite.accepted_at is not None
        or invite.expires_at <= now
        or invite.email != email
    ):
        return jsonify(error="The invitation token is invalid or expired."), 400

    user = User(
        name=name.strip(),
        email=email,
        password_hash=generate_password_hash(password, method="scrypt"),
        company_id=invite.company_id,
        role=invite.role,
    )
    invite.accepted_at = now
    db.session.add(user)
    record_audit(
        "company.invite.accepted",
        "user",
        details={"company_id": invite.company_id, "email": email, "role": invite.role},
    )
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify(error="Unable to accept this invitation."), 409
    return jsonify(user={"id": user.id, "email": user.email, "role": user.role}), 201


def _read_tabular_upload():
    upload = request.files.get("file")
    if upload is None:
        raise CSVValidationError("Choose a CSV or .xlsx file to upload.")
    filename = secure_filename(upload.filename or "")
    if not filename:
        raise CSVValidationError("Choose a CSV file with a valid filename.")
    limit = current_app.config["UPLOAD_MAX_FILE_BYTES"]
    content = upload.stream.read(limit + 1)
    if len(content) > limit:
        raise UploadTooLarge(
            f"Choose a smaller file (maximum {_upload_limit_label()})."
        )
    return filename, content


def _record_failed_upload(filename, message):
    db.session.rollback()
    db.session.add(
        DatasetImport(
            dataset_name=f"CSV upload: {filename or 'rejected file'}"[:160],
            original_filename=filename or None,
            dataset_type="csv",
            status="failed",
            is_synthetic=False,
            records_imported=0,
            error_message=message[:500],
        )
    )
    record_audit(
        "dataset.import.failed",
        "dataset_import",
        details={"filename": filename or "rejected file", "reason": message[:120]},
    )
    db.session.commit()


def _optional_text(value):
    if pd.isna(value):
        return None
    value = str(value).strip()
    return value or None


def _create_dataset_records(prepared, filename, company_id):
    dataset = DatasetImport(
        company_id=company_id,
        dataset_name=f"CSV upload: {filename}"[:160],
        original_filename=filename,
        dataset_type="csv",
        status="completed",
        is_synthetic=False,
        records_imported=len(prepared.frame),
        quality_score=prepared.quality_score,
        quality_report=prepared.quality_report,
    )
    db.session.add(dataset)
    db.session.flush()
    rows = []
    for row in prepared.frame.itertuples(index=False):
        optional_number = lambda value: None if pd.isna(value) else float(value)
        rows.append(
            {
                "company_id": company_id,
                "dataset_import_id": dataset.id,
                "source_row": int(row.source_row),
                "order_key": str(row.order_id),
                "customer_key": _optional_text(row.customer_id),
                "order_date": row.order_date,
                "product_key": str(row.product_key),
                "product_name": str(row.product_name),
                "category": _optional_text(row.category),
                "region": _optional_text(row.region),
                "city": _optional_text(row.city),
                "state": _optional_text(row.state),
                "status": str(row.status),
                "payment_type": _optional_text(row.payment_type),
                "quantity": int(row.quantity),
                "unit_price": float(row.unit_price),
                "unit_cost": optional_number(row.unit_cost),
                "discount_amount": optional_number(row.discount_amount),
                "shipping_fee": optional_number(row.shipping_fee),
                "revenue": float(row.revenue),
                "profit": optional_number(row.profit),
                "order_month": str(row.order_month),
                "order_year": int(row.order_year),
            }
        )
    db.session.execute(ImportedSale.__table__.insert(), rows)
    record_audit(
        "dataset.import.completed",
        "dataset_import",
        dataset.id,
        details={
            "filename": filename,
            "records_imported": dataset.records_imported,
            "quality_score": dataset.quality_score,
        },
    )
    return dataset


@web.get("/data-import")
@login_required
def data_import():
    imports = DatasetImport.query.order_by(DatasetImport.imported_at.desc()).limit(20)
    return render_template(
        "data_import.html",
        imports=imports,
        upload_max_bytes=current_app.config["UPLOAD_MAX_FILE_BYTES"],
        upload_max_size=_upload_limit_label(),
    )


@web.get("/insights")
@login_required
def analytics_page():
    datasets = (
        DatasetImport.query.filter_by(dataset_type="csv", status="completed")
        .order_by(DatasetImport.imported_at.desc())
        .all()
    )
    requested_id = request.args.get("dataset_id", type=int)
    selected = next(
        (dataset for dataset in datasets if dataset.id == requested_id),
        datasets[0] if datasets else None,
    )
    analysis = csv_dataset_analysis(selected.id) if selected else None
    return render_template(
        "analytics.html",
        datasets=datasets,
        selected_dataset=selected,
        analysis=analysis,
    )


_ANALYTICS_SECTIONS = (
    {"slug": "overview", "label": "Executive Overview", "icon": "layout-dashboard"},
    {"slug": "sales", "label": "Sales Intelligence", "icon": "chart-no-axes-combined"},
    {"slug": "customers", "label": "Customer Intelligence", "icon": "users-round"},
    {"slug": "products", "label": "Product Intelligence", "icon": "package"},
    {"slug": "profit", "label": "Profit Analytics", "icon": "badge-dollar-sign"},
    {"slug": "geography", "label": "Geographic Intelligence", "icon": "map-pinned"},
)


@web.get("/analytics", defaults={"section": "overview"})
@web.get("/analytics/<section>")
@login_required
def interactive_analytics(section):
    section_info = next(
        (item for item in _ANALYTICS_SECTIONS if item["slug"] == section), None
    )
    if section_info is None:
        abort(404)

    datasets = (
        DatasetImport.query.filter_by(status="completed", is_synthetic=False)
        .order_by(DatasetImport.imported_at.desc())
        .all()
    )
    requested_id = request.args.get("dataset_id", type=int)
    selected = next(
        (dataset for dataset in datasets if dataset.id == requested_id),
        datasets[0] if datasets else None,
    )
    if selected and selected.dataset_type == "csv":
        date_start, date_end = db.session.query(
            func.min(ImportedSale.order_date), func.max(ImportedSale.order_date)
        ).filter(ImportedSale.dataset_import_id == selected.id).one()
    elif selected:
        date_start, date_end = db.session.query(
            func.min(Order.order_date), func.max(Order.order_date)
        ).one()
    else:
        date_start, date_end = None, None
    options = dataset_filter_options(selected.id) if selected else None
    categories = (options or {}).get("categories", [])
    regions = (options or {}).get("regions", [])
    payment_types = (options or {}).get("payment_types", [])
    requested_start = request.args.get("start") or ""
    requested_end = request.args.get("end") or ""
    return render_template(
        "analytics_dashboard.html",
        sections=_ANALYTICS_SECTIONS,
        section=section_info,
        datasets=datasets,
        selected_dataset=selected,
        dataset_id=selected.id if selected else "",
        date_start=requested_start or (date_start.isoformat() if date_start else ""),
        date_end=requested_end or (date_end.isoformat() if date_end else ""),
        selected_category=(
            request.args.get("category", "")
            if request.args.get("category", "") in categories
            else ""
        ),
        selected_region=(
            request.args.get("region", "")
            if request.args.get("region", "") in regions
            else ""
        ),
        selected_payment_type=(
            request.args.get("payment_type", "")
            if request.args.get("payment_type", "") in payment_types
            else ""
        ),
        filter_options=options or {
            "categories": [],
            "regions": [],
            "payment_types": [],
        },
    )


@web.get("/reports")
@login_required
def reports_page():
    datasets = (
        DatasetImport.query.filter_by(status="completed", is_synthetic=False)
        .order_by(DatasetImport.imported_at.desc())
        .all()
    )
    requested_id = request.args.get("dataset_id", type=int)
    selected = next(
        (dataset for dataset in datasets if dataset.id == requested_id),
        datasets[0] if datasets else None,
    )
    return render_template(
        "reports.html",
        datasets=datasets,
        selected_dataset=selected,
        report_types=REPORT_TYPES,
        selected_report=request.args.get("report_type", "summary"),
    )


def _report_request_values():
    dataset_id = request.args.get("dataset_id", type=int)
    if dataset_id is None:
        return None, ("A valid dataset_id is required.", 400)
    report_type = request.args.get("report_type", "summary").strip().lower()
    if report_type not in REPORT_TYPES:
        return None, ("Unsupported report type.", 400)

    parsed = {}
    for key in ("start", "end"):
        raw_value = request.args.get(key, "").strip()
        try:
            parsed[key] = dt.date.fromisoformat(raw_value) if raw_value else None
        except ValueError:
            return None, ("Dates must use YYYY-MM-DD format.", 400)
    if parsed["start"] and parsed["end"] and parsed["start"] > parsed["end"]:
        return None, ("Start date must not be after end date.", 400)

    integers = {}
    for key in ("year", "month"):
        raw_value = request.args.get(key, "").strip()
        try:
            integers[key] = int(raw_value) if raw_value else None
        except ValueError:
            return None, (f"{key.title()} must be a whole number.", 400)
    if integers["year"] is not None and not 1900 <= integers["year"] <= 2100:
        return None, ("Year must be between 1900 and 2100.", 400)
    if integers["month"] is not None and not 1 <= integers["month"] <= 12:
        return None, ("Month must be between 1 and 12.", 400)

    return {
        "dataset_id": dataset_id,
        "report_type": report_type,
        "start": parsed["start"],
        "end": parsed["end"],
        "year": integers["year"],
        "month": integers["month"],
    }, None


def _requested_report(row_limit=100, source_row_limit=None):
    values, error = _report_request_values()
    if error:
        return None, error
    dataset = db.session.get(DatasetImport, values["dataset_id"])
    if dataset is None or dataset.status != "completed" or dataset.is_synthetic:
        return None, ("Completed dataset not found.", 404)
    try:
        report = build_report(
            **values,
            row_limit=row_limit,
            source_row_limit=source_row_limit,
        )
    except ExportLimitExceeded as error:
        return None, (str(error), 413)
    except ValueError as error:
        return None, (str(error), 400)
    if report is None:
        return None, ("Completed dataset not found.", 404)
    return report, None


@web.get("/api/reports/data")
@login_required
def reports_data():
    report, error = _requested_report(
        source_row_limit=MAX_REPORT_EXPORT_ROWS,
    )
    if error:
        return jsonify(error=error[0]), error[1]
    return jsonify(report)


@web.get("/api/reports/export.csv")
@login_required
def export_report_csv():
    report, error = _requested_report(
        row_limit=None,
        source_row_limit=MAX_REPORT_EXPORT_ROWS,
    )
    if error:
        return jsonify(error=error[0]), error[1]
    try:
        content = report_csv(report, max_bytes=MAX_EXPORT_BYTES)
    except ExportLimitExceeded as error:
        return jsonify(error=str(error)), 413
    record_audit(
        "report.exported",
        "report",
        details={
            "format": "csv",
            "report_type": report["report_type"],
            "dataset": report["dataset"],
        },
    )
    db.session.commit()
    filename = f"datavista-{report['report_type']}-{report['period']['start'] or 'empty'}.csv"
    return Response(
        content,
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@web.get("/api/reports/export.pdf")
@login_required
def export_report_pdf():
    report, error = _requested_report(
        row_limit=40,
        source_row_limit=MAX_PDF_SOURCE_ROWS,
    )
    if error:
        return jsonify(error=error[0]), error[1]
    try:
        content = report_pdf(report, max_output_bytes=MAX_EXPORT_BYTES)
    except ExportLimitExceeded as error:
        return jsonify(error=str(error)), 413
    record_audit(
        "report.exported",
        "report",
        details={
            "format": "pdf",
            "report_type": report["report_type"],
            "dataset": report["dataset"],
        },
    )
    db.session.commit()
    filename = f"datavista-{report['report_type']}-{report['period']['start'] or 'empty'}.pdf"
    return Response(
        content,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@web.get("/api/reports/export.xlsx")
@login_required
def export_report_excel():
    values, error = _report_request_values()
    if error:
        return jsonify(error=error[0]), error[1]
    dataset = db.session.get(DatasetImport, values["dataset_id"])
    if dataset is None or dataset.status != "completed" or dataset.is_synthetic:
        return jsonify(error="Completed dataset not found."), 404
    try:
        content = build_excel_workbook(
            values["dataset_id"],
            report_type=values["report_type"],
            start=values["start"],
            end=values["end"],
            year=values["year"],
            month=values["month"],
            source_row_limit=MAX_EXCEL_EXPORT_ROWS,
            max_output_bytes=MAX_EXPORT_BYTES,
        )
    except ExportLimitExceeded as error:
        return jsonify(error=str(error)), 413
    except ValueError as error:
        return jsonify(error=str(error)), 400
    if content is None:
        return jsonify(error="Completed dataset not found."), 404
    record_audit(
        "report.exported",
        "report",
        details={
            "format": "xlsx",
            "report_type": values["report_type"],
            "dataset": dataset.dataset_name,
        },
    )
    db.session.commit()
    filename = (
        f"datavista-{values['report_type']}-"
        f"{values['start'].isoformat() if values['start'] else 'all'}."
        "xlsx"
    )
    return Response(
        content,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@web.get("/intelligence")
@login_required
def intelligence_page():
    datasets = (
        DatasetImport.query.filter_by(status="completed", is_synthetic=False)
        .order_by(DatasetImport.imported_at.desc())
        .all()
    )
    requested_id = request.args.get("dataset_id", type=int)
    selected = next(
        (dataset for dataset in datasets if dataset.id == requested_id),
        datasets[0] if datasets else None,
    )
    return render_template(
        "intelligence.html",
        datasets=datasets,
        selected_dataset=selected,
    )


@web.get("/machine-learning")
@login_required
def machine_learning_page():
    datasets = (
        DatasetImport.query.filter_by(status="completed", is_synthetic=False)
        .order_by(DatasetImport.imported_at.desc())
        .all()
    )
    requested_id = request.args.get("dataset_id", type=int)
    selected = next(
        (dataset for dataset in datasets if dataset.id == requested_id),
        datasets[0] if datasets else None,
    )
    return render_template(
        "machine_learning.html",
        datasets=datasets,
        selected_dataset=selected,
    )


@web.get("/api/ml/forecast")
@login_required
def machine_learning_forecast():
    dataset, error = _intelligence_dataset(request.args.get("dataset_id", type=int))
    if error:
        return error
    horizon = request.args.get("horizon", "90")
    granularity = request.args.get("granularity", "daily")
    if horizon not in {"7", "30", "90"}:
        return jsonify(error="horizon must be 7, 30, or 90 days."), 400
    if granularity not in {"daily", "weekly", "monthly"}:
        return jsonify(error="granularity must be daily, weekly, or monthly."), 400
    result = sales_forecast(
        dataset.id,
        horizon_days=int(horizon),
        granularity=granularity,
    )
    if result is None:
        return jsonify(error="Completed dataset not found."), 404
    return jsonify(result)


@web.get("/api/ml/segments")
@login_required
def machine_learning_segments():
    dataset, error = _intelligence_dataset(request.args.get("dataset_id", type=int))
    if error:
        return error
    result = customer_segments(dataset.id)
    if result is None:
        return jsonify(error="Completed dataset not found."), 404
    return jsonify(result)


@web.get("/api/ml/churn")
@login_required
def machine_learning_churn():
    dataset, error = _intelligence_dataset(request.args.get("dataset_id", type=int))
    if error:
        return error
    result = customer_churn_prediction(dataset.id)
    if result is None:
        return jsonify(error="Completed dataset not found."), 404
    return jsonify(result)


@web.post("/api/ml/simulate")
@login_required
def machine_learning_simulate():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Send a JSON object with the dataset and scenario inputs."), 400
    dataset_id = payload.get("dataset_id")
    if isinstance(dataset_id, bool) or not isinstance(dataset_id, int) or dataset_id < 1:
        return jsonify(error="A valid dataset_id is required."), 400
    values = {}
    limits = {
        "growth_percent": (-50.0, 100.0),
        "discount_percent": (0.0, 50.0),
        "marketing_budget": (0.0, 1_000_000_000.0),
    }
    for key, (minimum, maximum) in limits.items():
        value = payload.get(key)
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not minimum <= value <= maximum
            or not math.isfinite(value)
        ):
            return jsonify(
                error=f"{key} must be a finite number between {minimum:g} and {maximum:g}."
            ), 400
        values[key] = float(value)
    dataset, error = _intelligence_dataset(dataset_id)
    if error:
        return error
    result = what_if_scenario(
        dataset.id,
        growth_percent=values["growth_percent"],
        discount_percent=values["discount_percent"],
        marketing_budget=values["marketing_budget"],
    )
    if result is None:
        return jsonify(error="Completed dataset not found."), 404
    return jsonify(result)


def _intelligence_dataset(dataset_id):
    if dataset_id is None:
        return None, (jsonify(error="A valid dataset_id is required."), 400)
    dataset = db.session.get(DatasetImport, dataset_id)
    if dataset is None or dataset.status != "completed" or dataset.is_synthetic:
        return None, (jsonify(error="Completed dataset not found."), 404)
    return dataset, None


@web.get("/api/intelligence/health")
@login_required
def intelligence_health():
    dataset_id = request.args.get("dataset_id", type=int)
    dataset, error = _intelligence_dataset(dataset_id)
    if error:
        return error
    result = business_health_score(dataset.id)
    if result is None:
        return jsonify(error="Completed dataset not found."), 404
    return jsonify(result)


@web.get("/api/intelligence/alerts")
@login_required
def intelligence_alerts():
    dataset_id = request.args.get("dataset_id", type=int)
    dataset, error = _intelligence_dataset(dataset_id)
    if error:
        return error
    result = smart_business_alerts(dataset.id)
    if result is None:
        return jsonify(error="Completed dataset not found."), 404
    return jsonify(result)


@web.post("/api/intelligence/ask")
@login_required
def intelligence_ask():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Send a JSON object with dataset_id and question."), 400
    dataset_id = payload.get("dataset_id")
    question = payload.get("question")
    if isinstance(dataset_id, bool) or not isinstance(dataset_id, int) or dataset_id < 1:
        return jsonify(error="A valid dataset_id is required."), 400
    if not isinstance(question, str) or not question.strip() or len(question) > 500:
        return jsonify(error="Question must contain 1 to 500 characters."), 400
    dataset, error = _intelligence_dataset(dataset_id)
    if error:
        return error
    try:
        result = ask_business_analyst(dataset.id, question.strip())
    except InvalidQuestionError as error:
        return jsonify(error=str(error)), 400
    if result is None:
        return jsonify(error="Completed dataset not found."), 404
    return jsonify(result)


def _dashboard_api_filters():
    dataset_id = request.args.get("dataset_id", type=int)
    if dataset_id is None:
        return None, None, ("A valid dataset_id is required.", 400)
    dataset = db.session.get(DatasetImport, dataset_id)
    if dataset is None or dataset.status != "completed" or dataset.is_synthetic:
        return None, None, ("Completed dataset not found.", 404)

    values = {}
    for key in ("start", "end"):
        raw_value = request.args.get(key, "").strip()
        try:
            values[key] = dt.date.fromisoformat(raw_value) if raw_value else None
        except ValueError:
            return None, None, ("Dates must use YYYY-MM-DD format.", 400)
    if values["start"] and values["end"] and values["start"] > values["end"]:
        return None, None, ("Start date must not be after end date.", 400)

    filters = {
        **values,
        "category": request.args.get("category", "").strip() or None,
        "region": request.args.get("region", "").strip() or None,
        "payment_type": request.args.get("payment_type", "").strip() or None,
    }
    if any(len(filters[key] or "") > 160 for key in ("category", "region", "payment_type")):
        return None, None, ("A filter value is too long.", 400)
    return dataset_id, filters, None


@web.get("/api/analytics/data")
@login_required
def analytics_data():
    dataset_id, filters, error = _dashboard_api_filters()
    if error:
        return jsonify(error=error[0]), error[1]
    data = analytics_dashboard_data(dataset_id, filters)
    if data is None:
        return jsonify(error="Completed dataset not found."), 404
    return jsonify(data)


@web.get("/api/analytics/export.csv")
@login_required
def export_analytics_csv():
    dataset_id, filters, error = _dashboard_api_filters()
    if error:
        return jsonify(error=error[0]), error[1]
    try:
        frame = dataset_sales_frame(
            dataset_id,
            start=filters["start"],
            end=filters["end"],
            category=filters["category"],
            region=filters["region"],
            payment_type=filters["payment_type"],
            max_rows=MAX_ANALYTICS_EXPORT_ROWS,
        )
        if frame is None:
            return jsonify(error="Completed dataset not found."), 404
        if len(frame) > MAX_ANALYTICS_EXPORT_ROWS:
            raise ExportLimitExceeded(
                row_limit_message("CSV", MAX_ANALYTICS_EXPORT_ROWS)
            )
        output = BoundedStringIO(MAX_EXPORT_BYTES)
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(frame.columns)
        for row in frame.itertuples(index=False, name=None):
            safe_row = []
            for value in row:
                if pd.isna(value):
                    safe_row.append("")
                elif isinstance(value, str) and value.startswith(
                    ("=", "+", "-", "@", "\t", "\r")
                ):
                    safe_row.append("'" + value)
                else:
                    safe_row.append(value)
            writer.writerow(safe_row)
        content = output.getvalue()
    except ExportLimitExceeded as error:
        return jsonify(error=str(error)), 413
    record_audit(
        "analytics.exported",
        "dataset",
        dataset_id,
        details={"format": "csv", "rows": len(frame)},
    )
    db.session.commit()
    return Response(
        content,
        mimetype="text/csv",
        headers={"Content-Disposition": 'attachment; filename="datavista-analytics.csv"'},
    )


@web.post("/api/datasets/preview")
@login_required
@role_required("admin", "business_owner", "data_analyst")
def preview_dataset():
    if current_app.config["TEMP_UPLOADS_REQUIRED"]:
        return jsonify(error="Use the temporary upload workflow for file imports."), 410
    filename = secure_filename(request.files.get("file").filename or "") if request.files.get("file") else ""
    try:
        filename, content = _read_tabular_upload()
        prepared = prepare_upload(content, filename)
    except UploadTooLarge as error:
        return jsonify(error=str(error)), 413
    except CSVValidationError as error:
        return jsonify(error=str(error)), 400
    return jsonify(preview_payload(prepared))


@web.post("/api/datasets/import")
@login_required
@role_required("admin", "business_owner", "data_analyst")
def import_dataset():
    if current_app.config["TEMP_UPLOADS_REQUIRED"]:
        return jsonify(error="Use the temporary upload workflow for file imports."), 410
    upload = request.files.get("file")
    filename = secure_filename(upload.filename or "") if upload else ""
    try:
        filename, content = _read_tabular_upload()
        prepared = prepare_upload(content, filename)
    except UploadTooLarge as error:
        _record_failed_upload(filename, str(error))
        return jsonify(error=str(error)), 413
    except CSVValidationError as error:
        _record_failed_upload(filename, str(error))
        return jsonify(error=str(error)), 400
    from datavista.billing import import_limit_error

    limit_error = import_limit_error(g.current_user.company_id, len(prepared.frame))
    if limit_error:
        return jsonify(error=limit_error), 402

    try:
        dataset = _create_dataset_records(
            prepared, filename, g.current_user.company_id
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        _record_failed_upload(
            filename, "The database rejected the import. No transaction rows were saved."
        )
        return jsonify(error="The database rejected the import. No transaction rows were saved."), 500

    return jsonify(
        import_id=dataset.id,
        status=dataset.status,
        records_imported=dataset.records_imported,
        quality_score=dataset.quality_score,
        quality_report=dataset.quality_report,
    ), 201


def _upload_json_id(payload):
    if not isinstance(payload, dict) or set(payload) != {"upload_id"}:
        raise TemporaryUploadError(
            "Send only the temporary upload record ID.", 400, "invalid_upload_request"
        )
    upload_id = payload.get("upload_id")
    if not isinstance(upload_id, str) or not re.fullmatch(
        r"[0-9a-fA-F-]{36}", upload_id
    ):
        raise TemporaryUploadError(
            "The temporary upload record ID is invalid.", 400, "invalid_upload_id"
        )
    return upload_id


def _owned_upload(upload_id):
    return StoredObject.query.filter_by(
        id=upload_id,
        company_id=g.current_user.company_id,
    ).first()


def _storage_or_response():
    try:
        return get_object_storage(), None
    except StorageConfigurationError:
        return None, (jsonify(error="Temporary uploads are not configured."), 503)


def _discard_upload(record, storage):
    if record.lifecycle_status == "failed":
        record.transition_to("delete_pending", at=utcnow())
        db.session.commit()
    else:
        mark_delete_pending(record)
    delete_pending_object(record.id, record.company_id, storage)


def _validated_upload_bytes(record, storage):
    try:
        content = read_bounded_object(
            storage,
            record.object_key,
            current_app.config["UPLOAD_MAX_FILE_BYTES"],
        )
    except ObjectTooLarge:
        _discard_upload(record, storage)
        raise TemporaryUploadError(
            "The uploaded file exceeds the configured maximum file size.",
            413,
            "uploaded_object_too_large",
        )
    except ObjectNotFound as error:
        raise TemporaryUploadError(
            "The uploaded file was not found. Upload it before continuing.",
            400,
            "uploaded_object_missing",
        ) from error
    except ObjectStorageError as error:
        raise TemporaryUploadError(
            "Temporary storage could not be reached. Please try again.",
            503,
            "storage_unavailable",
        ) from error
    checksum = hashlib.sha256(content).hexdigest()
    if record.lifecycle_status == "uploaded" and (
        len(content) != record.verified_size_bytes
        or checksum != record.checksum_sha256
    ):
        _discard_upload(record, storage)
        raise TemporaryUploadError(
            "The uploaded file changed after validation. Start a new upload.",
            400,
            "upload_checksum_mismatch",
        )
    return content, checksum


@web.post("/api/uploads/initiate")
@login_required
@role_required("admin", "business_owner", "data_analyst")
def initiate_temporary_upload():
    retry_after = consume_rate_limits(
        [
            (
                f"temporary-upload:company:{g.current_user.company_id}:user:{g.current_user.id}",
                current_app.config["TEMP_UPLOAD_INITIATE_LIMIT"],
                current_app.config["TEMP_UPLOAD_RATE_WINDOW_SECONDS"],
            ),
            (
                f"temporary-upload:ip:{_client_address()}",
                current_app.config["TEMP_UPLOAD_INITIATE_LIMIT"] * 3,
                current_app.config["TEMP_UPLOAD_RATE_WINDOW_SECONDS"],
            ),
        ]
    )
    if retry_after:
        return (
            jsonify(error="Too many upload requests. Please try again later."),
            429,
            _rate_limit_headers(retry_after),
        )
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or set(payload) != {
        "filename",
        "content_type",
        "size_bytes",
    }:
        return jsonify(error="Send filename, content_type, and size_bytes."), 400
    try:
        metadata = validate_upload_metadata(
            payload["filename"],
            payload["content_type"],
            payload["size_bytes"],
            current_app.config["UPLOAD_MAX_FILE_BYTES"],
        )
    except TemporaryUploadError as error:
        return jsonify(error=error.message), error.status

    storage, failure = _storage_or_response()
    if failure:
        return failure
    now = utcnow()
    record = StoredObject(
        company_id=g.current_user.company_id,
        created_by_user_id=g.current_user.id,
        original_filename=metadata.filename,
        expires_at=now + dt.timedelta(minutes=15),
    )
    db.session.add(record)
    db.session.commit()
    try:
        signed = presign_bounded_put(
            storage,
            record.object_key,
            metadata.content_type,
            metadata.declared_size,
            current_app.config["UPLOAD_MAX_FILE_BYTES"],
        )
    except ObjectStorageError:
        mark_delete_pending(record)
        delete_pending_object(record.id, record.company_id, storage)
        current_app.logger.warning(
            "temporary_upload_presign_failed",
            extra={"stored_object_id": record.id, "company_id": record.company_id},
        )
        return jsonify(error="Temporary upload could not be started. Please retry."), 503
    return jsonify(
        upload_id=record.id,
        upload_url=signed.url,
        headers=signed.headers,
        expires_at=signed.expires_at.isoformat(),
        maximum_file_size=current_app.config["UPLOAD_MAX_FILE_BYTES"],
    ), 201


@web.post("/api/uploads/validate")
@login_required
@role_required("admin", "business_owner", "data_analyst")
def validate_temporary_upload():
    try:
        upload_id = _upload_json_id(request.get_json(silent=True))
    except TemporaryUploadError as error:
        return jsonify(error=error.message), error.status
    record = _owned_upload(upload_id)
    if record is None:
        return jsonify(error="Temporary upload not found."), 404
    if record.lifecycle_status not in {"pending", "uploaded"}:
        return jsonify(error="This temporary upload cannot be validated."), 409
    rate_limit_key = (
        f"temporary-upload-validate:company:{g.current_user.company_id}:"
        f"user:{g.current_user.id}"
    )
    retry_after = consume_rate_limits(
        [
            (
                rate_limit_key,
                current_app.config["TEMP_UPLOAD_VALIDATE_LIMIT"],
                current_app.config["TEMP_UPLOAD_RATE_WINDOW_SECONDS"],
            ),
            (
                f"{rate_limit_key}:upload:{record.id}",
                current_app.config["TEMP_UPLOAD_VALIDATE_LIMIT"],
                current_app.config["TEMP_UPLOAD_RATE_WINDOW_SECONDS"],
            ),
            (
                f"temporary-upload-validate:ip:{_client_address()}",
                current_app.config["TEMP_UPLOAD_VALIDATE_LIMIT"] * 3,
                current_app.config["TEMP_UPLOAD_RATE_WINDOW_SECONDS"],
            ),
        ]
    )
    if retry_after:
        return (
            jsonify(error="Too many validation requests. Please try again later."),
            429,
            _rate_limit_headers(retry_after),
        )
    storage, failure = _storage_or_response()
    if failure:
        return failure
    if record.expires_at <= utcnow():
        _discard_upload(record, storage)
        return jsonify(error="The upload expired. Choose the file and start again."), 410
    try:
        content, checksum = _validated_upload_bytes(record, storage)
        prepared = prepare_upload(content, record.original_filename)
    except TemporaryUploadError as error:
        return jsonify(error=error.message), error.status
    except CSVValidationError as error:
        _discard_upload(record, storage)
        return jsonify(error=str(error)), 400
    if record.lifecycle_status == "pending":
        record.verified_size_bytes = len(content)
        record.checksum_sha256 = checksum
        record.verified_content_type = (
            "text/csv"
            if record.original_filename.lower().endswith(".csv")
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        record.transition_to("uploaded", at=utcnow())
        db.session.commit()
    preview = preview_payload(prepared)
    preview["upload_id"] = record.id
    return jsonify(preview)


@web.post("/api/uploads/complete")
@login_required
@role_required("admin", "business_owner", "data_analyst")
def complete_temporary_upload():
    try:
        upload_id = _upload_json_id(request.get_json(silent=True))
    except TemporaryUploadError as error:
        return jsonify(error=error.message), error.status
    record = _owned_upload(upload_id)
    if record is None:
        return jsonify(error="Temporary upload not found."), 404
    if record.dataset_import_id is not None:
        dataset = DatasetImport.query.filter_by(
            id=record.dataset_import_id,
            company_id=g.current_user.company_id,
        ).first()
        if dataset is not None:
            return jsonify(
                import_id=dataset.id,
                status=dataset.status,
                records_imported=dataset.records_imported,
                quality_score=dataset.quality_score,
                quality_report=dataset.quality_report,
                cleanup_pending=record.lifecycle_status != "deleted",
            )
    if record.lifecycle_status != "uploaded" or record.expires_at <= utcnow():
        return jsonify(error="This upload is not ready to import. Validate it again or start over."), 409
    storage, failure = _storage_or_response()
    if failure:
        return failure
    claimed, claim_id = claim_upload(upload_id, g.current_user.company_id)
    if claimed is None:
        current = _owned_upload(upload_id)
        if current and current.dataset_import_id:
            return complete_temporary_upload()
        return jsonify(error="This upload is already being processed or is no longer available."), 409

    try:
        content, checksum = _validated_upload_bytes(claimed, storage)
        if len(content) != claimed.verified_size_bytes or checksum != claimed.checksum_sha256:
            _discard_upload(claimed, storage)
            return jsonify(error="The uploaded file changed after validation. Start a new upload."), 400
        prepared = prepare_upload(content, claimed.original_filename)
    except TemporaryUploadError as error:
        release_claim(claimed.id, claim_id)
        return jsonify(error=error.message), error.status
    except CSVValidationError as error:
        _discard_upload(claimed, storage)
        return jsonify(error=str(error)), 400

    from datavista.billing import import_limit_error

    limit_error = import_limit_error(g.current_user.company_id, len(prepared.frame))
    if limit_error:
        release_claim(claimed.id, claim_id)
        return jsonify(error=limit_error), 402

    try:
        current = db.session.execute(
            db.select(StoredObject)
            .where(
                StoredObject.id == claimed.id,
                StoredObject.company_id == g.current_user.company_id,
                StoredObject.lifecycle_status == "processing",
                StoredObject.processing_claim_id == claim_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if current is None:
            db.session.rollback()
            return jsonify(error="This upload claim expired. Please retry."), 409
        dataset = _create_dataset_records(
            prepared, claimed.original_filename, g.current_user.company_id
        )
        current.dataset_import_id = dataset.id
        current.import_completed_at = utcnow()
        current.transition_to("delete_pending", at=utcnow())
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        release_claim(claimed.id, claim_id)
        return jsonify(error="The database rejected the import. No transaction rows were saved."), 500

    deleted = delete_pending_object(
        claimed.id, g.current_user.company_id, storage
    )
    return jsonify(
        import_id=dataset.id,
        status=dataset.status,
        records_imported=dataset.records_imported,
        quality_score=dataset.quality_score,
        quality_report=dataset.quality_report,
        cleanup_pending=not deleted,
    ), 201


@web.get("/api/datasets/imports")
@login_required
def dataset_import_history():
    imports = DatasetImport.query.order_by(DatasetImport.imported_at.desc()).limit(100)
    return jsonify(
        imports=[
            {
                "id": item.id,
                "dataset_name": item.dataset_name,
                "filename": item.original_filename,
                "dataset_type": item.dataset_type,
                "status": item.status,
                "records_imported": item.records_imported,
                "quality_score": item.quality_score,
                "imported_at": item.imported_at.isoformat(),
                "error_message": item.error_message,
            }
            for item in imports
        ]
    )


@web.get("/api/datasets/imports/<int:dataset_import_id>/analytics")
@login_required
def dataset_analytics(dataset_import_id):
    analysis = csv_dataset_analysis(dataset_import_id)
    if analysis is None:
        return jsonify(error="Completed CSV dataset not found."), 404
    return jsonify(analysis)


def load_frame(start, end):
    company_id = getattr(getattr(g, "current_user", None), "company_id", None)
    if company_id is None:
        abort(403)
    query = text(
        """SELECT o.id order_id, o.customer_id, o.order_date, o.status, c.region,
                  p.name product, p.category, i.qty, i.price, p.est_cost
           FROM order_items i JOIN orders o ON o.id=i.order_id
           JOIN products p ON p.id=i.product_id
           JOIN customers c ON c.id=o.customer_id
           WHERE o.order_date BETWEEN :start_date AND :end_date
             AND o.company_id = :company_id
             AND i.company_id = :company_id
             AND p.company_id = :company_id
             AND c.company_id = :company_id"""
    )
    frame = pd.read_sql(
        query,
        db.engine,
        params={"start_date": start, "end_date": end, "company_id": company_id},
        parse_dates=["order_date"],
    )
    frame["revenue"] = frame.qty * frame.price
    frame["profit"] = frame.revenue - frame.qty * frame.est_cost
    return frame


@web.route("/api/overview")
@login_required
def overview():
    dataset_id = request.args.get("dataset_id", type=int)
    if dataset_id is None:
        return jsonify(empty=True)
    source = db.session.get(DatasetImport, dataset_id)
    if source is None or source.status != "completed":
        return jsonify(error="Completed dataset not found."), 404
    if source.is_synthetic:
        return jsonify(empty=True)

    if source.dataset_type == "csv":
        first_date, last_date = db.session.query(
            func.min(ImportedSale.order_date), func.max(ImportedSale.order_date)
        ).filter(ImportedSale.dataset_import_id == source.id).one()
    else:
        first_date, last_date = db.session.query(
            func.min(Order.order_date), func.max(Order.order_date)
        ).one()
    if first_date is None or last_date is None:
        return jsonify(empty=True)

    start = request.args.get("start") or first_date.isoformat()
    end = request.args.get("end") or last_date.isoformat()
    granularity = request.args.get("granularity", "monthly")
    try:
        start_date = dt.date.fromisoformat(start)
        end_date = dt.date.fromisoformat(end)
    except ValueError:
        return jsonify(error="Dates must be YYYY-MM-DD"), 400
    if start_date > end_date:
        return jsonify(error="Start date must not be after end date."), 400
    if granularity not in {"daily", "weekly", "monthly"}:
        return jsonify(error="Granularity must be daily, weekly, or monthly."), 400
    result = executive_dashboard_overview(
        dataset_id,
        start_date,
        end_date,
        granularity=granularity,
    )
    if result is None:
        return jsonify(error="Completed dataset not found."), 404
    return jsonify(result)
