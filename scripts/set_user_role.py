"""Assign an application role to an existing account from the local CLI."""

import argparse

from datavista import create_app
from datavista.extensions import db
from datavista.models import AuditLog, User
from docs.routes import VALID_ROLES


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("email", help="Email address of the existing account")
    parser.add_argument("role", choices=sorted(VALID_ROLES))
    args = parser.parse_args()

    app = create_app()
    with app.app_context():
        user = User.query.filter_by(email=args.email.strip().lower()).first()
        if user is None:
            parser.error("No account exists for that email address.")
        previous_role = user.role
        user.role = args.role
        db.session.add(
            AuditLog(
                company_id=user.company_id,
                action="company.user_role.changed",
                resource_type="user",
                resource_id=str(user.id),
                details={"from_role": previous_role, "to_role": args.role, "source": "local_cli"},
            )
        )
        db.session.commit()
    print(f"Assigned {args.role} role to {user.email}.")


if __name__ == "__main__":
    main()
