"""Idempotent report generation for cron or systemd timer jobs."""

from datetime import date, timedelta

from .extensions import db
from .models import Company, DatasetImport, ScheduledReport
from .reporting import build_report


def _periods(reference_date):
    previous_day = reference_date - timedelta(days=1)
    days_since_monday = reference_date.weekday()
    previous_week_end = reference_date - timedelta(days=days_since_monday + 1)
    previous_week_start = previous_week_end - timedelta(days=6)
    current_month_start = reference_date.replace(day=1)
    previous_month_end = current_month_start - timedelta(days=1)
    previous_month_start = previous_month_end.replace(day=1)
    return {
        "daily": (previous_day, previous_day),
        "weekly": (previous_week_start, previous_week_end),
        "monthly": (previous_month_start, previous_month_end),
    }


def generate_scheduled_reports(reference_date=None):
    """Create missing daily, weekly, and monthly reports for every active tenant dataset."""
    reference_date = reference_date or date.today()
    created = []
    periods = _periods(reference_date)
    for company in Company.query.filter_by(is_active=True).all():
        datasets = DatasetImport.query.filter_by(
            company_id=company.id,
            status="completed",
            is_synthetic=False,
        ).all()
        for dataset in datasets:
            for cadence, (period_start, period_end) in periods.items():
                exists = ScheduledReport.query.filter_by(
                    company_id=company.id,
                    dataset_import_id=dataset.id,
                    cadence=cadence,
                    period_start=period_start,
                ).first()
                if exists:
                    continue
                report = build_report(
                    dataset.id,
                    report_type="summary",
                    start=period_start,
                    end=period_end,
                    row_limit=100,
                )
                if report is None:
                    continue
                saved = ScheduledReport(
                    company_id=company.id,
                    dataset_import_id=dataset.id,
                    cadence=cadence,
                    period_start=period_start,
                    period_end=period_end,
                    report_data=report,
                )
                db.session.add(saved)
                created.append(saved)
    db.session.commit()
    return created
