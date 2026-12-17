"""Forecasting, customer ML, churn evaluation, and hypothetical simulation."""

from math import ceil, sqrt

import numpy as np
import pandas as pd
from flask import current_app
from sklearn.cluster import KMeans
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    mean_absolute_error,
    mean_squared_error,
    precision_score,
    recall_score,
    roc_auc_score,
    silhouette_score,
)
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .analytics import dataset_sales_frame
from .extensions import db
from .financials import has_complete_profit_inputs
from .models import DatasetImport

_CANCELLED = {"canceled", "cancelled"}
_RETURNED = {"returned", "refunded", "refund"}
_LAG_DAYS = (1, 7, 14, 28)
_FORECAST_FEATURES = (
    [f"lag_{days}" for days in _LAG_DAYS]
    + ["mean_7d", "mean_28d", "day_of_week", "day_of_month", "month", "time_index"]
)
_FORECAST_MIN_HISTORY_DAYS = {7: 90, 30: 180, 90: 455}
_FORECAST_MIN_FOREST_TRAINING_DAYS = 180
_FORECAST_MIN_PRODUCT_ACTIVE_DAYS = 30
_CHURN_FEATURES = (
    "recency_days",
    "frequency_90d",
    "frequency_180d",
    "monetary_90d",
    "monetary_180d",
    "tenure_days",
    "lifetime_order_count",
    "average_order_value",
    "median_interpurchase_days",
    "cancellation_rate_180d",
    "return_rate_180d",
)
_CHURN_LABEL_HORIZON_DAYS = 90
_CHURN_FEATURE_LOOKBACK_DAYS = 180
_CHURN_MIN_CUSTOMERS = 30
_CHURN_MIN_REPEAT_CUSTOMERS = 20
_CHURN_MIN_HISTORY_DAYS = 365


def _round(value, digits=2):
    if value is None or not np.isfinite(float(value)):
        return None
    return round(float(value), digits)


def _dataset_frame(dataset_id):
    dataset = db.session.get(DatasetImport, dataset_id)
    if dataset is None or dataset.status != "completed" or dataset.is_synthetic:
        return None, None
    return dataset, dataset_sales_frame(dataset_id)


def _usable_sales(frame):
    if frame is None or frame.empty:
        return pd.DataFrame()
    sales = frame.copy()
    status = sales["status"].fillna("").astype(str).str.strip().str.lower()
    sales = sales.loc[~status.isin(_CANCELLED | _RETURNED)].copy()
    sales["order_date"] = pd.to_datetime(sales["order_date"], errors="coerce")
    sales["revenue"] = pd.to_numeric(sales["revenue"], errors="coerce")
    sales = sales.dropna(subset=["order_date", "revenue", "order_key"])
    sales["revenue"] = sales["revenue"].astype(float)
    return sales


def _daily_series(sales, column, aggregation="sum"):
    if sales.empty:
        return pd.Series(dtype=float, name=column)
    if aggregation == "orders":
        daily = sales.groupby(sales["order_date"].dt.normalize())["order_key"].nunique()
    else:
        daily = sales.groupby(sales["order_date"].dt.normalize())[column].sum()
    dates = pd.date_range(daily.index.min(), daily.index.max(), freq="D")
    return daily.reindex(dates, fill_value=0).astype(float).rename(column)


def _forecast_features(series):
    features = pd.DataFrame(index=series.index)
    for days in _LAG_DAYS:
        features[f"lag_{days}"] = series.shift(days)
    shifted = series.shift(1)
    features["mean_7d"] = shifted.rolling(7, min_periods=7).mean()
    features["mean_28d"] = shifted.rolling(28, min_periods=28).mean()
    features["day_of_week"] = series.index.day_of_week
    features["day_of_month"] = series.index.day
    features["month"] = series.index.month
    features["time_index"] = np.arange(len(series), dtype=float)
    return features.dropna()


def _future_feature_row(history, target_date):
    row = {f"lag_{days}": float(history.iloc[-days]) for days in _LAG_DAYS}
    row.update(
        {
            "mean_7d": float(history.iloc[-7:].mean()),
            "mean_28d": float(history.iloc[-28:].mean()),
            "day_of_week": target_date.day_of_week,
            "day_of_month": target_date.day,
            "month": target_date.month,
            "time_index": float(len(history)),
        }
    )
    return pd.DataFrame([row], columns=_FORECAST_FEATURES)


def _period_series(values, index, granularity):
    daily = pd.Series(np.asarray(values, dtype=float), index=pd.DatetimeIndex(index))
    if granularity == "weekly":
        return daily.resample("W-SUN").sum()
    if granularity == "monthly":
        return daily.resample("MS").sum()
    return daily


def _regression_metrics(actual, predicted):
    actual = np.asarray(actual, dtype=float)
    predicted = np.asarray(predicted, dtype=float)
    positive = actual > 0
    mape = (
        float(np.mean(np.abs((actual[positive] - predicted[positive]) / actual[positive])) * 100)
        if positive.any()
        else None
    )
    return {
        "mae": _round(mean_absolute_error(actual, predicted)),
        "rmse": _round(sqrt(mean_squared_error(actual, predicted))),
        "mape_percent": _round(mape, 1),
        "mape_eligible_periods": int(positive.sum()),
        "validation_periods": int(len(actual)),
    }


def _fit_random_forest(history):
    features = _forecast_features(history)
    model = RandomForestRegressor(
        n_estimators=100,
        min_samples_leaf=2,
        max_features=0.8,
        random_state=42,
        n_jobs=1,
    )
    model.fit(features, history.reindex(features.index))
    return model


def _recursive_forecast(history, horizon, model_id):
    model = (
        _fit_random_forest(history)
        if model_id == "random_forest"
        else None
    )
    values = []
    working_history = history.copy()
    dates = pd.date_range(
        working_history.index[-1] + pd.Timedelta(days=1),
        periods=horizon,
        freq="D",
    )
    for forecast_date in dates:
        if model_id == "seasonal_naive_7d":
            value = float(working_history.iloc[-7])
        elif model_id == "rolling_mean_7d":
            value = float(working_history.iloc[-7:].mean())
        else:
            row = _future_feature_row(working_history, forecast_date)
            value = float(model.predict(row)[0])
        value = max(0.0, value)
        values.append(value)
        working_history.loc[forecast_date] = value
    return pd.Series(values, index=dates, dtype=float)


