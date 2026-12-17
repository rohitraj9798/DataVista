import re
from calendar import monthrange
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest
from werkzeug.security import generate_password_hash

from datavista import create_app
from datavista.extensions import db
from datavista.ml_analytics import (
    _daily_series,
    _forecast_features,
    _forecast_series,
    _product_demand_forecasts,
    _churn_features_at,
    _usable_sales,
    customer_churn_prediction,
    customer_segments,
    sales_forecast,
    what_if_scenario,
)
from datavista.models import DatasetImport, ImportedSale, User


@pytest.fixture
def app():
    return create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "phase-seven-test-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "AUTO_INIT_DB": True,
            "SEED_DEMO_DATA": False,
            "WTF_CSRF_ENABLED": True,
            "LLM_API_KEY": "",
        }
    )


def _transaction(
    dataset_id,
    source_row,
    order_id,
    customer_id,
    product_id,
    order_date,
    revenue,
    status="delivered",
):
    return ImportedSale(
        dataset_import_id=dataset_id,
        source_row=source_row,
        order_key=order_id,
        customer_key=customer_id,
        order_date=order_date,
        product_key=product_id,
        product_name=f"Product {product_id}",
        category="Books" if product_id.endswith("0") else "Home",
        region="South",
        status=status,
        quantity=1,
        unit_price=revenue,
        unit_cost=revenue * 0.5,
        discount_amount=0,
        revenue=revenue,
        profit=revenue * 0.5,
        order_month=order_date.strftime("%Y-%m"),
        order_year=order_date.year,
    )


def _long_dataset(app):
    with app.app_context():
        dataset = DatasetImport(
            dataset_name="Phase 7 model test data",
            original_filename="phase-seven.csv",
            dataset_type="csv",
            status="completed",
            is_synthetic=False,
            records_imported=220,
            quality_score=98,
        )
        db.session.add(dataset)
        db.session.flush()
        source_row = 0
        for month_index in range(24):
            year = 2023 + month_index // 12
            month = month_index % 12 + 1
            for customer_index in range(8):
                source_row += 1
                day = min(2 + customer_index, monthrange(year, month)[1])
                revenue = 50 + month_index * 2 + customer_index * 5
                db.session.add(
                    _transaction(
                        dataset.id,
                        source_row,
                        f"active-{customer_index}-{month_index}",
                        f"active-{customer_index}",
                        f"p{customer_index % 3}",
                        date(year, month, day),
                        revenue,
                    )
                )
            if month_index < 6:
                for customer_index in range(4):
                    source_row += 1
                    revenue = 45 + month_index * 3 + customer_index * 4
                    db.session.add(
                        _transaction(
                            dataset.id,
                            source_row,
                            f"churn-{customer_index}-{month_index}",
                            f"churn-{customer_index}",
                            f"p{customer_index % 3}",
                            date(year, month, 12 + customer_index),
                            revenue,
                        )
                    )

        for order_index, (customer_id, order_date, revenue) in enumerate(
            (
                ("new-customer", date(2024, 12, 15), 90),
                ("potential-customer", date(2024, 11, 20), 70),
                ("potential-customer", date(2024, 12, 10), 80),
                ("at-risk-customer", date(2023, 1, 10), 40),
                ("at-risk-customer", date(2023, 6, 10), 50),
                ("at-risk-customer", date(2024, 10, 10), 60),
                ("negative-return", date(2023, 1, 3), -30),
                (None, date(2024, 12, 15), 25),
            ),
            start=1,
        ):
            source_row += 1
            db.session.add(
                _transaction(
                    dataset.id,
                    source_row,
                    f"extra-{order_index}",
                    customer_id,
                    f"extra-{order_index % 3}",
                    order_date,
                    revenue,
                )
            )
        user = User(
            name="ML Analyst",
            email="phase-seven@example.com",
            password_hash=generate_password_hash("test-password"),
            role="data_analyst",
        )
        db.session.add(user)
        db.session.commit()
        return dataset.id, user.id


