#!/usr/bin/env python3
"""Generate missing scheduled reports; invoke daily from cron or a systemd timer."""

import argparse
from datetime import date

from datavista import create_app
from datavista.scheduled_reports import generate_scheduled_reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", help="Reference date in YYYY-MM-DD format (default: today).")
    args = parser.parse_args()
    try:
        reference_date = date.fromisoformat(args.date) if args.date else date.today()
    except ValueError as error:
        parser.error(f"--date must use YYYY-MM-DD format: {error}")

    app = create_app(
        {
            "AUTO_INIT_DB": False,
            "SEED_DEMO_DATA": False,
        }
    )
    with app.app_context():
        reports = generate_scheduled_reports(reference_date)
    print(f"Created {len(reports)} scheduled report(s).")


if __name__ == "__main__":
    main()