def _period_points(actual, predicted, granularity, lower=None, upper=None):
    actual_periods = _period_series(actual.to_numpy(), actual.index, granularity)
    predicted_periods = _period_series(predicted.to_numpy(), predicted.index, granularity)
    lower_periods = (
        _period_series(lower.to_numpy(), lower.index, granularity)
        if lower is not None
        else None
    )
    upper_periods = (
        _period_series(upper.to_numpy(), upper.index, granularity)
        if upper is not None
        else None
    )
    return [
        {
            "date": day.date().isoformat(),
            "actual": _round(actual_periods.get(day)),
            "predicted": _round(predicted_periods.get(day)),
            "lower": _round(lower_periods.get(day)) if lower_periods is not None else None,
            "upper": _round(upper_periods.get(day)) if upper_periods is not None else None,
        }
        for day in actual_periods.index.union(predicted_periods.index).sort_values()
    ]


def _forecast_series(series, horizon, granularity):
    required_history = _FORECAST_MIN_HISTORY_DAYS[horizon]
    if len(series) < required_history:
        return {
            "status": "insufficient_history",
            "message": (
                f"A {horizon}-day forecast requires at least {required_history} "
                "calendar days of observed history for model selection and a separate test window."
            ),
            "history_days": int(len(series)),
            "required_history_days": required_history,
            "models": [],
            "validation": [],
            "forecast": [],
            "uncertainty": {
                "supported": False,
                "message": "Insufficient history for a forecast or uncertainty estimate.",
            },
        }

    validation_start_index = len(series) - 2 * horizon
    test_start_index = len(series) - horizon
    validation_history = series.iloc[:validation_start_index]
    validation_actual = series.iloc[
        validation_start_index:test_start_index
    ]
    test_history = series.iloc[:test_start_index]
    test_actual = series.iloc[test_start_index:]
    candidate_ids = ["seasonal_naive_7d", "rolling_mean_7d"]
    if len(_forecast_features(validation_history)) >= _FORECAST_MIN_FOREST_TRAINING_DAYS:
        candidate_ids.append("random_forest")

    model_labels = {
        "seasonal_naive_7d": "7-day seasonal naive",
        "rolling_mean_7d": "7-day rolling mean",
        "random_forest": "Random forest",
    }
    validation_predictions = {}
    validation_rmse = {}
    for model_id in candidate_ids:
        prediction = _recursive_forecast(
            validation_history, horizon, model_id
        )
        score = sqrt(
            mean_squared_error(validation_actual.to_numpy(), prediction.to_numpy())
        )
        if np.isfinite(score):
            validation_predictions[model_id] = prediction
            validation_rmse[model_id] = float(score)
    candidate_ids = [
        model_id for model_id in candidate_ids if model_id in validation_rmse
    ]
    if not candidate_ids:
        return {
            "status": "invalid_data",
            "message": (
                "No forecast candidate produced a finite validation error; "
                "predictions are withheld."
            ),
            "history_days": int(len(series)),
            "required_history_days": required_history,
            "models": [],
            "validation": [],
            "forecast": [],
            "uncertainty": {
                "supported": False,
                "message": "No candidate passed chronological validation.",
            },
        }
    selected_id = min(candidate_ids, key=validation_rmse.get)

    models = []
    test_predictions = {}
    for model_id in candidate_ids:
        prediction = _recursive_forecast(test_history, horizon, model_id)
        test_predictions[model_id] = prediction
        test_actual_periods = _period_series(
            test_actual.to_numpy(), test_actual.index, granularity
        )
        prediction_periods = _period_series(
            prediction.to_numpy(), prediction.index, granularity
        )
        models.append(
            {
                "model": model_id,
                "label": model_labels[model_id],
                "selection_validation_rmse": _round(validation_rmse[model_id]),
                **_regression_metrics(test_actual_periods, prediction_periods),
            }
        )

    future = _recursive_forecast(series, horizon, selected_id)
    selected_validation = validation_predictions[selected_id]
    validation_actual_periods = _period_series(
        validation_actual.to_numpy(), validation_actual.index, granularity
    )
    validation_prediction_periods = _period_series(
        selected_validation.to_numpy(), selected_validation.index, granularity
    )
    period_residuals = (validation_actual_periods - validation_prediction_periods).abs()
    min_residual_periods = 20 if granularity == "daily" else 5
    if len(period_residuals) >= min_residual_periods:
        error_quantile = float(period_residuals.quantile(0.9))
        future_periods = _period_series(future.to_numpy(), future.index, granularity)
        lower_periods = (future_periods - error_quantile).clip(lower=0)
        upper_periods = future_periods + error_quantile
        uncertainty = {
            "supported": True,
            "method": (
                "Empirical 90th percentile of absolute chronological validation "
                f"errors aggregated at {granularity} grain; an error band, not a "
                "guaranteed prediction interval."
            ),
            "error_quantile": _round(error_quantile),
        }
        forecast_points = [
            {
                "date": day.date().isoformat(),
                "predicted": _round(value),
                "lower": _round(lower_periods.loc[day]),
                "upper": _round(upper_periods.loc[day]),
            }
            for day, value in future_periods.items()
        ]
    else:
        uncertainty = {
            "supported": False,
            "message": (
                f"At least {min_residual_periods} chronological validation "
                f"periods are required for an empirical {granularity} error band."
            ),
        }
        forecast_points = [
            {"date": day.date().isoformat(), "predicted": _round(value)}
            for day, value in _period_series(
                future.to_numpy(), future.index, granularity
            ).items()
        ]

    validation_points = _period_points(
        validation_actual,
        selected_validation,
        granularity,
    )
    return {
        "status": "ready",
        "history_days": int(len(series)),
        "required_history_days": required_history,
        "selection_window": {
            "start": validation_actual.index[0].date().isoformat(),
            "end": validation_actual.index[-1].date().isoformat(),
            "days": int(len(validation_actual)),
            "method": "Earlier recursive chronological window used only for model selection.",
        },
        "test_window": {
            "start": test_actual.index[0].date().isoformat(),
            "end": test_actual.index[-1].date().isoformat(),
            "days": int(len(test_actual)),
            "method": "Later untouched recursive holdout; no test outcomes used to select the model.",
        },
        "models": models,
        "selected_model": selected_id,
        "validation": validation_points,
        "forecast": forecast_points,
        "daily_forecast": [
            {"date": day.date().isoformat(), "predicted": _round(value)}
            for day, value in future.items()
        ],
        "uncertainty": uncertainty,
        "selection_rmse": _round(validation_rmse[selected_id]),
    }