def _eligible_churn_dataset(app, churn_customer_count=20):
    with app.app_context():
        dataset = DatasetImport(
            dataset_name="Churn evaluation fixture",
            original_filename="churn-fixture.csv",
            dataset_type="csv",
            status="completed",
            is_synthetic=False,
            records_imported=0,
            quality_score=100,
        )
        db.session.add(dataset)
        db.session.flush()
        source_row = 0
        for month_index in range(24):
            year = 2023 + month_index // 12
            month = month_index % 12 + 1
            for customer_index in range(40):
                source_row += 1
                day = min(3 + customer_index % 20, monthrange(year, month)[1])
                db.session.add(
                    _transaction(
                        dataset.id,
                        source_row,
                        f"active-{customer_index}-{month_index}",
                        f"active-{customer_index}",
                        f"product-{customer_index % 5}",
                        date(year, month, day),
                        40 + customer_index + month_index,
                    )
                )
            if month_index < 6:
                for customer_index in range(churn_customer_count):
                    source_row += 1
                    db.session.add(
                        _transaction(
                            dataset.id,
                            source_row,
                            f"lapsed-{customer_index}-{month_index}",
                            f"lapsed-{customer_index}",
                            f"product-{customer_index % 5}",
                            date(year, month, 22),
                            30 + customer_index,
                        )
                    )
        for status, order_id, order_date in (
            ("cancelled", "active-0-cancelled", date(2024, 5, 12)),
            ("returned", "active-0-returned", date(2024, 5, 18)),
        ):
            source_row += 1
            db.session.add(
                _transaction(
                    dataset.id,
                    source_row,
                    order_id,
                    "active-0",
                    "product-0",
                    order_date,
                    35,
                    status=status,
                )
            )
        db.session.commit()
        return dataset.id


def _authenticated_client(app, user_id):
    client = app.test_client()
    with client.session_transaction() as session:
        session["uid"] = user_id
    page = client.get("/machine-learning")
    assert page.status_code == 200
    token = re.search(rb'<meta name="csrf-token" content="([^"]+)"', page.data)
    assert token is not None
    return client, {"X-CSRFToken": token.group(1).decode()}


def test_forecast_segmentation_and_small_churn_dataset_fail_closed(app):
    dataset_id, user_id = _long_dataset(app)

    with app.app_context():
        forecast = sales_forecast(dataset_id)
        segments = customer_segments(dataset_id)
        churn = customer_churn_prediction(dataset_id)

    assert forecast["status"] == "ready"
    assert len(forecast["models"]) == 3
    assert {model["model"] for model in forecast["models"]} == {
        "seasonal_naive_7d",
        "rolling_mean_7d",
        "random_forest",
    }
    assert all(model["mae"] is not None and model["rmse"] is not None for model in forecast["models"])
    assert all(
        0 <= model["mape_eligible_periods"] <= model["validation_periods"]
        for model in forecast["models"]
    )
    assert len(forecast["forecast"]) == 90
    assert [item["days"] for item in forecast["horizons"]] == [7, 30, 90]
    assert forecast["selection_window"]["end"] < forecast["validation_window"]["start"]
    assert forecast["validation"]
    assert set(forecast["series"]) == {"revenue", "orders", "units"}
    assert all(forecast["series"][name]["status"] == "ready" for name in forecast["series"])
    assert forecast["series"]["revenue"]["selected_model"] == forecast["selected_model"]
    assert forecast["series"]["revenue"]["uncertainty"]["supported"] is True
    assert forecast["product_demand"]["products"]
    assert all(
        product["product_name"] and product["forecast_units"] >= 0
        for product in forecast["product_demand"]["products"]
    )

    assert segments["status"] == "ready"
    assert segments["customer_count"] == 16
    assert sum(segments["segment_counts"].values()) == 16
    assert segments["model"]["status"] == "trained"
    assert -1 <= segments["model"]["silhouette_score"] <= 1
    assert next(
        customer
        for customer in segments["customers"]
        if customer["customer_id"] == "negative-return"
    )["monetary"] == -30
    assert "Champions" in segments["segment_counts"]
    assert "Lost customers" in segments["segment_counts"]

    assert churn["status"] == "insufficient_representative_history"
    assert "not confirmed churn" in churn["definition"]
    assert churn["eligibility"]["identified_customers"] == 16
    assert churn["evaluation"] is None
    assert churn["predictions"] == []

    client, _ = _authenticated_client(app, user_id)
    dashboard = client.get("/dashboard")
    assert dashboard.status_code == 200
    assert b"Sales forecast &amp; demand" in dashboard.data
    assert b"dashboard-forecast-horizon" in dashboard.data


