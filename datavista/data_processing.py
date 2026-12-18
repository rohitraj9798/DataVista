"""CSV normalization, cleaning, profiling, and feature engineering."""

import io
import re
import zipfile
from dataclasses import dataclass
from xml.etree.ElementTree import ParseError

import numpy as np
import pandas as pd

MAX_CSV_ROWS = 100_000
MAX_XLSX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_XLSX_ZIP_ENTRIES = 4_096
PREVIEW_ROWS = 20

_ALIASES = {
    "order_id": {"order_id", "order", "transaction_id", "invoice_id"},
    "order_date": {"order_date", "date", "purchase_date", "transaction_date"},
    "customer_id": {"customer_id", "customer", "client_id"},
    "product_id": {"product_id", "sku", "item_id"},
    "product_name": {"product_name", "product", "item_name", "description"},
    "category": {"category", "product_category"},
    "region": {"region", "province", "customer_region"},
    "city": {"city", "customer_city"},
    "state": {"state", "customer_state", "state_code"},
    "status": {"status", "order_status"},
    "quantity": {"quantity", "qty", "units"},
    "unit_price": {"unit_price", "price", "unitprice", "selling_price"},
    "unit_cost": {"unit_cost", "cost", "cost_per_unit"},
    "discount_amount": {"discount_amount", "discount_value", "discount"},
    "shipping_fee": {"shipping_fee", "shipping_amount", "freight_value", "freight"},
    "payment_type": {"payment_type", "payment_method", "pay_type"},
}
_CANONICAL_COLUMNS = tuple(_ALIASES)
_IDENTIFIER_COLUMNS = ("order_id", "customer_id", "product_id")
_TEXT_COLUMNS = (
    "product_name",
    "category",
    "region",
    "city",
    "state",
    "status",
    "payment_type",
)
_OUTLIER_COLUMNS = ("quantity", "unit_price", "revenue")


class CSVValidationError(ValueError):
    """Raised when an uploaded CSV cannot be safely normalized."""


class UploadTooLarge(CSVValidationError):
    """Raised when an uploaded file exceeds the configured file-size limit."""


@dataclass(frozen=True)
class PreparedCSV:
    filename: str
    frame: pd.DataFrame
    profiles: list[dict]
    quality_report: dict
    quality_score: float


def _normalize_header(value):
    return re.sub(r"[^a-z0-9]+", "_", str(value).strip().lower()).strip("_")


def _canonicalize_columns(frame):
    alias_to_name = {
        alias: name for name, aliases in _ALIASES.items() for alias in aliases
    }
    mapped = {}
    source_names = {}
    for column in frame.columns:
        normalized = _normalize_header(column)
        canonical = alias_to_name.get(normalized, normalized)
        if canonical in mapped:
            raise CSVValidationError(
                f"Multiple columns map to '{canonical}'. Keep only one of them."
            )
        mapped[canonical] = frame[column]
        source_names[canonical] = str(column)

    required = {"order_id", "order_date", "quantity", "unit_price"}
    missing = sorted(required.difference(mapped))
    if missing:
        raise CSVValidationError(
            "Missing required column(s): " + ", ".join(missing) + "."
        )
    if "product_id" not in mapped and "product_name" not in mapped:
        raise CSVValidationError("Provide either a product_id or product_name column.")

    return pd.DataFrame(mapped), source_names


def _profile_column(name, source_name, series):
    values = series.dropna()
    samples = []
    for value in values.head(3):
        samples.append(str(value)[:80])
    return {
        "name": source_name,
        "field": name,
        "inferred_type": (
            str(pd.api.types.infer_dtype(values, skipna=True))
            if not values.empty
            else "empty"
        ),
        "missing_count": int(series.isna().sum()),
        "unique_count": int(values.nunique()),
        "sample_values": samples,
    }


def _outlier_count(series):
    values = pd.to_numeric(series, errors="coerce").dropna()
    if values.empty:
        return 0
    lower_quartile, upper_quartile = values.quantile([0.25, 0.75])
    spread = upper_quartile - lower_quartile
    lower = lower_quartile - 1.5 * spread
    upper = upper_quartile + 1.5 * spread
    return int(((values < lower) | (values > upper)).sum())