def _product_demand_forecasts(sales, horizon, granularity):
    if sales.empty or sales["quantity"].isna().any() or sales["quantity"].lt(0).any():
        return {
            "status": "unavailable",
            "message": _quantity_unavailable_reason(sales),
            "products": [],
            "excluded_products": 0,
        }
    demand_sales = sales.loc[sales["quantity"] > 0]
    if demand_sales.empty:
        return {
            "status": "insufficient_history",
            "message": "No positive product-unit sales are available for demand forecasting.",
            "products": [],
            "excluded_products": 0,
        }
    products = (
        demand_sales.loc[
            demand_sales["product_key"].notna()
            & demand_sales["product_key"].astype(str).str.strip().ne("")
        ]
        .groupby("product_key")
        .agg(
            product_name=("product_name", "first"),
            total_units=("quantity", "sum"),
            active_days=("order_date", lambda values: values.dt.normalize().nunique()),
        )
        .sort_values(["total_units", "product_name"], ascending=[False, True])
        .head(10)
    )
    result = []
    excluded = 0
    for product_key, product in products.iterrows():
        product_sales = demand_sales.loc[demand_sales["product_key"] == product_key]
        product_series = _daily_series(product_sales, "quantity")
        if (
            int(product["active_days"]) < _FORECAST_MIN_PRODUCT_ACTIVE_DAYS
            or len(product_series) < _FORECAST_MIN_HISTORY_DAYS[horizon]
        ):
            excluded += 1
            continue
        forecast = _forecast_series(product_series, horizon, granularity)
        if forecast["status"] != "ready":
            excluded += 1
            continue
        result.append(
            {
                "product_id": str(product_key),
                "product_name": str(product["product_name"]),
                "historical_active_days": int(product["active_days"]),
                "selected_model": forecast["selected_model"],
                "forecast_units": _round(
                    sum(item["predicted"] for item in forecast["forecast"])
                ),
                "uncertainty": forecast["uncertainty"],
                "forecast": forecast["forecast"],
            }
        )
    return {
        "status": "ready" if result else "insufficient_history",
        "message": (
            "Product forecasts use the same tenant dataset and eligibility rules; "
            "only the ten highest-volume products with sufficient history are included."
            if result
            else "No product has enough active selling days and history for a demand forecast."
        ),
        "products": result,
        "excluded_products": excluded,
    }


def _quantity_unavailable_reason(sales):
    if sales.empty or sales["quantity"].isna().all():
        return "Product quantities are not available in this dataset."
    if sales["quantity"].isna().any():
        return "Product quantities contain missing values; unit forecasts are withheld."
    if sales["quantity"].lt(0).any():
        return "Product quantities contain negative adjustments; unit forecasts are withheld."
    return "Product quantities are not available in this dataset."


