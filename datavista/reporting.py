"""Database-backed business reports and downloadable CSV/PDF renderers."""

import csv
import io
import unicodedata
from datetime import date, timedelta
from xml.sax.saxutils import escape
import tempfile

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .analytics import dataset_sales_frame
from .extensions import db
from .export_limits import (
    MAX_EXCEL_EXPORT_ROWS,
    MAX_EXPORT_BYTES,
    ExportLimitExceeded,
    BoundedBinaryWriter,
    BoundedStringIO,
    byte_limit_message,
    row_limit_message,
)
from .financials import has_complete_profit_inputs
from .models import DatasetImport

REPORT_TYPES = {
    "summary": "Business Summary",
    "monthly": "Monthly Report",
    "weekly": "Weekly Report",
    "customers": "Customer Report",
    "products": "Product Report",
    "geography": "Geographic Report",
}

_CANCELLED = {"canceled", "cancelled"}
_RETURNED = {"returned", "refunded", "refund"}
_MAP_COORDINATES = {
    "north": (190, 105),
    "northeast": (340, 180),
    "central-west": (240, 280),
    "central west": (240, 280),
    "centro-oeste": (240, 280),
    "southeast": (290, 350),
    "south": (255, 430),
    "ac": (135, 205),
    "al": (350, 215),
    "am": (175, 150),
    "ap": (220, 95),
    "ba": (305, 260),
    "ce": (310, 145),
    "df": (255, 300),
    "es": (320, 350),
    "go": (245, 285),
    "ma": (270, 180),
    "mg": (290, 320),
    "ms": (225, 355),
    "mt": (195, 260),
    "pa": (245, 150),
    "pb": (350, 170),
    "pe": (345, 190),
    "pi": (300, 195),
    "pr": (265, 400),
    "rj": (315, 370),
    "rn": (370, 150),
    "ro": (170, 235),
    "rr": (180, 90),
    "rs": (245, 455),
    "sc": (275, 430),
    "se": (335, 225),
    "sp": (275, 365),
    "to": (270, 245),
}

_REPORT_COLUMNS = {
    "summary": [
        ("period", "Period"),
        ("orders", "Orders"),
        ("customers", "Customers"),
        ("revenue", "Gross Revenue"),
        ("profit", "Estimated Profit"),
    ],
    "monthly": [
        ("date", "Date"),
        ("orders", "Orders"),
        ("customers", "Customers"),
        ("revenue", "Gross Revenue"),
        ("profit", "Estimated Profit"),
    ],
    "weekly": [
        ("date", "Date"),
        ("orders", "Orders"),
        ("customers", "Customers"),
        ("revenue", "Gross Revenue"),
        ("profit", "Estimated Profit"),
    ],
    "customers": [
        ("customer_id", "Customer ID"),
        ("orders", "Orders"),
        ("revenue", "Gross Revenue"),
        ("profit", "Estimated Profit"),
        ("average_order_value", "Average Order Value"),
        ("last_order", "Last Order"),
    ],
    "products": [
        ("product_id", "Product ID"),
        ("product", "Product"),
        ("category", "Category"),
        ("units", "Units"),
        ("orders", "Orders"),
        ("revenue", "Gross Revenue"),
        ("profit", "Estimated Profit"),
    ],
    "geography": [
        ("region", "Region"),
        ("orders", "Orders"),
        ("customers", "Customers"),
        ("revenue", "Gross Revenue"),
        ("profit", "Estimated Profit"),
        ("revenue_share_percent", "Revenue Share Percent"),
    ],
}


def _rounded(value, digits=2):
    if value is None or pd.isna(value):
        return None
    return round(float(value), digits)


def _valid_sales(frame):
    if frame.empty:
        return frame.copy()
    status = frame["status"].fillna("").astype(str).str.strip().str.lower()
    return frame.loc[~status.isin(_CANCELLED | _RETURNED)].copy()


def _usable_customer_keys(frame):
    if frame.empty:
        return frame.iloc[0:0]
    return frame.loc[
        frame["customer_key"].notna()
        & frame["customer_key"].astype(str).str.strip().ne("")
    ]


def _sum_profit(frame, costs_available):
    if not costs_available:
        return None
    return _rounded(frame["profit"].sum()) if not frame.empty else 0.0


def _daily_rows(frame, start, end, costs_available):
    valid = _valid_sales(frame)
    if valid.empty:
        daily = pd.DataFrame()
    else:
        valid["report_date"] = pd.to_datetime(valid["order_date"]).dt.date
        daily = valid.groupby("report_date")

    rows = []
    for day in pd.date_range(start, end, freq="D").date:
        if valid.empty or day not in daily.groups:
            group = valid.iloc[0:0]
        else:
            group = daily.get_group(day)
        rows.append(
            {
                "date": day.isoformat(),
                "orders": int(group["order_key"].nunique()),
                "customers": int(_usable_customer_keys(group)["customer_key"].nunique()),
                "revenue": _rounded(group["revenue"].sum()) if not group.empty else 0.0,
                "profit": _sum_profit(group, costs_available),
            }
        )
    return rows