def _prepare_frame(raw, filename):
    """Normalize and validate a parsed transaction table."""
    if raw is None or raw.empty:
        raise CSVValidationError("The uploaded file must contain at least one data row.")
    if len(raw) > MAX_CSV_ROWS:
        raise CSVValidationError(
            f"CSV files may contain at most {MAX_CSV_ROWS:,} data rows."
        )
    if raw.empty:
        raise CSVValidationError("The CSV must contain at least one data row.")

    normalized, source_names = _canonicalize_columns(raw)
    profiles = [
        _profile_column(name, source_names.get(name, name), normalized[name])
        for name in normalized.columns
    ]

    rows_received = len(normalized)
    source_row = pd.Series(np.arange(2, rows_received + 2), index=normalized.index)
    for column in _CANONICAL_COLUMNS:
        if column not in normalized:
            normalized[column] = pd.NA

    cleaned = pd.DataFrame(index=normalized.index)
    for column in _IDENTIFIER_COLUMNS + _TEXT_COLUMNS:
        cleaned[column] = normalized[column].fillna("").astype(str).str.strip()

    parsed_dates = pd.to_datetime(
        normalized["order_date"], errors="coerce", utc=True
    )
    cleaned["order_date"] = parsed_dates.dt.tz_convert(None).dt.date
    quantity = pd.to_numeric(normalized["quantity"], errors="coerce")
    unit_price = pd.to_numeric(normalized["unit_price"], errors="coerce")
    unit_cost = pd.to_numeric(normalized["unit_cost"], errors="coerce")
    discount_amount = pd.to_numeric(normalized["discount_amount"], errors="coerce")
    shipping_fee = pd.to_numeric(normalized["shipping_fee"], errors="coerce")

    product_key = cleaned["product_id"].where(
        cleaned["product_id"].ne(""), cleaned["product_name"]
    )
    product_name = cleaned["product_name"].where(
        cleaned["product_name"].ne(""), cleaned["product_id"]
    )
    invalid = (
        cleaned["order_id"].eq("")
        | cleaned["order_date"].isna()
        | quantity.isna()
        | ~np.isfinite(quantity.fillna(0))
        | quantity.lt(1)
        | quantity.mod(1).ne(0)
        | unit_price.isna()
        | ~np.isfinite(unit_price.fillna(0))
        | unit_price.lt(0)
        | (product_key == "")
        | (unit_cost.notna() & (~np.isfinite(unit_cost.fillna(0)) | unit_cost.lt(0)))
        | (
            discount_amount.notna()
            & (~np.isfinite(discount_amount.fillna(0)) | discount_amount.lt(0))
        )
        | (
            shipping_fee.notna()
            & (~np.isfinite(shipping_fee.fillna(0)) | shipping_fee.lt(0))
        )
        | cleaned["order_id"].str.len().gt(160)
        | cleaned["customer_id"].str.len().gt(160)
        | product_key.str.len().gt(160)
        | product_name.str.len().gt(255)
        | cleaned["category"].str.len().gt(160)
        | cleaned["region"].str.len().gt(100)
        | cleaned["city"].str.len().gt(100)
        | cleaned["state"].str.len().gt(100)
        | cleaned["status"].str.len().gt(40)
        | cleaned["payment_type"].str.len().gt(40)
    )
    invalid_rows = int(invalid.sum())
    valid = ~invalid
    cleaned = cleaned.loc[valid].copy()
    cleaned["source_row"] = source_row.loc[valid].astype(int)
    cleaned["product_key"] = product_key.loc[valid]
    cleaned["product_name"] = product_name.loc[valid].replace("", "Unknown product")
    cleaned["quantity"] = quantity.loc[valid].astype(int)
    cleaned["unit_price"] = unit_price.loc[valid].astype(float)
    cleaned["unit_cost"] = unit_cost.loc[valid].astype(float)
    cleaned["discount_amount"] = discount_amount.loc[valid].astype(float)
    cleaned["shipping_fee"] = shipping_fee.loc[valid].astype(float)
    cleaned["category"] = cleaned["category"].replace("", pd.NA)
    cleaned["region"] = cleaned["region"].replace("", pd.NA)
    cleaned["city"] = cleaned["city"].replace("", pd.NA)
    cleaned["state"] = cleaned["state"].replace("", pd.NA)
    cleaned["region"] = cleaned["region"].fillna(cleaned["state"])
    cleaned["status"] = cleaned["status"].replace("", "unknown")
    cleaned["revenue"] = cleaned["quantity"] * cleaned["unit_price"]
    net_sales = cleaned["unit_price"] * cleaned["quantity"] - cleaned["discount_amount"]
    cleaned["profit"] = net_sales - cleaned["unit_cost"] * cleaned["quantity"]
    cleaned.loc[
        cleaned["unit_cost"].isna() | cleaned["discount_amount"].isna(), "profit"
    ] = np.nan
    cleaned["order_month"] = cleaned["order_date"].map(lambda value: value.strftime("%Y-%m"))
    cleaned["order_year"] = cleaned["order_date"].map(lambda value: value.year)

    duplicate_columns = [
        "order_id",
        "customer_id",
        "order_date",
        "product_key",
        "quantity",
        "unit_price",
        "unit_cost",
        "category",
        "region",
        "city",
        "state",
        "status",
        "payment_type",
        "discount_amount",
        "shipping_fee",
    ]
    duplicate_mask = cleaned.duplicated(subset=duplicate_columns, keep="first")
    duplicate_rows = int(duplicate_mask.sum())
    cleaned = cleaned.loc[~duplicate_mask].reset_index(drop=True)
    if cleaned.empty:
        raise CSVValidationError("No valid transaction rows remain after cleaning.")

    outliers = {
        column: _outlier_count(cleaned[column]) for column in _OUTLIER_COLUMNS
    }
    discarded = min(rows_received, invalid_rows + duplicate_rows)
    quality_score = round(100 * (1 - discarded / rows_received), 1)
    quality_report = {
        "rows_received": rows_received,
        "invalid_rows_removed": invalid_rows,
        "duplicate_rows_removed": duplicate_rows,
        "rows_imported": len(cleaned),
        "missing_values": {
            profile["name"]: profile["missing_count"] for profile in profiles
        },
        "outliers_detected": outliers,
        "cleaning_notes": [
            "Dates, quantities, prices, and costs are type-checked.",
            "Rows with invalid required fields are excluded.",
            "Exact duplicate transaction rows are excluded.",
            "IQR outliers are reported but retained.",
        ],
    }
    return PreparedCSV(
        filename=filename,
        frame=cleaned,
        profiles=profiles,
        quality_report=quality_report,
        quality_score=quality_score,
    )


