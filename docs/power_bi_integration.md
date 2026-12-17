# Power BI integration guide

This guide describes how to connect Power BI Desktop to a DataVista SQLite
database and build a report model. It is an implementation guide only: **no
`.pbix` file is included or claimed to exist**. PostgreSQL is supported for the
application through Psycopg 3 and Alembic, but this SQLite-specific Power BI
guide does not validate PostgreSQL connector behavior. MySQL is not supported
as the application database.

## 1. Choose and secure the data source

DataVista defaults to SQLite at `instance/datavista.db`. SQLite has no server-side DirectQuery endpoint; use Power BI's ODBC connector with a compatible SQLite ODBC driver and a DSN that points to the database file. Keep the DataVista app stopped or use a consistent backup/snapshot when refreshing a live SQLite file.

For scheduled refresh or shared reporting, use a controlled read-only copy or approved data export from the SQLite-backed application. Do not imply that a MySQL database is supported as DataVista's application store. If an independently managed MySQL warehouse is used, it is outside this application's tested migration and backup scope. Create a database account with read-only `SELECT` access to required tables. Do not put database passwords in M code, this guide, or a PBIX; use the Power BI credential store or an approved gateway. Never expose a database directly to the public internet.

In Power BI Desktop, select **Get Data > ODBC**, choose the SQLite DSN, and select the needed tables. Prefer Import mode unless the chosen connector and deployment explicitly support the DirectQuery behavior you need.

## 2. Build one fact table for one data source

DataVista preserves the two supported input shapes separately. Build a report model from **either** the normalized Olist tables or one selected CSV import; do not union Olist and CSV rows or combine multiple CSV dataset imports into one fact table without an explicit business rule.

### CSV import model

`dataset_imports` contains provenance; `imported_sales` contains cleaned transaction lines and has a foreign key `dataset_import_id`. Filter to one completed, non-synthetic import ID. A basic ODBC Power Query query is:

```powerquery
let
    Source = Odbc.Query(
        "dsn=DataVista",
        "
        SELECT
            s.order_key,
            s.customer_key,
            s.order_date,
            s.product_key,
            s.product_name,
            s.category,
            s.region,
            s.status,
            s.payment_type,
            s.quantity,
            s.unit_price,
            s.unit_cost,
            s.revenue,
            s.profit,
            d.dataset_name
        FROM imported_sales AS s
        INNER JOIN dataset_imports AS d
            ON d.id = s.dataset_import_id
        WHERE d.id = 1
          AND d.status = 'completed'
          AND d.is_synthetic = 0
        "
    ),
    TypedColumns = Table.TransformColumnTypes(
        Source,
        {
            {"order_date", type date},
            {"quantity", Int64.Type},
            {"unit_price", type number},
            {"unit_cost", type number},
            {"revenue", type number},
            {"profit", type number}
        }
    )
in
    TypedColumns
```

Replace `1` with the selected import ID. If an import is replaced, update the parameter deliberately and refresh; do not silently append imports. CSV currency is not inferred by DataVista.

### Olist normalized model

Build `FactSales` at **order-item grain** by joining `order_items` to `orders`, `customers`, `products`, and optionally `sellers`. DataVista's Olist importer maps Brazilian customer states to macro-regions. A starting query:

```powerquery
let
    Source = Odbc.Query(
        "dsn=DataVista",
        "
        SELECT
            o.external_id AS order_key,
            c.customer_unique_id AS customer_key,
            o.order_date,
            p.external_id AS product_key,
            COALESCE(p.name, p.external_id, 'Unknown product') AS product_name,
            COALESCE(p.category, 'Uncategorized') AS category,
            COALESCE(c.region, c.state, 'Unspecified') AS region,
            o.status,
            oi.qty AS quantity,
            oi.price AS unit_price,
            p.est_cost AS unit_cost,
            oi.qty * oi.price AS revenue,
            CASE
                WHEN p.est_cost IS NULL THEN NULL
                ELSE oi.qty * (oi.price - p.est_cost)
            END AS profit
        FROM order_items AS oi
        INNER JOIN orders AS o ON o.id = oi.order_id
        INNER JOIN customers AS c ON c.id = o.customer_id
        LEFT JOIN products AS p ON p.id = oi.product_id
        "
    ),
    TypedColumns = Table.TransformColumnTypes(
        Source,
        {
            {"order_date", type date},
            {"quantity", Int64.Type},
            {"unit_price", type number},
            {"unit_cost", type number},
            {"revenue", type number},
            {"profit", type number}
        }
    )
in
    TypedColumns
```

Olist does not provide product cost; DataVista leaves it unavailable. Do not treat blank cost as zero or describe gross revenue as profit. If including `payments` or `reviews`, load them as separate order-grain fact tables (payments can have multiple rows per order) rather than joining them directly to order items, which would multiply sales rows.

In Power Query, normalize status values to lowercase, set `order_date` to Date, and keep IDs as text. Add a date dimension spanning the observed order dates. Use a single-direction filter from dimensions to facts.

## 3. Suggested model relationships

For either `FactSales` source:

| One-side dimension | Many-side fact | Relationship |
|---|---|---|
| `DimDate[Date]` | `FactSales[order_date]` | One-to-many, active |
| `DimCustomer[customer_key]` | `FactSales[customer_key]` | One-to-many; omit blank keys |
| `DimProduct[product_key]` | `FactSales[product_key]` | One-to-many |
| `DimRegion[region]` | `FactSales[region]` | One-to-many |
| `DimSeller[seller_key]` | `FactSales[seller_key]` | One-to-many, if loaded |