def _monthly_rows(frame, start, end, costs_available):
    valid = _valid_sales(frame)
    if valid.empty:
        monthly = {}
    else:
        valid["report_month"] = pd.to_datetime(valid["order_date"]).dt.strftime("%Y-%m")
        monthly = {key: group for key, group in valid.groupby("report_month")}

    rows = []
    for month in pd.period_range(start, end, freq="M"):
        label = str(month)
        group = monthly.get(label, valid.iloc[0:0])
        rows.append(
            {
                "period": label,
                "orders": int(group["order_key"].nunique()),
                "customers": int(_usable_customer_keys(group)["customer_key"].nunique()),
                "revenue": _rounded(group["revenue"].sum()) if not group.empty else 0.0,
                "profit": _sum_profit(group, costs_available),
            }
        )
    return rows


def _customer_rows(valid, costs_available):
    customers = _usable_customer_keys(valid)
    rows = []
    for customer_id, group in customers.groupby("customer_key", sort=False):
        orders = int(group["order_key"].nunique())
        revenue = float(group["revenue"].sum())
        rows.append(
            {
                "customer_id": str(customer_id),
                "orders": orders,
                "revenue": _rounded(revenue),
                "profit": _sum_profit(group, costs_available),
                "average_order_value": _rounded(revenue / orders) if orders else None,
                "last_order": pd.to_datetime(group["order_date"]).max().date().isoformat(),
            }
        )
    return sorted(rows, key=lambda row: (-row["revenue"], row["customer_id"]))


def _product_rows(valid, costs_available):
    rows = []
    keys = ["product_key", "product_name", "category"]
    for (product_id, product, category), group in valid.groupby(
        keys, dropna=False, sort=False
    ):
        rows.append(
            {
                "product_id": str(product_id),
                "product": str(product),
                "category": str(category),
                "units": int(group["quantity"].sum()),
                "orders": int(group["order_key"].nunique()),
                "revenue": _rounded(group["revenue"].sum()),
                "profit": _sum_profit(group, costs_available),
            }
        )
    return sorted(rows, key=lambda row: (-row["revenue"], row["product_id"]))


def _geographic_rows(valid, costs_available):
    rows = []
    for region, group in valid.groupby("region", dropna=False, sort=False):
        rows.append(
            {
                "region": str(region) if pd.notna(region) else "Unspecified",
                "orders": int(group["order_key"].nunique()),
                "customers": int(_usable_customer_keys(group)["customer_key"].nunique()),
                "revenue": _rounded(group["revenue"].sum()),
                "profit": _sum_profit(group, costs_available),
            }
        )
    total_revenue = sum(row["revenue"] for row in rows)
    for row in rows:
        row["revenue_share_percent"] = (
            _rounded(row["revenue"] / total_revenue * 100, 1)
            if total_revenue
            else None
        )
    return sorted(rows, key=lambda row: (-row["revenue"], row["region"]))


def _map_points(regions):
    points = []
    for row in regions:
        coordinates = _MAP_COORDINATES.get(row["region"].strip().casefold())
        if coordinates is not None:
            points.append(
                {
                    "region": row["region"],
                    "revenue": row["revenue"],
                    "x": coordinates[0],
                    "y": coordinates[1],
                }
            )
    return points


def _revenue(frame):
    valid = _valid_sales(frame)
    return float(valid["revenue"].sum()) if not valid.empty else 0.0


def _summary_text(report_type, period, metrics, previous_metrics=None):
    currency_label = "BRL " if metrics["currency"] == "BRL" else ""
    text = (
        f"{period['start']} through {period['end']}: {currency_label}"
        f"{metrics['revenue']:,.2f} in non-canceled gross revenue across "
        f"{metrics['orders']} orders and {metrics['customers']} identified customers."
    )
    if metrics["profit"] is None:
        text += " Estimated profit is unavailable because complete unit-cost and discount data is required."
    elif metrics["revenue"]:
        text += f" Estimated profit is {currency_label}{metrics['profit']:,.2f}."
    if report_type in {"monthly", "weekly"} and previous_metrics is not None:
        previous_revenue = previous_metrics["revenue"]
        if previous_metrics["all_orders"] == 0:
            text += " No prior-period order records are available for comparison."
        elif previous_revenue:
            change = (metrics["revenue"] - previous_revenue) / abs(previous_revenue) * 100
            direction = "higher" if change > 0 else "lower" if change < 0 else "unchanged"
            comparison = "prior calendar month" if report_type == "monthly" else "prior equal-length period"
            text += f" Revenue was {abs(change):.1f}% {direction} than the {comparison}."
        else:
            text += " Prior-period revenue was zero, so a percentage comparison is unavailable."
    return text


def _metrics(frame, currency):
    valid = _valid_sales(frame)
    customer_frame = _usable_customer_keys(valid)
    all_orders = int(frame["order_key"].nunique()) if not frame.empty else 0
    cancelled = frame.loc[
        frame["status"].fillna("").astype(str).str.strip().str.lower().isin(_CANCELLED)
    ] if not frame.empty else frame
    cancelled_orders = int(cancelled["order_key"].nunique()) if not cancelled.empty else 0
    returned = frame.loc[
        frame["status"].fillna("").astype(str).str.strip().str.lower().isin(_RETURNED)
    ] if not frame.empty else frame
    returned_orders = int(returned["order_key"].nunique()) if not returned.empty else 0
    order_count = int(valid["order_key"].nunique()) if not valid.empty else 0
    revenue = _revenue(frame)
    costs_available = has_complete_profit_inputs(valid)
    profit = _sum_profit(valid, costs_available)
    discounts = valid["discount_amount"] if not valid.empty else pd.Series(dtype=float)
    discount_count = int(discounts.notna().sum())
    discount = (
        float(discounts.sum())
        if discount_count == len(valid) and not valid.empty
        else None
    )
    net_sales = revenue - discount if discount is not None else None
    return {
        "revenue": _rounded(revenue),
        "gross_sales": _rounded(revenue),
        "discount": _rounded(discount),
        "net_sales": _rounded(net_sales),
        "discount_status": (
            "not_provided" if discount_count == 0 else
            "recorded" if discount_count == len(valid) else "incomplete"
        ),
        "profit": profit,
        "profit_available": costs_available,
        "orders": order_count,
        "all_orders": all_orders,
        "cancelled_orders": cancelled_orders,
        "returned_orders": returned_orders,
        "cancellation_rate_percent": (
            _rounded(cancelled_orders / all_orders * 100, 1) if all_orders else None
        ),
        "customers": int(customer_frame["customer_key"].nunique()),
        "average_order_value": _rounded(revenue / order_count) if order_count else None,
        "currency": currency,
    }