def test_forecast_supports_short_horizons_and_period_grains(app):
    dataset_id, _ = _long_dataset(app)

    with app.app_context():
        seven_day = sales_forecast(dataset_id, horizon_days=7, granularity="daily")
        weekly = sales_forecast(dataset_id, horizon_days=30, granularity="weekly")
        monthly = sales_forecast(dataset_id, horizon_days=30, granularity="monthly")

    assert seven_day["status"] == "ready"
    assert seven_day["horizon_days"] == 7
    assert len(seven_day["series"]["revenue"]["forecast"]) == 7
    assert seven_day["series"]["revenue"]["uncertainty"]["supported"] is False
    assert weekly["status"] == monthly["status"] == "ready"
    assert weekly["granularity"] == "weekly"
    assert monthly["granularity"] == "monthly"
    assert len(weekly["series"]["revenue"]["forecast"]) <= 6
    assert len(monthly["series"]["revenue"]["forecast"]) <= 2
    assert weekly["series"]["orders"]["status"] == "ready"


def test_daily_forecast_fills_calendar_gaps_and_keeps_zero_sales(app):
    sales = pd.DataFrame(
        {
            "order_date": pd.to_datetime(["2024-01-01", "2024-01-03"]),
            "revenue": [10.0, 0.0],
        }
    )
    daily = _daily_series(sales, "revenue")
    assert daily.tolist() == [10.0, 0.0, 0.0]


@pytest.mark.parametrize(
    "quantities",
    ([1.0, np.nan], [1.0, -1.0]),
)
def test_product_forecasts_are_withheld_for_invalid_quantities(quantities):
    sales = pd.DataFrame(
        {
            "product_key": ["sku-a", "sku-a"],
            "product_name": ["Product A", "Product A"],
            "order_date": pd.to_datetime(["2024-01-01", "2024-01-02"]),
            "quantity": quantities,
        }
    )

    result = _product_demand_forecasts(sales, 7, "daily")

    assert result["status"] == "unavailable"
    assert result["products"] == []


def test_zero_values_and_outliers_do_not_create_invalid_forecasts():
    dates = pd.date_range("2024-01-01", periods=120, freq="D")
    series = pd.Series(0.0, index=dates)
    series.iloc[40] = 1_000_000
    result = _forecast_series(series, 7, "daily")

    assert result["status"] == "ready"
    assert result["models"]
    assert all(
        np.isfinite(point["predicted"]) and point["predicted"] >= 0
        for point in result["forecast"]
    )
    assert all(model["mape_percent"] is None for model in result["models"])


def test_forecast_feature_rows_do_not_use_future_observations():
    dates = pd.date_range("2024-01-01", periods=100, freq="D")
    series = pd.Series(np.arange(100, dtype=float), index=dates)
    changed = series.copy()
    changed.loc[dates[70]:] = 1_000_000

    original_features = _forecast_features(series)
    changed_features = _forecast_features(changed)
    pd.testing.assert_frame_equal(
        original_features.loc[original_features.index < dates[70]],
        changed_features.loc[changed_features.index < dates[70]],
    )


