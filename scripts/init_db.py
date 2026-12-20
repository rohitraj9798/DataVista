"""Initialize the configured database and optionally add synthetic demo rows."""

import argparse

from datavista import create_app
from datavista.database import initialize_database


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
    args = parser.parse_args()
    if args.seed_demo and args.no_demo:
        parser.error("--seed-demo and --no-demo cannot be used together.")

    app = create_app({"AUTO_INIT_DB": False})
    if app.config["DATAVISTA_ENV"] in {"preview", "production"} and args.seed_demo:
        parser.error(
            "Synthetic demo data cannot be seeded in Preview or Production."
        )
    seed_demo = not args.no_demo and (
        args.seed_demo or app.config["SEED_DEMO_DATA"]
    )
    with app.app_context():
        initialize_database(seed_demo=seed_demo)
    print("Database schema initialized.")


if __name__ == "__main__":
    main()