def sales_forecast(dataset_id, horizon_days=90, granularity="daily"):
    if horizon_days not in _FORECAST_MIN_HISTORY_DAYS:
        raise ValueError("horizon_days must be one of 7, 30, or 90.")
    if granularity not in {"daily", "weekly", "monthly"}:
        raise ValueError("granularity must be daily, weekly, or monthly.")

    dataset, frame = _dataset_frame(dataset_id)
    if dataset is None:
        return None
    sales = _usable_sales(frame)
    if not sales.empty:
        sales["order_date"] = sales["order_date"].dt.normalize()
        sales["quantity"] = pd.to_numeric(sales["quantity"], errors="coerce")
        sales["quantity"] = sales["quantity"].where(np.isfinite(sales["quantity"]))
    invalid_revenue_rows = (
        int((~np.isfinite(sales["revenue"])).sum()) if not sales.empty else 0
    )
    if invalid_revenue_rows:
        return {
            "status": "invalid_data",
            "message": (
                "Forecasting is withheld because eligible sales include non-finite "
                "revenue values."
            ),
            "dataset": dataset.dataset_name,
            "invalid_revenue_rows": invalid_revenue_rows,
            "models": [],
            "forecast": [],
            "validation": [],
            "horizons": [],
        }
    currency = "BRL" if dataset.dataset_type == "olist" else None
    history_start = sales["order_date"].min() if not sales.empty else None
    history_end = sales["order_date"].max() if not sales.empty else None
    revenue_series = _daily_series(sales, "revenue")
    order_series = _daily_series(sales, "order_key", "orders")
    quantity_available = (
        not sales.empty
        and sales["quantity"].notna().all()
        and not sales["quantity"].lt(0).any()
    )
    quantity_series = (
        _daily_series(sales.dropna(subset=["quantity"]), "quantity")
        if quantity_available
        else pd.Series(dtype=float, name="quantity")
    )
    series_results = {
        "revenue": _forecast_series(revenue_series, horizon_days, granularity),
        "orders": _forecast_series(order_series, horizon_days, granularity),
        "units": (
            _forecast_series(quantity_series, horizon_days, granularity)
            if quantity_available
            else {
                "status": "unavailable",
                "message": _quantity_unavailable_reason(sales),
                "history_days": 0,
                "required_history_days": _FORECAST_MIN_HISTORY_DAYS[horizon_days],
                "models": [],
                "validation": [],
                "forecast": [],
                "uncertainty": {
                    "supported": False,
                    "message": "Product quantity data is unavailable.",
                },
            }
        ),
    }
    revenue_result = series_results["revenue"]
    if revenue_result["status"] != "ready":
        return {
            "status": revenue_result["status"],
            "message": revenue_result["message"],
            "dataset": dataset.dataset_name,
            "currency": currency,
            "horizon_days": horizon_days,
            "granularity": granularity,
            "history_days": int(len(revenue_series)),
            "required_history_days": revenue_result["required_history_days"],
            "series": series_results,
            "product_demand": {
                "status": "insufficient_history",
                "products": [],
                "excluded_products": 0,
            },
            "models": [],
            "forecast": [],
            "validation": [],
            "horizons": [],
        }

    daily_revenue_forecast = revenue_result["daily_forecast"]
    horizons = [
        {
            "days": days,
            "estimated_revenue": _round(
                sum(item["predicted"] for item in daily_revenue_forecast[:days])
            ),
        }
        for days in (7, 30, 90)
        if len(daily_revenue_forecast) >= days
    ]
    product_demand = _product_demand_forecasts(
        sales, horizon_days, granularity
    )
    return {
        "status": "ready",
        "dataset": dataset.dataset_name,
        "currency": currency,
        "history_days": int(len(revenue_series)),
        "history_start": history_start.date().isoformat(),
        "history_end": history_end.date().isoformat(),
        "horizon_days": horizon_days,
        "granularity": granularity,
        "series": series_results,
        "product_demand": product_demand,
        "validation": revenue_result["validation"],
        "validation_window": revenue_result["test_window"],
        "selection_window": revenue_result["selection_window"],
        "mape_note": (
            "MAPE is calculated only for periods with positive actual values; "
            "zero and negative actual periods are excluded and counted."
        ),
        "models": revenue_result["models"],
        "selected_model": revenue_result["selected_model"],
        "horizons": horizons,
        "forecast": revenue_result["forecast"],
        "forecast_method": (
            "Models are selected on an earlier recursive validation window, compared "
            "on a separate later recursive holdout, and refit on all observed history. "
            "Negative point forecasts are clipped to zero."
        ),
        "history_note": (
            "Missing calendar dates are filled with zero sales or demand; this assumes "
            "no rows on a date means no activity rather than incomplete data capture."
        ),
    }


def _customer_rfm(sales):
    purchases = sales.loc[
        sales["customer_key"].notna() & sales["customer_key"].ne("")
    ]
    if purchases.empty:
        return pd.DataFrame(), None
    as_of = purchases["order_date"].max().normalize()
    rfm = (
        purchases.groupby("customer_key")
        .agg(
            first_purchase=("order_date", "min"),
            last_purchase=("order_date", "max"),
            frequency=("order_key", "nunique"),
            monetary=("revenue", "sum"),
        )
        .reset_index()
    )
    rfm["recency_days"] = (as_of - rfm["last_purchase"].dt.normalize()).dt.days
    rfm["tenure_days"] = (as_of - rfm["first_purchase"].dt.normalize()).dt.days
    return rfm, as_of


def _segment_label(row, champion_spend):
    recency = int(row.recency_days)
    frequency = int(row.frequency)
    if recency > 180:
        return "Lost customers"
    if recency > 60:
        return "At-risk customers"
    if recency <= 30 and frequency >= 4 and row.monetary >= champion_spend:
        return "Champions"
    if recency <= 60 and frequency >= 3:
        return "Loyal customers"
    if recency <= 60 and frequency >= 2:
        return "Potential loyalists"
    if recency <= 30 and frequency == 1:
        return "New customers"
    if recency <= 60:
        return "Potential loyalists"
    return "At-risk customers"


