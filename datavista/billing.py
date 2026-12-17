"""Provider-neutral subscription plans and import quotas."""

from .extensions import db
from .models import DatasetImport, ImportedSale, Subscription

PLAN_LIMITS = {
    "free": {"datasets": 3, "rows_per_dataset": 50_000},
    "starter": {"datasets": 10, "rows_per_dataset": 250_000},
    "growth": {"datasets": 50, "rows_per_dataset": 1_000_000},
    "enterprise": {"datasets": 1_000, "rows_per_dataset": 10_000_000},
}


def subscription_for_company(company_id):
    return Subscription.query.filter_by(company_id=company_id).first()


def import_limit_error(company_id, row_count):
    subscription = subscription_for_company(company_id)
    if subscription is None:
        return "This company does not have a subscription record."
    limits = PLAN_LIMITS.get(subscription.plan)
    if limits is None:
        return "The current subscription plan is not configured."
    if subscription.status not in {"trialing", "active"}:
        return "The subscription is not active. Contact the workspace administrator."
    dataset_count = DatasetImport.query.filter_by(
        company_id=company_id, dataset_type="csv", status="completed"
    ).count()
    if dataset_count >= limits["datasets"]:
        return f"The {subscription.plan} plan allows {limits['datasets']} completed imports."
    if row_count > limits["rows_per_dataset"]:
        return (
            f"The {subscription.plan} plan allows at most "
            f"{limits['rows_per_dataset']:,} rows per import."
        )
    return None


def company_usage(company_id):
    return {
        "datasets": DatasetImport.query.filter_by(
            company_id=company_id, dataset_type="csv", status="completed"
        ).count(),
        "transaction_rows": ImportedSale.query.filter_by(company_id=company_id).count(),
        "limits": PLAN_LIMITS.get(
            (subscription_for_company(company_id) or Subscription(plan="free")).plan
        ),
    }


def start_subscription(company_id, plan, provider, customer_id, subscription_id):
    """Persist a provider-neutral billing reference; charge handling belongs to a provider adapter."""
    if plan not in PLAN_LIMITS:
        raise ValueError("Unsupported subscription plan.")
    if not provider or not customer_id or not subscription_id:
        raise ValueError("Provider and subscription identifiers are required.")
    subscription = subscription_for_company(company_id)
    if subscription is None:
        raise ValueError("Company subscription record is missing.")
    subscription.plan = plan
    subscription.status = "active"
    subscription.billing_provider = provider[:32]
    subscription.provider_customer_id = customer_id[:160]
    subscription.provider_subscription_id = subscription_id[:160]
    db.session.flush()
    return subscription
