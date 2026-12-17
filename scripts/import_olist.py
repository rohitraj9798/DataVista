"""Import extracted Olist CSV files into the database selected by DATABASE_URL."""

import argparse

from datavista import create_app
from datavista.dataset_importer import import_olist_dataset


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", help="Directory containing the seven Olist CSV files")
    parser.add_argument(
        "--company-id",
        type=int,
        help="Target company ID; required unless migrating the legacy workspace.",
    )
    args = parser.parse_args()
    app = create_app({"SEED_DEMO_DATA": False})
    with app.app_context():
        counts = import_olist_dataset(args.directory, company_id=args.company_id)
    for entity, count in counts.items():
        print(f"{entity}: {count}")


if __name__ == "__main__":
    main()