def customer_segments(dataset_id):
    dataset, frame = _dataset_frame(dataset_id)
    if dataset is None:
        return None
    sales = _usable_sales(frame)
    rfm, as_of = _customer_rfm(sales)
    if rfm.empty:
        return {
            "status": "no_customer_data",
            "dataset": dataset.dataset_name,
            "currency": "BRL" if dataset.dataset_type == "olist" else None,
            "as_of": None,
            "customers": [],
            "segment_counts": {},
            "model": {
                "status": "unavailable",
                "message": "Customer identifiers and purchases are required.",
                "silhouette_score": None,
            },
        }

    champion_spend = float(rfm["monetary"].quantile(0.75))
    rfm["segment"] = rfm.apply(
        lambda row: _segment_label(row, champion_spend), axis=1
    )
    unique_features = rfm[["recency_days", "frequency", "monetary"]].astype(float)
    unique_features["recency_days"] = np.log1p(unique_features["recency_days"])
    unique_features["frequency"] = np.log1p(unique_features["frequency"])
    unique_features["monetary"] = np.sign(unique_features["monetary"]) * np.log1p(
        np.abs(unique_features["monetary"])
    )
    scaler = StandardScaler()
    scaled = scaler.fit_transform(unique_features)
    unique_vectors = np.unique(scaled, axis=0)
    cluster = None
    silhouette = None
    if len(rfm) >= 6 and len(unique_vectors) >= 2:
        cluster_count = min(4, max(2, len(rfm) // 3), len(unique_vectors))
        cluster_model = KMeans(
            n_clusters=cluster_count,
            n_init=10,
            random_state=42,
        )
        cluster = cluster_model.fit_predict(scaled)
        unique_clusters = np.unique(cluster)
        if 1 < len(unique_clusters) < len(rfm):
            silhouette = float(silhouette_score(scaled, cluster))
        model_status = "trained"
        model_message = "K-Means fitted to log-scaled RFM features; segments are rule-labeled from observed RFM values."
    else:
        cluster = np.full(len(rfm), -1)
        model_status = "insufficient_customers"
        model_message = "RFM values are shown, but K-Means requires at least six customers with distinct feature profiles."

    rfm["cluster"] = cluster
    rfm["first_purchase"] = rfm["first_purchase"].dt.date.astype(str)
    rfm["last_purchase"] = rfm["last_purchase"].dt.date.astype(str)
    order_segments = [
        "Champions",
        "Loyal customers",
        "Potential loyalists",
        "New customers",
        "At-risk customers",
        "Lost customers",
    ]
    counts = rfm["segment"].value_counts()
    return {
        "status": "ready",
        "dataset": dataset.dataset_name,
        "currency": "BRL" if dataset.dataset_type == "olist" else None,
        "as_of": as_of.date().isoformat(),
        "customer_count": int(len(rfm)),
        "segment_counts": {
            segment: int(counts.get(segment, 0)) for segment in order_segments
        },
        "model": {
            "algorithm": "K-Means",
            "status": model_status,
            "clusters": int(len(np.unique(cluster[cluster >= 0]))),
            "silhouette_score": _round(silhouette, 3),
            "evaluated_customers": int(len(rfm)),
            "message": model_message,
        },
        "rfm": {
            "recency_days": "Days since last non-canceled purchase as of the dataset's latest order date.",
            "frequency": "Distinct non-canceled orders.",
            "monetary": "Sum of non-canceled order-item revenue; currency is not inferred for CSV.",
            "segment_rules": {
                "Champions": "Recency ≤30 days, frequency ≥4, and monetary value at or above the 75th percentile.",
                "Loyal customers": "Recency ≤60 days and frequency ≥3.",
                "Potential loyalists": "Recency ≤60 days and frequency 1–2 after new-customer rules.",
                "New customers": "One order and recency ≤30 days.",
                "At-risk customers": "Recency 61–180 days.",
                "Lost customers": "Recency greater than 180 days.",
            },
        },
        "customers": [
            {
                "customer_id": str(row.customer_key),
                "recency_days": int(row.recency_days),
                "frequency": int(row.frequency),
                "monetary": _round(row.monetary),
                "segment": row.segment,
                "cluster": int(row.cluster) if row.cluster >= 0 else None,
            }
            for row in rfm.sort_values(
                ["recency_days", "frequency", "monetary"],
                ascending=[True, False, False],
            ).head(100).itertuples(index=False)
        ],
    }


def _activity_orders_at(activity, snapshot):
    if activity is None or activity.empty:
        return pd.DataFrame(columns=["customer_key", "order_key", "order_date", "status_kind"])
    past = activity.loc[activity["order_date"] <= snapshot].copy()
    past = past.loc[
        past["customer_key"].notna()
        & past["customer_key"].astype(str).str.strip().ne("")
        & past["order_key"].notna()
    ]
    if past.empty:
        return pd.DataFrame(columns=["customer_key", "order_key", "order_date", "status_kind"])

    def status_kind(value):
        normalized = (
            "" if pd.isna(value) else str(value)
        ).strip().lower().replace("-", " ").replace("_", " ")
        if normalized in _CANCELLED or any(word.startswith("cancel") for word in normalized.split()):
            return "cancelled"
        if normalized in _RETURNED or any(
            word.startswith(("return", "refund")) for word in normalized.split()
        ):
            return "returned"
        return "active"

    past["status_kind"] = past["status"].map(status_kind)
    priority = {"active": 0, "returned": 1, "cancelled": 2}
    past["_status_priority"] = past["status_kind"].map(priority)
    return (
        past.sort_values("_status_priority")
        .drop_duplicates(["customer_key", "order_key"], keep="last")
        [["customer_key", "order_key", "order_date", "status_kind"]]
    )


def _churn_features_at(sales, snapshot, activity=None):
    past = sales.loc[sales["order_date"] <= snapshot]
    past = past.loc[
        past["customer_key"].notna()
        & past["customer_key"].astype(str).str.strip().ne("")
    ]
    if past.empty:
        return pd.DataFrame(columns=_CHURN_FEATURES)

    order_sales = (
        past.groupby(["customer_key", "order_key"], as_index=False)
        .agg(order_date=("order_date", "min"), order_revenue=("revenue", "sum"))
        .sort_values(["customer_key", "order_date", "order_key"])
    )
    features = order_sales.groupby("customer_key").agg(
        first_purchase=("order_date", "min"),
        last_purchase=("order_date", "max"),
        lifetime_order_count=("order_key", "nunique"),
        average_order_value=("order_revenue", "mean"),
    )
    features["recency_days"] = (
        snapshot - features["last_purchase"].dt.normalize()
    ).dt.days
    features["tenure_days"] = (
        snapshot - features["first_purchase"].dt.normalize()
    ).dt.days
    interval_medians = {}
    for customer_key, group in order_sales.groupby("customer_key", sort=False):
        gaps = (
            group["order_date"]
            .sort_values()
            .diff()
            .dt.total_seconds()
            .div(86400)
            .dropna()
        )
        interval_medians[customer_key] = float(gaps.median()) if not gaps.empty else 0.0
    features["median_interpurchase_days"] = pd.Series(interval_medians).reindex(
        features.index
    ).fillna(0)

    for window in (90, 180):
        window_sales = past.loc[
            past["order_date"] > snapshot - pd.Timedelta(days=window)
        ]
        if window_sales.empty:
            features[f"frequency_{window}d"] = 0
            features[f"monetary_{window}d"] = 0.0
        else:
            aggregates = window_sales.groupby("customer_key").agg(
                frequency=("order_key", "nunique"),
                monetary=("revenue", "sum"),
            )
            features[f"frequency_{window}d"] = (
                aggregates["frequency"].reindex(features.index).fillna(0)
            )
            features[f"monetary_{window}d"] = (
                aggregates["monetary"].reindex(features.index).fillna(0)
            )

    features["lifetime_order_count"] = features["lifetime_order_count"].astype(float)
    order_activity = _activity_orders_at(activity, snapshot)
    recent_activity = order_activity.loc[
        order_activity["order_date"] > snapshot - pd.Timedelta(days=180)
    ]
    if recent_activity.empty:
        features["cancellation_rate_180d"] = 0.0
        features["return_rate_180d"] = 0.0
    else:
        activity_counts = recent_activity.groupby("customer_key").agg(
            attempts=("order_key", "nunique"),
            cancelled=("status_kind", lambda values: int(values.eq("cancelled").sum())),
            returned=("status_kind", lambda values: int(values.eq("returned").sum())),
        )
        attempts = activity_counts["attempts"].replace(0, np.nan)
        features["cancellation_rate_180d"] = (
            activity_counts["cancelled"].div(attempts).reindex(features.index).fillna(0)
        )
        features["return_rate_180d"] = (
            activity_counts["returned"].div(attempts).reindex(features.index).fillna(0)
        )
    return features[list(_CHURN_FEATURES)].replace([np.inf, -np.inf], np.nan).fillna(0).astype(float)


def _churn_training_samples(sales, activity=None):
    if sales.empty:
        return pd.DataFrame()
    first_date = sales["order_date"].min().normalize()
    last_date = sales["order_date"].max().normalize()
    snapshot_start = first_date + pd.Timedelta(days=_CHURN_FEATURE_LOOKBACK_DAYS)
    snapshot_end = last_date - pd.Timedelta(days=90)
    if snapshot_start > snapshot_end:
        return pd.DataFrame()

    samples = []
    for snapshot in pd.date_range(snapshot_start, snapshot_end, freq="30D"):
        features = _churn_features_at(sales, snapshot, activity)
        future = sales.loc[
            (sales["order_date"] > snapshot)
            & (sales["order_date"] <= snapshot + pd.Timedelta(days=90)),
            "customer_key",
        ]
        future = future.loc[
            future.notna() & future.astype(str).str.strip().ne("")
        ]
        future_customers = set(future.unique())
        features["churned"] = ~features.index.isin(future_customers)
        features["snapshot"] = snapshot
        samples.append(features.reset_index(names="customer_key"))
    if not samples:
        return pd.DataFrame()
    return pd.concat(samples, ignore_index=True)


def _classification_metrics(actual, predicted, probabilities):
    actual = np.asarray(actual, dtype=int)
    predicted = np.asarray(predicted, dtype=int)
    probabilities = np.asarray(probabilities, dtype=float)
    auc = (
        float(roc_auc_score(actual, probabilities))
        if len(np.unique(actual)) == 2
        else None
    )
    return {
        "accuracy": _round(accuracy_score(actual, predicted), 3),
        "precision": _round(
            precision_score(actual, predicted, zero_division=0), 3
        ),
        "recall": _round(recall_score(actual, predicted, zero_division=0), 3),
        "f1": _round(f1_score(actual, predicted, zero_division=0), 3),
        "roc_auc": _round(auc, 3),
        "confusion_matrix": confusion_matrix(
            actual, predicted, labels=[0, 1]
        ).tolist(),
    }


def _insufficient_churn_result(base, status, message, diagnostics):
    return {
        **base,
        "status": status,
        "message": message,
        "eligibility": diagnostics,
        "evaluation": None,
        "customer_count": diagnostics["identified_customers"],
        "risk_counts": {"high": 0, "medium": 0, "low": 0},
        "predictions": [],
        "recommendations": [
            "Collect more tenant-scoped purchase history before acting on churn risk."
        ],
    }


def customer_churn_prediction(dataset_id):
    dataset, frame = _dataset_frame(dataset_id)
    if dataset is None:
        return None
    if frame is None:
        return None
    activity = frame.copy()
    if not activity.empty:
        activity["order_date"] = pd.to_datetime(
            activity["order_date"], errors="coerce"
        )
    sales = _usable_sales(frame)
    samples = _churn_training_samples(sales, activity)
    latest_date = sales["order_date"].max().normalize() if not sales.empty else None
    identified_customers = (
        int(sales.loc[
            sales["customer_key"].notna()
            & sales["customer_key"].astype(str).str.strip().ne(""),
            "customer_key",
        ].nunique())
        if not sales.empty
        else 0
    )
    order_counts = (
        sales.loc[
            sales["customer_key"].notna()
            & sales["customer_key"].astype(str).str.strip().ne("")
        ]
        .groupby("customer_key")["order_key"]
        .nunique()
        if not sales.empty
        else pd.Series(dtype=int)
    )
    repeat_customers = int(order_counts.gt(1).sum())
    history_days = (
        int((sales["order_date"].max() - sales["order_date"].min()).days)
        if not sales.empty
        else 0
    )
    base = {
        "dataset": dataset.dataset_name,
        "definition": (
            "Operational proxy for non-contractual repeat-purchase retail: a customer "
            "is labeled inactive when they make no non-canceled purchase in the next "
            "90 days. This is not confirmed churn and the 90-day horizon requires "
            "business-specific validation against purchase cadence."
        ),
        "prediction_as_of": (
            latest_date.date().isoformat() if latest_date is not None else None
        ),
        "prediction_note": (
            "Any risk score is an estimate of the stated 90-day inactivity proxy, "
            "not a confirmed customer churn event."
        ),
    }
    unique_snapshots = sorted(samples["snapshot"].unique()) if not samples.empty else []
    diagnostics = {
        "identified_customers": identified_customers,
        "repeat_purchase_customers": repeat_customers,
        "history_days": history_days,
        "historical_snapshots": len(unique_snapshots),
        "customer_snapshot_examples": int(len(samples)),
        "minimum_identified_customers": _CHURN_MIN_CUSTOMERS,
        "minimum_repeat_purchase_customers": _CHURN_MIN_REPEAT_CUSTOMERS,
        "minimum_history_days": _CHURN_MIN_HISTORY_DAYS,
    }

    if (
        identified_customers < _CHURN_MIN_CUSTOMERS
        or repeat_customers < _CHURN_MIN_REPEAT_CUSTOMERS
        or history_days < _CHURN_MIN_HISTORY_DAYS
        or len(unique_snapshots) < 5
    ):
        return _insufficient_churn_result(
            base,
            "insufficient_representative_history",
            "This dataset does not meet minimum independent-customer, repeat-purchase, and history checks. No churn model or customer risk scores were produced.",
            diagnostics,
        )

    validation_snapshot_count = max(1, ceil(len(unique_snapshots) * 0.2))
    validation_start = unique_snapshots[-validation_snapshot_count]
    train = samples.loc[
        samples["snapshot"] + pd.Timedelta(days=_CHURN_LABEL_HORIZON_DAYS)
        < validation_start
    ]
    validation = samples.loc[samples["snapshot"] >= validation_start]
    training_customer_count = int(train["customer_key"].nunique())
    validation_customer_count = int(validation["customer_key"].nunique())
    train_counts = train["churned"].astype(int).value_counts().reindex([0, 1], fill_value=0)
    validation_counts = (
        validation["churned"]
        .astype(int)
        .value_counts()
        .reindex([0, 1], fill_value=0)
    )
    diagnostics.update(
        {
            "training_customers": training_customer_count,
            "validation_customers": validation_customer_count,
            "training_class_counts": {
                "not_inactive": int(train_counts.loc[0]),
                "inactive_proxy": int(train_counts.loc[1]),
            },
            "validation_class_counts": {
                "not_inactive": int(validation_counts.loc[0]),
                "inactive_proxy": int(validation_counts.loc[1]),
            },
            "training_class_customers": {
                "not_inactive": int(
                    train.loc[~train["churned"], "customer_key"].nunique()
                ),
                "inactive_proxy": int(
                    train.loc[train["churned"], "customer_key"].nunique()
                ),
            },
            "validation_class_customers": {
                "not_inactive": int(
                    validation.loc[~validation["churned"], "customer_key"].nunique()
                ),
                "inactive_proxy": int(
                    validation.loc[validation["churned"], "customer_key"].nunique()
                ),
            },
        }
    )
    if (
        len(train) < 30
        or training_customer_count < _CHURN_MIN_REPEAT_CUSTOMERS
        or validation_customer_count < 10
        or train_counts.min() < 5
        or min(diagnostics["training_class_customers"].values()) < 5
        or min(diagnostics["validation_class_customers"].values()) < 5
    ):
        return _insufficient_churn_result(
            base,
            "insufficient_class_variation",
            "The purged chronological split lacks enough independent customers or examples from both training classes. No risk scores were produced.",
            diagnostics,
        )

    majority_class = int(train["churned"].astype(int).mode().iloc[0])
    baseline = DummyClassifier(strategy="constant", constant=majority_class)
    baseline.fit(train[list(_CHURN_FEATURES)], train["churned"].astype(int))
    baseline_prediction = baseline.predict(validation[list(_CHURN_FEATURES)])
    baseline_probability = baseline.predict_proba(
        validation[list(_CHURN_FEATURES)]
    )[:, list(baseline.classes_).index(1)] if 1 in baseline.classes_ else np.zeros(len(validation))

    if validation_counts.min() < 5:
        evaluation = {
            "validation_class_counts": {
                "not_inactive": int(validation_counts.loc[0]),
                "inactive_proxy": int(validation_counts.loc[1]),
            },
            "baseline": _classification_metrics(
                validation["churned"].astype(int),
                baseline_prediction,
                baseline_probability,
            ),
        }
        return {
            **_insufficient_churn_result(
                base,
                "insufficient_validation_class_variation",
                "The later validation window does not contain enough examples of both classes to support model evaluation. No risk scores were produced.",
                diagnostics,
            ),
            "evaluation": evaluation,
        }

    model = make_pipeline(
        StandardScaler(),
        LogisticRegression(
            class_weight="balanced",
            max_iter=1000,
            random_state=42,
        ),
    )
    model.fit(train[list(_CHURN_FEATURES)], train["churned"].astype(int))
    validation_probability = model.predict_proba(
        validation[list(_CHURN_FEATURES)]
    )[:, 1]
    validation_prediction = (validation_probability >= 0.5).astype(int)
    validation_actual = validation["churned"].astype(int).to_numpy()
    training_positive = float(train["churned"].mean())
    evaluation = {
        "method": (
            "Time-ordered 30-day customer snapshots. Training labels whose 90-day "
            "outcome windows overlap the validation start are purged; preprocessing "
            "is fitted on training snapshots only."
        ),
        "training_snapshots": int(train["snapshot"].nunique()),
        "validation_snapshots": int(validation["snapshot"].nunique()),
        "training_examples": int(len(train)),
        "validation_examples": int(len(validation)),
        "training_customers": training_customer_count,
        "validation_customers": validation_customer_count,
        "training_end": train["snapshot"].max().date().isoformat(),
        "validation_start": pd.Timestamp(validation_start).date().isoformat(),
        "label_purge_days": _CHURN_LABEL_HORIZON_DAYS,
        "validation_end": validation["snapshot"].max().date().isoformat(),
        "positive_class": "no non-canceled purchase within 90 days",
        "class_imbalance": {
            "training_positive_rate": _round(training_positive, 3),
            "training_negative_examples": int(train_counts.loc[0]),
            "training_positive_examples": int(train_counts.loc[1]),
            "validation_negative_examples": int(validation_counts.loc[0]),
            "validation_positive_examples": int(validation_counts.loc[1]),
        },
        "baseline": _classification_metrics(
            validation_actual,
            baseline_prediction,
            baseline_probability,
        ),
        **_classification_metrics(
            validation_actual,
            validation_prediction,
            validation_probability,
        ),
    }

    final_model = make_pipeline(
        StandardScaler(),
        LogisticRegression(
            class_weight="balanced",
            max_iter=1000,
            random_state=42,
        ),
    )
    final_model.fit(samples[list(_CHURN_FEATURES)], samples["churned"].astype(int))
    latest_features = _churn_features_at(sales, latest_date, activity)
    risks = final_model.predict_proba(latest_features[list(_CHURN_FEATURES)])[:, 1]
    latest_features = latest_features.assign(churn_risk=risks)
    latest_features["risk_band"] = pd.cut(
        latest_features["churn_risk"],
        bins=[-0.001, 0.4, 0.7, 1.001],
        labels=["low", "medium", "high"],
    ).astype(str)
    risk_counts = latest_features["risk_band"].value_counts()
    scaler = final_model.named_steps["standardscaler"]
    classifier = final_model.named_steps["logisticregression"]
    standardized = scaler.transform(latest_features[list(_CHURN_FEATURES)])
    contributions = pd.DataFrame(
        standardized * classifier.coef_[0],
        index=latest_features.index,
        columns=_CHURN_FEATURES,
    )
    feature_labels = {
        "recency_days": "time since last purchase",
        "frequency_90d": "90-day purchase frequency",
        "frequency_180d": "six-month purchase frequency",
        "monetary_90d": "90-day recorded spend",
        "monetary_180d": "six-month recorded spend",
        "tenure_days": "customer tenure",
        "lifetime_order_count": "lifetime order count",
        "average_order_value": "average order value",
        "median_interpurchase_days": "historical purchase interval",
        "cancellation_rate_180d": "recent cancellation rate",
        "return_rate_180d": "recent return rate",
    }
    predictions = []
    for customer_id, row in latest_features.sort_values(
        "churn_risk", ascending=False
    ).head(100).iterrows():
        row_contributions = contributions.loc[customer_id]
        top_drivers = row_contributions[row_contributions > 0].nlargest(3).index
        predictions.append(
            {
                "customer_id": str(customer_id),
                "risk_percent": _round(row.churn_risk * 100, 1),
                "risk_band": row.risk_band,
                "recency_days": int(row.recency_days),
                "orders_90d": int(row.frequency_90d),
                "orders_180d": int(row.frequency_180d),
                "explanation": [
                    feature_labels[name] for name in top_drivers
                ] or ["No single feature strongly increased this estimate."],
            }
        )
    recommendations = []
    if int(risk_counts.get("high", 0)):
        recommendations.append(
            "Review high-risk customers with recent cancellation or return activity before selecting a retention offer."
        )
    if int(risk_counts.get("medium", 0)):
        recommendations.append(
            "Test a small, measurable retention campaign for medium-risk customers and compare repeat purchase rates."
        )
    if not recommendations:
        recommendations.append(
            "Continue monitoring purchase cadence; these scores are estimates, not confirmed churn."
        )
    return {
        **base,
        "status": "ready",
        "model": "Logistic regression with standardized RFM, purchase-cycle, and order-outcome features",
        "evaluation": evaluation,
        "customer_count": int(len(latest_features)),
        "risk_counts": {
            band: int(risk_counts.get(band, 0)) for band in ("high", "medium", "low")
        },
        "thresholds": {"low": "<40%", "medium": "40–69.9%", "high": "≥70%"},
        "recommendations": recommendations,
        "predictions": predictions,
    }


def what_if_scenario(dataset_id, growth_percent, discount_percent, marketing_budget):
    dataset, frame = _dataset_frame(dataset_id)
    if dataset is None:
        return None
    sales = _usable_sales(frame)
    if sales.empty:
        return {
            "status": "no_baseline",
            "hypothetical": True,
            "message": "No non-canceled transaction history is available for the baseline.",
            "currency": "BRL" if dataset.dataset_type == "olist" else None,
        }

    end_date = sales["order_date"].max().normalize()
    start_date = end_date - pd.Timedelta(days=29)
    baseline = sales.loc[
        (sales["order_date"] >= start_date)
        & (sales["order_date"] <= end_date + pd.Timedelta(days=1) - pd.Timedelta(microseconds=1))
    ]
    if baseline.empty:
        return {
            "status": "no_baseline",
            "hypothetical": True,
            "message": "No non-canceled transactions were recorded in the latest 30-day data window.",
            "currency": "BRL" if dataset.dataset_type == "olist" else None,
        }

    order_totals = baseline.groupby("order_key")["revenue"].sum()
    orders = int(order_totals.size)
    revenue = float(baseline["revenue"].sum())
    average_order_value = revenue / orders if orders else None
    costs_available = has_complete_profit_inputs(baseline)
    actual_profit = float(baseline["profit"].sum()) if costs_available else None
    scenario_orders = orders * (1.0 + growth_percent / 100.0)
    scenario_aov = (
        average_order_value * (1.0 - discount_percent / 100.0)
        if average_order_value is not None
        else None
    )
    estimated_revenue = scenario_orders * scenario_aov if scenario_aov is not None else None
    estimated_profit = None
    if actual_profit is not None and orders and estimated_revenue is not None:
        cost_per_order = (revenue - actual_profit) / orders
        estimated_profit = estimated_revenue - scenario_orders * cost_per_order - marketing_budget

    return {
        "status": "ready",
        "hypothetical": True,
        "dataset": dataset.dataset_name,
        "currency": "BRL" if dataset.dataset_type == "olist" else None,
        "baseline_period_days": 30,
        "baseline_as_of": end_date.date().isoformat(),
        "actual_baseline": {
            "orders": orders,
            "revenue": _round(revenue),
            "average_order_value": _round(average_order_value),
            "profit": _round(actual_profit),
        },
        "inputs": {
            "sales_growth_percent": _round(growth_percent, 1),
            "discount_percent": _round(discount_percent, 1),
            "marketing_budget": _round(marketing_budget),
        },
        "scenario": {
            "order_volume": _round(scenario_orders, 1),
            "average_order_value": _round(scenario_aov),
            "estimated_revenue": _round(estimated_revenue),
            "estimated_profit": _round(estimated_profit),
        },
        "profit_available": estimated_profit is not None,
        "assumptions": [
            "The 30-day baseline is the latest 30 calendar days present in the selected dataset.",
            "Sales growth changes order volume; discount reduces average order value.",
            "Estimated variable cost per order remains at the observed baseline level.",
            "Marketing budget is subtracted once from 30-day estimated profit.",
            "Profit is unavailable unless unit costs are present for every baseline sale.",
            "This is a hypothetical scenario and is not written to the source dataset.",
        ],
    }