def test_final_holdout_outcomes_do_not_change_model_selection():
    dates = pd.date_range("2024-01-01", periods=120, freq="D")
    series = pd.Series((np.arange(120) % 7).astype(float), index=dates)
    changed = series.copy()
    changed.iloc[-7:] = 10_000

    original = _forecast_series(series, 7, "daily")
    altered_test = _forecast_series(changed, 7, "daily")

    assert original["selected_model"] == altered_test["selected_model"]
    assert original["selection_rmse"] == altered_test["selection_rmse"]
    original_test = next(
        model for model in original["models"]
        if model["model"] == original["selected_model"]
    )
    altered_test_metrics = next(
        model for model in altered_test["models"]
        if model["model"] == altered_test["selected_model"]
    )
    assert original_test["rmse"] != altered_test_metrics["rmse"]


def test_synthetic_datasets_are_not_forecast(app):
    with app.app_context():
        dataset = DatasetImport(
            dataset_name="Synthetic forecast exclusion",
            dataset_type="csv",
            status="completed",
            is_synthetic=True,
        )
        db.session.add(dataset)
        db.session.commit()
        forecast = sales_forecast(dataset.id)

    assert forecast is None


def test_churn_uses_time_ordered_holdout_baseline_and_behavior_features(app):
    dataset_id = _eligible_churn_dataset(app)

    with app.app_context():
        churn = customer_churn_prediction(dataset_id)

    assert churn["status"] == "ready"
    assert "next 90 days" in churn["definition"]
    assert churn["prediction_note"].startswith("Any risk score is an estimate")
    evaluation = churn["evaluation"]
    assert evaluation["training_examples"] >= 30
    assert evaluation["validation_examples"] > 0
    assert date.fromisoformat(evaluation["training_end"]) + timedelta(
        days=evaluation["label_purge_days"]
    ) < date.fromisoformat(evaluation["validation_start"])
    assert 0 <= evaluation["accuracy"] <= 1
    assert evaluation["roc_auc"] is None or 0 <= evaluation["roc_auc"] <= 1
    assert set(evaluation["baseline"]) >= {
        "accuracy",
        "precision",
        "recall",
        "f1",
        "roc_auc",
        "confusion_matrix",
    }
    assert len(evaluation["confusion_matrix"]) == 2
    assert len(evaluation["confusion_matrix"][0]) == 2
    assert sum(churn["risk_counts"].values()) == churn["customer_count"]
    assert churn["predictions"]
    assert all(row["explanation"] for row in churn["predictions"])
    assert churn["recommendations"]
    assert all(0 <= row["risk_percent"] <= 100 for row in churn["predictions"])

    with app.app_context():
        from datavista.analytics import dataset_sales_frame

        frame = dataset_sales_frame(dataset_id)
        sales = _usable_sales(frame)
        activity = frame.copy()
        activity["order_date"] = pd.to_datetime(activity["order_date"], errors="coerce")
        snapshot = pd.Timestamp("2024-06-15")
        features = _churn_features_at(sales, snapshot, activity)
        customer = features.loc["active-0"]
        assert customer["lifetime_order_count"] >= 10
        assert customer["average_order_value"] > 0
        assert customer["median_interpurchase_days"] > 0
        assert customer["cancellation_rate_180d"] > 0
        assert customer["return_rate_180d"] > 0


def test_churn_features_ignore_orders_after_snapshot(app):
    dataset_id = _eligible_churn_dataset(app)
    with app.app_context():
        from datavista.analytics import dataset_sales_frame

        frame = dataset_sales_frame(dataset_id)
        sales = _usable_sales(frame)
        snapshot = pd.Timestamp("2024-06-15")
        activity = frame.copy()
        activity["order_date"] = pd.to_datetime(activity["order_date"], errors="coerce")
        before = _churn_features_at(sales, snapshot, activity)
        mutated = sales.copy()
        future_rows = mutated["order_date"] > snapshot
        mutated.loc[future_rows, "revenue"] = 1_000_000
        after = _churn_features_at(mutated, snapshot, activity)

    pd.testing.assert_frame_equal(before, after)