def build_report(
    dataset_id,
    report_type="summary",
    start=None,
    end=None,
    year=None,
    month=None,
    row_limit=100,
    source_row_limit=None,
):
    """Build report data from one completed, non-synthetic dataset."""
    if report_type not in REPORT_TYPES:
        raise ValueError("Unsupported report type.")
    dataset = db.session.get(DatasetImport, dataset_id)
    if dataset is None or dataset.status != "completed" or dataset.is_synthetic:
        return None
    frame = dataset_sales_frame(dataset_id, max_rows=source_row_limit)
    currency = "BRL" if dataset.dataset_type == "olist" else None
    if frame is None:
        return None
    if source_row_limit is not None and len(frame) > source_row_limit:
        raise ExportLimitExceeded(row_limit_message("report", source_row_limit))
    if frame.empty:
        return {
            "status": "no_data",
            "report_type": report_type,
            "title": REPORT_TYPES[report_type],
            "dataset": dataset.dataset_name,
            "currency": currency,
            "period": {"start": None, "end": None},
            "summary": "No database records are available for this report.",
            "metrics": _metrics(frame, currency),
            "rows": [],
            "row_count": 0,
            "map_points": [],
            "map_note": "Only recognized Brazilian region/state labels can be placed; marker locations are approximate.",
        }

    dates = pd.to_datetime(frame["order_date"]).dt.date
    first_date, last_date = dates.min(), dates.max()
    if start is not None or end is not None:
        period_start = start or first_date
        period_end = end or last_date
    elif report_type == "monthly":
        latest_month = last_date.replace(day=1)
        if month is not None:
            period_start = date(year or latest_month.year, month, 1)
        else:
            period_start = latest_month
        if year is not None and month is None:
            period_start = date(year, latest_month.month, 1)
        next_month = (
            date(period_start.year + 1, 1, 1)
            if period_start.month == 12
            else date(period_start.year, period_start.month + 1, 1)
        )
        period_end = next_month - timedelta(days=1)
    elif report_type == "weekly":
        period_end = last_date
        period_start = last_date - timedelta(days=6)
    else:
        period_start, period_end = first_date, last_date

    if period_start > period_end:
        raise ValueError("Start date must not be after end date.")
    mask = (dates >= period_start) & (dates <= period_end)
    selected = frame.loc[mask].copy()
    covered_start = max(period_start, first_date)
    covered_end = min(period_end, last_date)
    valid = _valid_sales(selected)
    costs_available = has_complete_profit_inputs(valid)
    metrics = _metrics(selected, currency)
    if covered_start > covered_end:
        rows = []
    elif report_type == "weekly":
        rows = _daily_rows(selected, covered_start, covered_end, costs_available)
    elif report_type in {"summary", "monthly"}:
        rows = _monthly_rows(selected, covered_start, covered_end, costs_available)
    elif report_type == "customers":
        rows = _customer_rows(valid, costs_available)
    elif report_type == "products":
        rows = _product_rows(valid, costs_available)
    else:
        rows = _geographic_rows(valid, costs_available)

    previous_metrics = None
    if report_type == "monthly":
        previous_end = period_start - timedelta(days=1)
        previous_start = previous_end.replace(day=1)
        previous_mask = (dates >= previous_start) & (dates <= previous_end)
        previous_frame = frame.loc[previous_mask]
        previous_metrics = _metrics(previous_frame, currency)
    elif report_type == "weekly":
        duration = (period_end - period_start).days + 1
        previous_start = period_start - timedelta(days=duration)
        previous_end = period_start - timedelta(days=1)
        previous_mask = (dates >= previous_start) & (dates <= previous_end)
        previous_frame = frame.loc[previous_mask]
        previous_metrics = _metrics(previous_frame, currency)
    summary = (
        _summary_text(
            report_type,
            {"start": period_start.isoformat(), "end": period_end.isoformat()},
            metrics,
            previous_metrics,
        )
        if not selected.empty
        else f"No database records were found from {period_start.isoformat()} through {period_end.isoformat()}."
    )
    if not valid.empty:
        top_products = _product_rows(valid, costs_available)
        top_regions = _geographic_rows(valid, costs_available)
        category_revenue = valid.groupby("category")["revenue"].sum().sort_values(
            ascending=False
        )
        if top_products:
            summary += f" Highest product revenue: {top_products[0]['product']} ({currency + ' ' if currency else ''}{top_products[0]['revenue']:,.2f})."
        if not category_revenue.empty:
            summary += f" Highest category revenue: {category_revenue.index[0]}."
        if top_regions:
            summary += f" Highest regional revenue: {top_regions[0]['region']}."
    row_count = len(rows)
    displayed_rows = rows if row_limit is None else rows[:row_limit]
    return {
        "status": "ready" if not selected.empty else "no_data",
        "report_type": report_type,
        "title": REPORT_TYPES[report_type],
        "dataset": dataset.dataset_name,
        "currency": currency,
        "period": {
            "start": period_start.isoformat(),
            "end": period_end.isoformat(),
        },
        "summary": summary,
        "metrics": metrics,
        "rows": displayed_rows,
        "row_count": row_count,
        "rows_truncated": len(displayed_rows) < row_count,
        "map_points": _map_points(rows) if report_type == "geography" else [],
        "map_note": (
            "Schematic map; marker positions are approximate reference locations for recognized Brazilian regions/states, not customer addresses. Unrecognized CSV regions remain in the table."
            if report_type == "geography"
            else None
        ),
    }


