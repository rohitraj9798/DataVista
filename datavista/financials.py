"""Shared completeness rules for estimated transaction-level profit."""


def has_complete_profit_inputs(frame):
    """Profit requires unit cost, discount, and a computed result for every row."""
    required = {"unit_cost", "discount_amount", "profit"}
    return bool(
        not frame.empty
        and required.issubset(frame.columns)
        and frame["unit_cost"].notna().all()
        and frame["discount_amount"].notna().all()
        and frame["profit"].notna().all()
    )
