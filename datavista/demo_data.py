"""Small deterministic synthetic fallback dataset for local development."""

from datetime import date

from .extensions import db
from .models import (
    Company,
    Customer,
    DatasetImport,
    Order,
    OrderItem,
    Payment,
    Product,
    Review,
    Seller,
)


def seed_demo_data():
    """Insert clearly labeled synthetic sample data when no products exist."""
    if Product.query.first():
        return

    company = Company.query.filter_by(slug="demo-workspace").first()
    if company is None:
        company = Company(name="DataVista Demo Workspace", slug="demo-workspace")
        db.session.add(company)
        db.session.flush()

    customer = Customer(
        company_id=company.id,
        external_id="demo-customer-1",
        region="Southeast",
        zip_code_prefix="01000",
        city="Demo City",
        state="SP",
    )
    seller = Seller(
        company_id=company.id,
        external_id="demo-seller-1",
        zip_code_prefix="02000",
        city="Demo City",
        state="SP",
    )
    product = Product(
        company_id=company.id,
        external_id="demo-product-1",
        name="Synthetic Demo Product",
        category="Demo",
        price=100.0,
        est_cost=65.0,
    )
    db.session.add_all([customer, seller, product])
    db.session.flush()

    for month in range(1, 13):
        order = Order(
            company_id=company.id,
            external_id=f"demo-order-{month}",
            customer=customer,
            order_date=date(2025, month, 15),
            status="delivered",
        )
        order.items.append(
            OrderItem(
                company_id=company.id,
                product=product,
                seller=seller,
                item_number=1,
                qty=month,
                price=100.0,
                freight_value=10.0,
            )
        )
        order.payments.append(
            Payment(
                company_id=company.id,
                sequence=1,
                payment_type="credit_card",
                installments=1,
                value=month * 100.0,
            )
        )
        if month == 1:
            order.reviews.append(
                Review(
                    company_id=company.id,
                    external_id="demo-review-1",
                    score=5,
                    title="Synthetic review",
                    message="Demo-only sample review",
                )
            )
        db.session.add(order)

    db.session.add(
        DatasetImport(
            company_id=company.id,
            dataset_name="Synthetic DataVista demo data",
            source_url="Generated locally; not real company results",
            dataset_type="synthetic",
            is_synthetic=True,
            records_imported=12,
        )
    )
    db.session.commit()