def report_csv(report, max_bytes=MAX_EXPORT_BYTES):
    """Serialize a report table while preventing spreadsheet formula injection."""
    output = BoundedStringIO(max_bytes)
    columns = _REPORT_COLUMNS[report["report_type"]]
    writer = csv.DictWriter(
        output,
        fieldnames=[key for key, _ in columns],
        extrasaction="ignore",
        lineterminator="\n",
    )
    writer.writerow({key: label for key, label in columns})
    for row in report["rows"]:
        safe_row = {
            key: (
                "'" + value
                if isinstance(value, str)
                and value.startswith(("=", "+", "-", "@", "\t", "\r"))
                else value
            )
            for key, value in row.items()
        }
        writer.writerow(safe_row)
    return output.getvalue()


def _pdf_text(value):
    return unicodedata.normalize("NFKD", str(value)).encode("ascii", "replace").decode()


def _display_value(key, value, currency):
    if value is None:
        return "Unavailable"
    if key in {
        "revenue",
        "discount",
        "net_sales",
        "profit",
        "average_order_value",
    }:
        amount = f"{float(value):,.2f}"
        return f"{currency} {amount}" if currency else amount
    if key == "revenue_share_percent":
        return f"{float(value):.1f}%"
    if isinstance(value, float):
        return f"{value:,.2f}"
    return str(value)


def report_pdf(report, max_output_bytes=MAX_EXPORT_BYTES):
    """Render a concise, printable PDF with observed metrics and report rows."""
    content = io.BytesIO()
    output = BoundedBinaryWriter(content, max_output_bytes)
    document = SimpleDocTemplate(
        output,
        pagesize=landscape(A4),
        rightMargin=15 * mm,
        leftMargin=15 * mm,
        topMargin=13 * mm,
        bottomMargin=13 * mm,
        title=f"DataVista - {report['title']}",
        author="DataVista",
    )
    styles = getSampleStyleSheet()
    styles["Title"].textColor = colors.HexColor("#28234a")
    styles["BodyText"].fontSize = 8
    styles["BodyText"].leading = 11
    story = [
        Paragraph(escape(_pdf_text(report["title"])), styles["Title"]),
        Paragraph(
            escape(
                _pdf_text(
                    f"Dataset: {report['dataset']} | Period: "
                    f"{report['period']['start'] or 'N/A'} to {report['period']['end'] or 'N/A'}"
                )
            ),
            styles["BodyText"],
        ),
        Spacer(1, 4 * mm),
        Paragraph(escape(_pdf_text(report["summary"])), styles["BodyText"]),
        Spacer(1, 4 * mm),
    ]
    metrics = report["metrics"]
    metric_rows = [
        ["Measure", "Observed value"],
        ["Gross revenue", _display_value("revenue", metrics["revenue"], report["currency"])],
        ["Recorded discounts", _display_value("discount", metrics["discount"], report["currency"])],
        ["Net revenue", _display_value("net_sales", metrics["net_sales"], report["currency"])],
        ["Estimated profit", _display_value("profit", metrics["profit"], report["currency"])],
        ["Non-canceled orders", str(metrics["orders"])],
        ["Identified customers", str(metrics["customers"])],
        ["Average order value", _display_value("average_order_value", metrics["average_order_value"], report["currency"])],
        ["Cancelled orders", str(metrics["cancelled_orders"])],
        ["Cancellation rate", _display_value("revenue_share_percent", metrics["cancellation_rate_percent"], None)],
    ]
    metrics_table = Table(metric_rows, colWidths=[55 * mm, 55 * mm], hAlign="LEFT")
    metrics_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#342d5d")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cfd2dc")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f3f8")]),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.extend([metrics_table, Spacer(1, 5 * mm)])

    columns = _REPORT_COLUMNS[report["report_type"]]
    table_data = [[label for _, label in columns]]
    for row in report["rows"][:40]:
        table_data.append(
            [
                _pdf_text(_display_value(key, row.get(key), report["currency"]))
                for key, _ in columns
            ]
        )
    if len(table_data) == 1:
        table_data.append(["No database records in this period."] + [""] * (len(columns) - 1))
    details_table = Table(
        table_data,
        colWidths=[document.width / len(columns)] * len(columns),
        repeatRows=1,
        hAlign="LEFT",
    )
    details_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#342d5d")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 6.5),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cfd2dc")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f3f8")]),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(details_table)
    if report["row_count"] > 40:
        story.extend(
            [
                Spacer(1, 3 * mm),
                Paragraph(
                    escape(
                        f"Showing 40 of {report['row_count']} grouped rows. Download the CSV for the complete report."
                    ),
                    styles["BodyText"],
                ),
            ]
        )
    document.build(story)
    return content.getvalue()


