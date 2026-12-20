"""Initialize the configured database and optionally add synthetic demo rows."""

import argparse

from datavista import create_app
from datavista.database import initialize_database
from datavista.extensions import db


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--seed-demo",
        action="store_true",
        help="Explicitly opt in to adding synthetic sample data.",
    )
    parser.add_argument(
        "--no-demo",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--prepare-legacy-user-reconciliation",
        action="store_true",
        help=(
            "Create only the SQLite legacy-user mapping schema for an operator "
            "to resolve an existing mixed users/user database."
        ),
    )
    args = parser.parse_args()
    if args.seed_demo and args.no_demo:
        parser.error("--seed-demo and --no-demo cannot be used together.")
    if args.prepare_legacy_user_reconciliation and (args.seed_demo or args.no_demo):
        parser.error(
            "--prepare-legacy-user-reconciliation cannot be combined with "
            "--seed-demo or --no-demo."
        )

    app = create_app({"AUTO_INIT_DB": False})
    if app.config["DATAVISTA_ENV"] in {"preview", "production"} and args.seed_demo:
        parser.error(
            "Synthetic demo data cannot be seeded in Preview or Production."
        )
    seed_demo = not args.no_demo and (
        args.seed_demo or app.config["SEED_DEMO_DATA"]
    )
    with app.app_context():
        if args.prepare_legacy_user_reconciliation:
            from datavista.schema_migrations import (
                prepare_legacy_user_reconciliation,
            )

            prepare_legacy_user_reconciliation(db.engine)
            print(
                "Legacy-user mapping schema prepared; no account mappings or "
                "account data were changed."
            )
            return
        initialize_database(seed_demo=seed_demo)
    print("Database schema initialized.")


if __name__ == "__main__":
    main()
