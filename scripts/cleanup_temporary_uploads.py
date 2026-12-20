#!/usr/bin/env python3
"""Clean expired or abandoned temporary upload objects in bounded batches."""

import argparse
import logging

from datavista import create_app
from datavista.object_storage import StorageConfigurationError, get_object_storage
from datavista.temporary_uploads import cleanup_temporary_uploads


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--batch-size",
        type=int,
        default=50,
        help="Maximum records processed (1-500; default: 50).",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Perform deletions. Without this flag the command is a dry run.",
    )
    args = parser.parse_args()
    if not 1 <= args.batch_size <= 500:
        parser.error("--batch-size must be between 1 and 500.")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    app = create_app(
        {
            "AUTO_INIT_DB": False,
            "SEED_DEMO_DATA": False,
        }
    )
    with app.app_context():
        try:
            storage = get_object_storage()
        except StorageConfigurationError:
            parser.error("Temporary R2 storage is not configured.")
        results = cleanup_temporary_uploads(
            storage,
            batch_size=args.batch_size,
            dry_run=not args.execute,
        )
    print(
        f"Temporary upload cleanup: selected={results['selected']} "
        f"deleted={results['deleted']} reconciled={results['reconciled']} "
        f"failed={results['failed']} "
        f"dry_run={not args.execute}"
    )


if __name__ == "__main__":
    main()