_EXCEL_HEADER_FILL = PatternFill("solid", fgColor="342D5D")
_EXCEL_HEADER_FONT = Font(color="FFFFFF", bold=True)
_EXCEL_SUBHEADER_FILL = PatternFill("solid", fgColor="E9E7F2")
_EXCEL_THIN_BORDER = Border(
    bottom=Side(style="thin", color="CDD0DA")
)
_EXCEL_CURRENCY = '#,##0.00;[Red]-#,##0.00'
_EXCEL_PERCENT = '0.0%'
_EXCEL_DATE = 'yyyy-mm-dd'


def _safe_excel_text(value):
    if value is None:
        return None
    if not isinstance(value, str):
        if isinstance(value, (pd.Timestamp, date)):
            return value
        try:
            if pd.isna(value):
                return None
        except (TypeError, ValueError):
            pass
        return value
    if value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


def _format_excel_sheet(workbook, sheet_name, title, subtitle=None):
    sheet = workbook.create_sheet(title=sheet_name)
    sheet.sheet_view.showGridLines = False
    sheet["A1"] = _safe_excel_text(title)
    sheet["A1"].font = Font(size=16, bold=True, color="28234A")
    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=8)
    if subtitle:
        sheet["A2"] = _safe_excel_text(subtitle)
        sheet["A2"].font = Font(size=10, italic=True, color="666666")
        sheet.merge_cells(start_row=2, start_column=1, end_row=2, end_column=8)
    return sheet


def _write_excel_headers(sheet, row, headers):
    for column, header in enumerate(headers, start=1):
        cell = sheet.cell(row=row, column=column, value=_safe_excel_text(header))
        cell.fill = _EXCEL_HEADER_FILL
        cell.font = _EXCEL_HEADER_FONT
        cell.border = _EXCEL_THIN_BORDER
        cell.alignment = Alignment(horizontal="left", vertical="center")
    sheet.row_dimensions[row].height = 22


def _write_excel_rows(
    sheet,
    start_row,
    headers,
    rows,
    currency_columns=(),
    key_headers=None,
):
    _write_excel_headers(sheet, start_row, headers)
    for row_offset, row in enumerate(rows, start=start_row + 1):
        for column, header in enumerate(headers, start=1):
            key = (
                key_headers[column - 1]
                if key_headers is not None
                else header
            )
            value = row.get(key) if key is not None else None
            if isinstance(value, pd.Timestamp):
                value = value.to_pydatetime()
            elif hasattr(value, "isoformat") and not isinstance(value, (str, int, float)):
                value = value.isoformat()
            elif isinstance(value, float) and pd.isna(value):
                value = None
            cell = sheet.cell(
                row=row_offset,
                column=column,
                value=_safe_excel_text(value),
            )
            if key in currency_columns and value is not None:
                cell.number_format = _EXCEL_CURRENCY
            elif key and ("percent" in key or "margin" in key):
                cell.number_format = _EXCEL_PERCENT
            if row_offset % 2 == 0:
                cell.fill = PatternFill("solid", fgColor="F7F7FA")
            cell.border = _EXCEL_THIN_BORDER
    if rows:
        sheet.auto_filter.ref = (
            f"A{start_row}:{get_column_letter(len(headers))}{start_row + len(rows)}"
        )
    sheet.freeze_panes = f"A{start_row + 1}"
    return start_row + len(rows) + 1


def _set_excel_widths(sheet, widths):
    for column, width in widths.items():
        sheet.column_dimensions[column].width = width


def _excel_financials(valid, gross_revenue, discounts, net_revenue):
    costs_available = bool(
        not valid.empty and valid["unit_cost"].notna().all()
    )
    cogs = (
        float((valid["quantity"] * valid["unit_cost"]).sum())
        if costs_available
        else None
    )
    profit_available = (
        costs_available
        and discounts is not None
        and net_revenue is not None
        and "profit" in valid.columns
        and valid["profit"].notna().all()
    )
    profit = float(valid["profit"].sum()) if profit_available else None
    losses = float(valid.loc[valid["profit"] < 0, "profit"].abs().sum()) if profit_available else None
    margin = profit / net_revenue * 100 if profit_available and net_revenue else None
    return {
        "gross_revenue": gross_revenue,
        "discounts": discounts,
        "net_revenue": net_revenue,
        "cogs": cogs,
        "profit": profit,
        "loss": losses,
        "margin": margin,
        "cogs_available": costs_available,
        "profit_available": profit_available,
    }


def _month_key(value):
    if pd.isna(value):
        return None
    return pd.to_datetime(value).strftime("%Y-%m")