For normalized Olist, `Orders` relates one-to-many to `OrderItems`, `Payments`, and `Reviews`; `Customers` relates one-to-many to `Orders`; `Products` and `Sellers` relate one-to-many to `OrderItems`. Keep payments and reviews separate from the item fact to avoid fan-out. For CSV data, `dataset_imports[id]` relates one-to-many to `imported_sales[dataset_import_id]`; filter to one import before building `FactSales`.

Create `DimDate` in Power BI (Modeling > New table):

```DAX
DimDate =
ADDCOLUMNS (
    CALENDAR ( MIN ( FactSales[order_date] ), MAX ( FactSales[order_date] ) ),
    "Year", YEAR ( [Date] ),
    "Month Number", MONTH ( [Date] ),
    "Month", FORMAT ( [Date], "MMM" ),
    "Year Month", FORMAT ( [Date], "yyyy-MM" )
)
```

Mark `DimDate` as the date table and sort `DimDate[Month]` by `DimDate[Month Number]`. Use `DimDate[Date]` for time-intelligence measures.

## 4. Example DAX measures

These measures assume the `FactSales` columns shown in the Power Query examples and a related `DimDate`. The sales measures exclude canceled/cancelled rows. Profit is blank when any included item lacks cost.

```DAX
Revenue =
CALCULATE (
    SUM ( FactSales[revenue] ),
    FactSales[status] <> "canceled",
    FactSales[status] <> "cancelled"
)

Orders =
CALCULATE (
    DISTINCTCOUNT ( FactSales[order_key] ),
    FactSales[status] <> "canceled",
    FactSales[status] <> "cancelled"
)

Units Sold =
CALCULATE (
    SUM ( FactSales[quantity] ),
    FactSales[status] <> "canceled",
    FactSales[status] <> "cancelled"
)

Customers =
CALCULATE (
    DISTINCTCOUNT ( FactSales[customer_key] ),
    FactSales[status] <> "canceled",
    FactSales[status] <> "cancelled",
    FactSales[customer_key] <> BLANK()
)

Average Order Value =
DIVIDE ( [Revenue], [Orders] )

Revenue per Customer =
DIVIDE ( [Revenue], [Customers] )

Observed Cost =
VAR MissingCostRows =
    CALCULATE (
        COUNTROWS ( FactSales ),
        FactSales[status] <> "canceled",
        FactSales[status] <> "cancelled",
        ISBLANK ( FactSales[unit_cost] )
    )
VAR TotalCost =
    CALCULATE (
        SUMX ( FactSales, FactSales[quantity] * FactSales[unit_cost] ),
        FactSales[status] <> "canceled",
        FactSales[status] <> "cancelled"
    )
RETURN
    IF ( MissingCostRows > 0, BLANK (), TotalCost )

Profit =
IF ( ISBLANK ( [Observed Cost] ), BLANK (), [Revenue] - [Observed Cost] )

Profit Margin =
DIVIDE ( [Profit], [Revenue] )

All Orders =
DISTINCTCOUNT ( FactSales[order_key] )

Cancelled Orders =
CALCULATE (
    DISTINCTCOUNT ( FactSales[order_key] ),
    FactSales[status] IN { "canceled", "cancelled" }
)

Cancellation Rate =
DIVIDE ( [Cancelled Orders], [All Orders] )

Revenue Previous Month =
CALCULATE ( [Revenue], DATEADD ( DimDate[Date], -1, MONTH ) )

Revenue MoM Change =
[Revenue] - [Revenue Previous Month]

Revenue MoM Percent =
DIVIDE ( [Revenue MoM Change], [Revenue Previous Month] )

Revenue Previous Year =
CALCULATE ( [Revenue], DATEADD ( DimDate[Date], -1, YEAR ) )

Revenue YoY Percent =
DIVIDE ( [Revenue] - [Revenue Previous Year], [Revenue Previous Year] )

Repeat Customers =
COUNTROWS (
    FILTER (
        VALUES ( DimCustomer[customer_key] ),
        CALCULATE ( [Orders] ) > 1
    )
)

Repeat Customer Rate =
DIVIDE ( [Repeat Customers], [Customers] )

Average Units per Order =
DIVIDE ( [Units Sold], [Orders] )

Regional Revenue Rank =
RANKX ( ALL ( DimRegion[region] ), [Revenue], , DESC, DENSE )

Average Review Score =
AVERAGE ( FactReviews[score] )
```

`Average Review Score` assumes a separately loaded `FactReviews` related to an order dimension/key; do not join reviews into `FactSales`. These are starter measures; validate results against DataVista's matching date filters and the selected dataset before publishing.

## 5. Dashboard implementation guide

1. Add KPI cards for Revenue, Profit, Orders, Customers, Average Order Value, and Profit Margin. Display Profit and margin as blank/unavailable when cost coverage is incomplete.
2. Add a line chart with `DimDate[Year Month]` and `[Revenue]`; optionally add `[Profit]`.
3. Add bar charts for revenue by `DimProduct[category]`, product, and `DimRegion[region]`; sort descending and use `[Regional Revenue Rank]` for a Top N filter.
4. Add customer tables using customer key, `[Orders]`, `[Revenue]`, `[Average Order Value]`, and repeat status. Customer keys in Olist are pseudonymous IDs, not customer names.
5. Add a date slicer from `DimDate`, plus category, region, payment, and status slicers as appropriate. For period comparisons use the time-intelligence measures above.
6. For geographic maps, prefer Brazilian state codes plus Country = Brazil or a maintained region/state latitude-longitude lookup. The built-in DataVista map is a schematic using approximate reference centroids for recognized Brazilian regions/states; it does not contain customer addresses. Keep Power BI maps aggregated and do not geocode individual customers.
7. Add a visible source label with dataset name/import ID and refresh date. Test totals against DataVista's `/analytics` and `/reports` pages before publication.

The Power BI model is not generated by DataVista; users create and save their own `.pbix` in Power BI Desktop.