def prepare_upload(content, filename):
    """Validate a bounded CSV or Excel workbook and return cleaned transaction rows."""
    if not filename or not filename.lower().endswith((".csv", ".xlsx")):
        raise CSVValidationError("Upload a file with the .csv or .xlsx extension.")
    if not content:
        raise CSVValidationError("The uploaded file is empty.")

    try:
        if filename.lower().endswith(".csv"):
            if b"\x00" in content:
                raise CSVValidationError("The CSV file must contain valid text data.")
            raw = pd.read_csv(
                io.BytesIO(content),
                dtype=str,
                keep_default_na=True,
                nrows=MAX_CSV_ROWS + 1,
            )
        else:
            with zipfile.ZipFile(io.BytesIO(content)) as workbook:
                entries = workbook.infolist()
                if len(entries) > MAX_XLSX_ZIP_ENTRIES:
                    raise CSVValidationError(
                        "The Excel workbook contains too many internal files."
                    )
                names = {item.filename for item in entries}
                if (
                    "[Content_Types].xml" not in names
                    or "xl/workbook.xml" not in names
                    or len(names) != len(entries)
                    or any(item.flag_bits & 0x1 for item in entries)
                ):
                    raise CSVValidationError(
                        "The uploaded file is not a valid, unencrypted Excel workbook."
                    )
                total_uncompressed = sum(item.file_size for item in entries)
                if total_uncompressed > MAX_XLSX_UNCOMPRESSED_BYTES:
                    raise CSVValidationError(
                        "The Excel workbook expands beyond the 50 MiB limit."
                    )
            raw = pd.read_excel(
                io.BytesIO(content),
                dtype=str,
                keep_default_na=True,
                nrows=MAX_CSV_ROWS + 1,
                engine="openpyxl",
            )
    except CSVValidationError:
        raise
    except (
        pd.errors.ParserError,
        pd.errors.EmptyDataError,
        UnicodeDecodeError,
        ValueError,
        OSError,
        EOFError,
        KeyError,
        RuntimeError,
        ParseError,
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
    ) as error:
        raise CSVValidationError("The uploaded file is not a readable CSV or Excel workbook.") from error
    except ImportError as error:
        raise CSVValidationError("Excel import support is unavailable; install the declared openpyxl dependency.") from error

    return _prepare_frame(raw, filename)


def prepare_csv(content, filename):
    """Backward-compatible CSV-only parser used by existing callers and tests."""
    if not filename or not filename.lower().endswith(".csv"):
        raise CSVValidationError("Upload a file with the .csv extension.")
    return prepare_upload(content, filename)


def preview_payload(prepared, limit=PREVIEW_ROWS):
    """Return a JSON-safe preview and data-quality summary."""
    columns = [
        "order_id",
        "order_date",
        "customer_id",
        "product_name",
        "category",
        "region",
        "city",
        "state",
        "quantity",
        "unit_price",
        "unit_cost",
        "discount_amount",
        "shipping_fee",
        "payment_type",
        "revenue",
        "status",
    ]
    preview = prepared.frame[columns].head(limit).copy()
    preview["order_date"] = preview["order_date"].map(lambda value: value.isoformat())
    preview = preview.astype(object).where(pd.notna(preview), None)
    return {
        "filename": prepared.filename,
        "quality_score": prepared.quality_score,
        "quality_report": prepared.quality_report,
        "column_profiles": prepared.profiles,
        "columns": columns,
        "preview": preview.to_dict(orient="records"),
    }