def build_excel_workbook(
    dataset_id,
    report_type="summary",
    start=None,
    end=None,
    year=None,
    month=None,
    source_row_limit=MAX_EXCEL_EXPORT_ROWS,
    max_output_bytes=MAX_EXPORT_BYTES,
):
    """Create a professional workbook using the existing report and sales pipeline."""
    report = build_report(
        dataset_id,
        report_type=report_type,
        start=start,
        end=end,
        year=year,
        month=month,
        row_limit=None,
        source_row_limit=source_row_limit,
    )
    if report is None:
        return None

    period_start = pd.to_datetime(report["period"]["start"]).date() if report["period"]["start"] else None
    period_end = pd.to_datetime(report["period"]["end"]).date() if report["period"]["end"] else None
    frame = dataset_sales_frame(
        dataset_id,
        period_start,
        period_end,
        max_rows=source_row_limit,
    )
    if frame is None:
        frame = pd.DataFrame()
    if source_row_limit is not None and len(frame) > source_row_limit:
        raise ExportLimitExceeded(
            row_limit_message("Excel", source_row_limit)
        )
    valid = _valid_sales(frame)
    metrics = report["metrics"]
    gross_revenue = float(metrics["gross_sales"] or 0.0)
    discounts = metrics["discount"]
    net_revenue = metrics["net_sales"]
    financials = _excel_financials(valid, gross_revenue, discounts, net_revenue)
    cogs_available = financials["cogs_available"]
    costs_available = bool(
        not valid.empty
        and "unit_cost" in valid.columns
        and valid["unit_cost"].notna().all()
    )

    workbook = Workbook()
    workbook.remove(workbook.active)
    workbook.properties.title = f"DataVista - {report['title']}"
    workbook.properties.subject = "Tenant-scoped business report"
    workbook.properties.creator = "DataVista"

    subtitle = (
        f"Dataset: {report['dataset']} | Period: "
        f"{report['period']['start'] or 'N/A'} to {report['period']['end'] or 'N/A'}"
    )
    sheet = _format_excel_sheet(workbook, "Executive Summary", "Executive Summary", subtitle)
    summary_headers = ["Metric", "Value", "Availability"]
    summary_rows = [
        ("Gross Revenue", gross_revenue, "Available"),
        ("Recorded Discounts", discounts, "Available" if discounts is not None else "Unavailable"),
        ("Net Revenue", net_revenue, "Available" if net_revenue is not None else "Unavailable"),
        ("COGS", financials["cogs"], "Available" if cogs_available else "Unavailable"),
        ("Estimated Profit", financials["profit"], "Available" if financials["profit_available"] else "Unavailable"),
        ("Estimated Loss", financials["loss"], "Available" if financials["profit_available"] else "Unavailable"),
        ("Profit Margin", financials["margin"], "Available" if financials["margin"] is not None else "Unavailable"),
        ("Average Order Value", metrics["average_order_value"], "Available" if metrics["average_order_value"] is not None else "Unavailable"),
        ("All Orders", metrics["all_orders"], "Available"),
        ("Realized Orders", metrics["orders"], "Available"),
        ("Cancelled Orders", metrics["cancelled_orders"], "Available"),
        ("Returned Orders", metrics["returned_orders"], "Available"),
    ]
    _write_excel_headers(sheet, 4, summary_headers)
    for row_number, (label, value, availability) in enumerate(summary_rows, start=5):
        sheet.cell(row=row_number, column=1, value=_safe_excel_text(label))
        if isinstance(value, (int, float)) and value is not None:
            sheet.cell(row=row_number, column=2, value=float(value))
            if "Margin" in label:
                sheet.cell(row=row_number, column=2).number_format = '0.0'
            elif label not in {
                "All Orders",
                "Realized Orders",
                "Cancelled Orders",
                "Returned Orders",
            }:
                sheet.cell(row=row_number, column=2).number_format = _EXCEL_CURRENCY
        else:
            sheet.cell(row=row_number, column=2, value="Unavailable")
        sheet.cell(row=row_number, column=3, value=_safe_excel_text(availability))
        for column in range(1, 4):
            sheet.cell(row=row_number, column=column).border = _EXCEL_THIN_BORDER
            if row_number % 2 == 1:
                sheet.cell(row=row_number, column=column).fill = PatternFill("solid", fgColor="F7F7FA")
    sheet["A17"] = "Accounting note"
    sheet["A17"].font = Font(bold=True, color="28234A")
    sheet["B17"] = "Estimated Profit and Estimated Loss are not audited accounting profit or loss."
    sheet.merge_cells("B17:H17")
    sheet.auto_filter.ref = "A4:C16"
    sheet.freeze_panes = "A5"
    _set_excel_widths(sheet, {"A": 28, "B": 18, "C": 18, "D": 12, "E": 12, "F": 12, "G": 12, "H": 12})

    sales = _format_excel_sheet(workbook, "Sales Overview", "Sales Overview", subtitle)
    sales["A4"] = "Report Summary"
    sales["A4"].font = Font(bold=True, color="28234A")
    sales["A5"] = _safe_excel_text(report["summary"])
    sales.merge_cells("A5:H6")
    sales["A5"].alignment = Alignment(wrap_text=True, vertical="top")
    sales.row_dimensions[5].height = 32
    sales_headers = ["Period", "Orders", "Customers", "Gross Revenue", "Estimated Profit"]
    sales_rows = []
    for row in report["rows"]:
        sales_rows.append(
            {
                "Period": row.get("period") or row.get("date") or row.get("region") or row.get("customer_id") or row.get("product_id"),
                "Orders": row.get("orders"),
                "Customers": row.get("customers"),
                "Gross Revenue": row.get("revenue"),
                "Estimated Profit": row.get("profit"),
            }
        )
    if sales_rows:
        _write_excel_headers(sales, 8, sales_headers)
        for row_number, row in enumerate(sales_rows, start=9):
            for column, header in enumerate(sales_headers, start=1):
                value = row[header]
                sales.cell(row=row_number, column=column, value=_safe_excel_text(value))
                if header in {"Gross Revenue", "Estimated Profit"} and value is not None:
                    sales.cell(row=row_number, column=column).number_format = _EXCEL_CURRENCY
            if row_number % 2 == 1:
                for column in range(1, len(sales_headers) + 1):
                    sales.cell(row=row_number, column=column).fill = PatternFill("solid", fgColor="F7F7FA")
        sales.auto_filter.ref = f"A8:E{8 + len(sales_rows)}"
    sales.freeze_panes = "A9"
    _set_excel_widths(sales, {"A": 22, "B": 12, "C": 12, "D": 18, "E": 20, "F": 12, "G": 12, "H": 12})

    monthly = _format_excel_sheet(workbook, "Monthly Revenue", "Monthly Revenue", subtitle)
    monthly_headers = ["Month", "Gross Revenue", "Discounts", "Net Revenue", "COGS", "Estimated Profit", "Estimated Loss", "Profit Margin", "Orders"]
    monthly_rows = []
    if not frame.empty:
        work = frame.copy()
        work["_month"] = work["order_date"].map(_month_key)
        work["_status"] = work["status"].fillna("").astype(str).str.strip().str.lower()
        work = work.loc[~work["_status"].isin(_CANCELLED | _RETURNED)].copy()
        if not work.empty:
            for period, group in work.groupby("_month", sort=True):
                gross = float(group["revenue"].sum())
                discounts_complete = bool(group["discount_amount"].notna().all())
                discount = float(group["discount_amount"].sum()) if discounts_complete else None
                net = gross - discount if discount is not None else None
                costs_complete = bool(group["unit_cost"].notna().all())
                cogs = float((group["quantity"] * group["unit_cost"]).sum()) if costs_complete else None
                profit_available = costs_complete and discount is not None and group["profit"].notna().all()
                profit = float(group["profit"].sum()) if profit_available else None
                loss = float(group.loc[group["profit"] < 0, "profit"].abs().sum()) if profit_available else None
                margin = profit / net * 100 if profit_available and net else None
                monthly_rows.append([
                    period,
                    gross,
                    discount,
                    net,
                    cogs,
                    profit,
                    loss,
                    margin,
                    int(group["order_key"].nunique()),
                ])
    _write_excel_headers(monthly, 4, monthly_headers)
    for row_number, values in enumerate(monthly_rows, start=5):
        for column, value in enumerate(values, start=1):
            monthly.cell(row=row_number, column=column, value=_safe_excel_text(value))
            if column in range(2, 8):
                monthly.cell(row=row_number, column=column).number_format = _EXCEL_CURRENCY
            if column == 8 and value is not None:
                monthly.cell(row=row_number, column=column).number_format = '0.0'
    monthly.auto_filter.ref = f"A4:I{4 + len(monthly_rows)}" if monthly_rows else "A4:I4"
    monthly.freeze_panes = "A5"
    _set_excel_widths(monthly, {"A": 12, "B": 18, "C": 16, "D": 18, "E": 16, "F": 18, "G": 18, "H": 16, "I": 12})

    products = _format_excel_sheet(workbook, "Product Performance", "Product Performance", subtitle)
    product_rows = _product_rows(valid, costs_available)
    product_headers = ["Product ID", "Product", "Category", "Units", "Orders", "Gross Revenue", "Estimated Profit"]
    product_excel_rows = [
        {
            "Product ID": row["product_id"],
            "Product": row["product"],
            "Category": row["category"],
            "Units": row["units"],
            "Orders": row["orders"],
            "Gross Revenue": row["revenue"],
            "Estimated Profit": row["profit"],
        }
        for row in product_rows
    ]
    _write_excel_rows(
        products,
        4,
        product_headers,
        product_excel_rows,
        key_headers=[
            "Product ID",
            "Product",
            "Category",
            "Units",
            "Orders",
            "Gross Revenue",
            "Estimated Profit",
        ],
        currency_columns=("Gross Revenue", "Estimated Profit"),
    )
    _set_excel_widths(products, {"A": 18, "B": 28, "C": 18, "D": 12, "E": 12, "F": 18, "G": 20})

    customers = _format_excel_sheet(workbook, "Customer Analysis", "Customer Analysis", subtitle)
    customer_rows = _customer_rows(valid, costs_available)
    customer_headers = ["Customer ID", "Orders", "Gross Revenue", "Estimated Profit", "Average Order Value", "Last Order"]
    customer_excel_rows = [
        {
            "Customer ID": row["customer_id"],
            "Orders": row["orders"],
            "Gross Revenue": row["revenue"],
            "Estimated Profit": row["profit"],
            "Average Order Value": row["average_order_value"],
            "Last Order": row["last_order"],
        }
        for row in customer_rows
    ]
    _write_excel_rows(
        customers,
        4,
        customer_headers,
        customer_excel_rows,
        key_headers=[
            "Customer ID",
            "Orders",
            "Gross Revenue",
            "Estimated Profit",
            "Average Order Value",
            "Last Order",
        ],
        currency_columns=(
            "Gross Revenue",
            "Estimated Profit",
            "Average Order Value",
        ),
    )
    _set_excel_widths(customers, {"A": 18, "B": 12, "C": 18, "D": 20, "E": 22, "F": 16})

    pnl = _format_excel_sheet(workbook, "Profit & Loss", "Profit & Loss", subtitle)
    pnl_headers = ["Metric", "Value", "Status", "Calculation Basis"]
    pnl_rows = [
        ["Gross Revenue", gross_revenue, "Available", "Gross sales of non-canceled and non-returned rows"],
        ["Discounts", discounts, "Available" if discounts is not None else "Unavailable", "Complete line-discount total"],
        ["Net Revenue", net_revenue, "Available" if net_revenue is not None else "Unavailable", "Gross Revenue less Discounts"],
        ["COGS", financials["cogs"], "Available" if cogs_available else "Unavailable", "Quantity multiplied by Unit Cost"],
        ["Estimated Profit", financials["profit"], "Available" if financials["profit_available"] else "Unavailable", "Net Revenue less COGS"],
        ["Estimated Loss", financials["loss"], "Available" if financials["profit_available"] else "Unavailable", "Absolute negative estimated profit"],
        ["Profit Margin", financials["margin"], "Available" if financials["margin"] is not None else "Unavailable", "Estimated Profit divided by Net Revenue"],
        ["Average Order Value", metrics["average_order_value"], "Available" if metrics["average_order_value"] is not None else "Unavailable", "Gross Revenue divided by distinct non-canceled orders"],
    ]
    _write_excel_headers(pnl, 4, pnl_headers)
    for row_number, values in enumerate(pnl_rows, start=5):
        for column, value in enumerate(values, start=1):
            pnl.cell(row=row_number, column=column, value=_safe_excel_text(value))
            if column == 2 and isinstance(value, (int, float)):
                pnl.cell(row=row_number, column=column).number_format = (
                    '0.0' if values[0] == "Profit Margin" else _EXCEL_CURRENCY
                )
        if row_number % 2 == 1:
            for column in range(1, 5):
                pnl.cell(row=row_number, column=column).fill = PatternFill("solid", fgColor="F7F7FA")
    pnl.auto_filter.ref = f"A4:D{4 + len(pnl_rows)}"
    pnl.freeze_panes = "A5"
    _set_excel_widths(pnl, {"A": 24, "B": 18, "C": 18, "D": 58})

    orders = _format_excel_sheet(workbook, "Order Details", "Order Details", subtitle)
    order_headers = [
        "Order ID", "Order Date", "Customer ID", "Product ID", "Product",
        "Category", "Region", "Status", "Quantity", "Unit Price", "Discount",
        "Unit Cost", "Gross Revenue", "Net Revenue", "COGS", "Estimated Profit",
        "Estimated Loss", "Included in Totals",
    ]
    order_rows = []
    if not frame.empty:
        for _, row in frame.sort_values(["order_date", "order_key"], na_position="last").iterrows():
            status = str(row.get("status") or "").strip().lower()
            included = status not in (_CANCELLED | _RETURNED)
            quantity = row.get("quantity")
            unit_price = row.get("unit_price")
            unit_cost = row.get("unit_cost")
            discount = row.get("discount_amount")
            gross = float(row["revenue"]) if pd.notna(row.get("revenue")) else None
            net = gross - discount if gross is not None and pd.notna(discount) else None
            cogs = quantity * unit_cost if pd.notna(quantity) and pd.notna(unit_cost) else None
            profit = net - cogs if net is not None and cogs is not None else None
            loss = abs(profit) if profit is not None and profit < 0 else (0.0 if profit is not None else None)
            if not included:
                gross = 0.0
                net = None
                cogs = None
                profit = None
                loss = None
            order_rows.append([
                row.get("order_key"),
                pd.to_datetime(row.get("order_date")).date() if pd.notna(row.get("order_date")) else None,
                row.get("customer_key"),
                row.get("product_key"),
                row.get("product_name"),
                row.get("category"),
                row.get("region"),
                row.get("status"),
                quantity,
                unit_price,
                discount,
                unit_cost,
                gross,
                net,
                cogs,
                profit,
                loss,
                "Yes" if included else "No",
            ])
    _write_excel_headers(orders, 4, order_headers)
    for row_number, values in enumerate(order_rows, start=5):
        for column, value in enumerate(values, start=1):
            if isinstance(value, date):
                cell_value = value
            else:
                cell_value = _safe_excel_text(value)
            orders.cell(row=row_number, column=column, value=cell_value)
            if isinstance(value, date):
                orders.cell(row=row_number, column=column).number_format = _EXCEL_DATE
            if column in {9}:
                orders.cell(row=row_number, column=column).number_format = '0'
            if column in {10, 11, 12, 13, 14, 15, 16, 17}:
                orders.cell(row=row_number, column=column).number_format = _EXCEL_CURRENCY
        if row_number % 2 == 1:
            for column in range(1, len(order_headers) + 1):
                orders.cell(row=row_number, column=column).fill = PatternFill("solid", fgColor="F7F7FA")
    orders.auto_filter.ref = f"A4:R{4 + len(order_rows)}" if order_rows else "A4:R4"
    orders.freeze_panes = "A5"
    _set_excel_widths(
        orders,
        {
            "A": 18, "B": 14, "C": 18, "D": 18, "E": 24, "F": 18, "G": 18,
            "H": 14, "I": 12, "J": 14, "K": 14, "L": 14, "M": 18, "N": 18,
            "O": 16, "P": 18, "Q": 18, "R": 18,
        },
    )

    with tempfile.TemporaryFile(mode="w+b") as output_file:
        workbook.save(output_file)
        output_file.seek(0, io.SEEK_END)
        if output_file.tell() > max_output_bytes:
            raise ExportLimitExceeded(byte_limit_message())
        output_file.seek(0)
        content = output_file.read()
    return content