def test_churn_with_one_outcome_class_does_not_produce_scores(app):
    dataset_id = _eligible_churn_dataset(app, churn_customer_count=0)

    with app.app_context():
        churn = customer_churn_prediction(dataset_id)

    assert churn["status"] == "insufficient_class_variation"
    assert churn["predictions"] == []
    assert churn["evaluation"] is None
    assert (
        churn["eligibility"]["training_class_counts"]["inactive_proxy"] == 0
    )


def test_ml_page_and_what_if_simulator_keep_scenario_separate(app):
    dataset_id, user_id = _long_dataset(app)
    client, headers = _authenticated_client(app, user_id)
    page = client.get(f"/machine-learning?dataset_id={dataset_id}")
    assert b"Sales forecast &amp; demand intelligence" in page.data
    assert b'id="forecast-horizon"' in page.data
    assert b'id="forecast-granularity"' in page.data
    assert b"HYPOTHETICAL" in page.data

    with app.app_context():
        before_count = ImportedSale.query.filter_by(dataset_import_id=dataset_id).count()
    response = client.post(
        "/api/ml/simulate",
        json={
            "dataset_id": dataset_id,
            "growth_percent": 20,
            "discount_percent": 10,
            "marketing_budget": 100,
        },
        headers=headers,
    )

    assert response.status_code == 200
    data = response.get_json()
    assert data["hypothetical"] is True
    assert data["status"] == "ready"
    actual = data["actual_baseline"]
    scenario = data["scenario"]
    assert scenario["order_volume"] == round(actual["orders"] * 1.2, 1)
    assert scenario["average_order_value"] == round(actual["average_order_value"] * 0.9, 2)
    assert scenario["estimated_profit"] is not None
    assert scenario["estimated_profit"] == round(
        scenario["estimated_revenue"]
        - scenario["order_volume"]
        * (actual["revenue"] - actual["profit"])
        / actual["orders"]
        - 100,
        2,
    )
    with app.app_context():
        assert ImportedSale.query.filter_by(dataset_import_id=dataset_id).count() == before_count

    invalid = client.post(
        "/api/ml/simulate",
        json={
            "dataset_id": dataset_id,
            "growth_percent": 101,
            "discount_percent": 10,
            "marketing_budget": 100,
        },
        headers=headers,
    )
    assert invalid.status_code == 400
    assert client.post(
        "/api/ml/simulate",
        json={
            "dataset_id": dataset_id,
            "growth_percent": 0,
            "discount_percent": 10,
            "marketing_budget": 100,
        },
    ).status_code == 400


def test_short_dataset_does_not_fabricate_forecast_or_churn_model(app):
    with app.app_context():
        dataset = DatasetImport(
            dataset_name="Short history test",
            dataset_type="csv",
            status="completed",
            is_synthetic=False,
            records_imported=1,
        )
        db.session.add(dataset)
        db.session.flush()
        db.session.add(
            _transaction(
                dataset.id,
                1,
                "short-order",
                "short-customer",
                "short-product",
                date(2024, 1, 1),
                100,
            )
        )
        db.session.commit()
        forecast = sales_forecast(dataset.id)
        churn = customer_churn_prediction(dataset.id)
        segments = customer_segments(dataset.id)
        scenario = what_if_scenario(dataset.id, 0, 0, 0)

    assert forecast["status"] == "insufficient_history"
    assert forecast["history_days"] == 1
    assert forecast["required_history_days"] == 455
    assert forecast["forecast"] == []
    assert churn["status"] == "insufficient_representative_history"
    assert churn["predictions"] == []
    assert segments["model"]["status"] == "insufficient_customers"
    assert scenario["hypothetical"] is True
    assert scenario["profit_available"] is True
