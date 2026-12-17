-- DataVista business query library
-- These read-only queries target the normalized Olist-compatible schema.
-- Window functions and CTEs target PostgreSQL or SQLite 3.25+.
-- These examples are global and not tenant-scoped; do not expose them through
-- tenant-facing routes without company filters or database row-level security.

-- Query 01: Monthly gross revenue, excluding canceled orders
SELECT substr(CAST(o.order_date AS VARCHAR), 1, 7) AS month,
       ROUND(CAST(SUM(i.qty * i.price) AS NUMERIC), 2) AS revenue
FROM orders o
JOIN order_items i ON i.order_id = o.id
WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
GROUP BY substr(CAST(o.order_date AS VARCHAR), 1, 7)
ORDER BY month;

-- Query 02: Yearly gross revenue
SELECT substr(CAST(o.order_date AS VARCHAR), 1, 4) AS year,
       ROUND(CAST(SUM(i.qty * i.price) AS NUMERIC), 2) AS revenue
FROM orders o
JOIN order_items i ON i.order_id = o.id
WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
GROUP BY substr(CAST(o.order_date AS VARCHAR), 1, 4)
ORDER BY year;

-- Query 03: Average order value by month
WITH order_totals AS (
    SELECT o.id, substr(CAST(o.order_date AS VARCHAR), 1, 7) AS month,
           SUM(i.qty * i.price) AS order_revenue
    FROM orders o
    JOIN order_items i ON i.order_id = o.id
    WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
    GROUP BY o.id, substr(CAST(o.order_date AS VARCHAR), 1, 7)
)
SELECT month, ROUND(CAST(AVG(order_revenue) AS NUMERIC), 2) AS average_order_value
FROM order_totals
GROUP BY month
ORDER BY month;

-- Query 04: Revenue by product category
SELECT COALESCE(p.category, 'Uncategorized') AS category,
       ROUND(CAST(SUM(i.qty * i.price) AS NUMERIC), 2) AS revenue
FROM order_items i
JOIN orders o ON o.id = i.order_id
LEFT JOIN products p ON p.id = i.product_id
WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
GROUP BY COALESCE(p.category, 'Uncategorized')
ORDER BY revenue DESC;

-- Query 05: Product revenue ranking with a window function
WITH product_revenue AS (
    SELECT p.id, COALESCE(p.name, p.external_id, 'Unknown') AS product,
           SUM(i.qty * i.price) AS revenue
    FROM order_items i
    JOIN orders o ON o.id = i.order_id
    LEFT JOIN products p ON p.id = i.product_id
    WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
    GROUP BY p.id, p.name, p.external_id
)
SELECT product, ROUND(CAST(revenue AS NUMERIC), 2) AS revenue,
       RANK() OVER (ORDER BY revenue DESC) AS revenue_rank
FROM product_revenue
ORDER BY revenue_rank, product;

-- Query 06: Revenue by customer state
SELECT COALESCE(c.state, 'Unknown') AS state,
       ROUND(CAST(SUM(i.qty * i.price) AS NUMERIC), 2) AS revenue
FROM orders o
JOIN customers c ON c.id = o.customer_id
JOIN order_items i ON i.order_id = o.id
WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
GROUP BY COALESCE(c.state, 'Unknown')
ORDER BY revenue DESC;

-- Query 07: Customer order frequency and lifetime revenue
SELECT COALESCE(c.customer_unique_id, CAST(c.id AS VARCHAR)) AS customer,
       COUNT(DISTINCT o.id) AS order_count,
       ROUND(CAST(SUM(i.qty * i.price) AS NUMERIC), 2) AS lifetime_revenue
FROM customers c
JOIN orders o ON o.customer_id = c.id
JOIN order_items i ON i.order_id = o.id
WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
GROUP BY COALESCE(c.customer_unique_id, CAST(c.id AS VARCHAR))
ORDER BY lifetime_revenue DESC;

-- Query 08: Overall repeat-customer rate using a CTE
WITH customer_orders AS (
    SELECT COALESCE(c.customer_unique_id, CAST(c.id AS VARCHAR)) AS customer,
           COUNT(DISTINCT o.id) AS order_count
    FROM customers c
    JOIN orders o ON o.customer_id = c.id
    WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
    GROUP BY COALESCE(c.customer_unique_id, CAST(c.id AS VARCHAR))
)
SELECT COUNT(*) AS customers,
       SUM(CASE WHEN order_count > 1 THEN 1 ELSE 0 END) AS repeat_customers,
       ROUND(CAST(100.0 * SUM(CASE WHEN order_count > 1 THEN 1 ELSE 0 END)
             / NULLIF(COUNT(*), 0) AS NUMERIC), 2) AS repeat_customer_rate_percent
FROM customer_orders;

-- Query 09: Customer monthly retention by first-purchase cohort
WITH customer_months AS (
    SELECT DISTINCT COALESCE(c.customer_unique_id, CAST(c.id AS VARCHAR)) AS customer,
           substr(CAST(o.order_date AS VARCHAR), 1, 7) AS activity_month
    FROM customers c
    JOIN orders o ON o.customer_id = c.id
    WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
),
cohorts AS (
    SELECT customer, MIN(activity_month) AS cohort_month
    FROM customer_months
    GROUP BY customer
)
SELECT cohorts.cohort_month, customer_months.activity_month,
       (CAST(substr(customer_months.activity_month, 1, 4) AS INTEGER)
        - CAST(substr(cohorts.cohort_month, 1, 4) AS INTEGER)) * 12
       + CAST(substr(customer_months.activity_month, 6, 2) AS INTEGER)
       - CAST(substr(cohorts.cohort_month, 6, 2) AS INTEGER) AS months_since_first_order,
       COUNT(DISTINCT customer_months.customer) AS retained_customers
FROM cohorts
JOIN customer_months ON customer_months.customer = cohorts.customer
GROUP BY cohorts.cohort_month, customer_months.activity_month
ORDER BY cohorts.cohort_month, customer_months.activity_month;

-- Query 10: Order counts and cancellation rate by status
SELECT COALESCE(status, 'Unknown') AS status,
       COUNT(*) AS orders,
       ROUND(CAST(100.0 * COUNT(*) /
             NULLIF((SELECT COUNT(*) FROM orders), 0) AS NUMERIC), 2) AS order_share_percent
FROM orders
GROUP BY COALESCE(status, 'Unknown')
ORDER BY orders DESC;

-- Query 11: Units sold and revenue by category
SELECT COALESCE(p.category, 'Uncategorized') AS category,
       SUM(i.qty) AS units_sold,
       ROUND(CAST(SUM(i.qty * i.price) AS NUMERIC), 2) AS revenue
FROM order_items i
JOIN orders o ON o.id = i.order_id
LEFT JOIN products p ON p.id = i.product_id
WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
GROUP BY COALESCE(p.category, 'Uncategorized')
ORDER BY revenue DESC;

-- Query 12: Payment method value and share
SELECT COALESCE(payment_type, 'Unknown') AS payment_method,
       ROUND(CAST(SUM(value) AS NUMERIC), 2) AS payment_value,
       ROUND(CAST(100.0 * SUM(value) /
             NULLIF((SELECT SUM(value) FROM payments), 0) AS NUMERIC), 2) AS value_share_percent
FROM payments
GROUP BY COALESCE(payment_type, 'Unknown')
ORDER BY payment_value DESC;

-- Query 13: Review score distribution
SELECT score, COUNT(*) AS review_count,
       ROUND(CAST(100.0 * COUNT(*) / NULLIF((SELECT COUNT(*) FROM reviews), 0) AS NUMERIC), 2)
           AS review_share_percent
FROM reviews
GROUP BY score
ORDER BY score DESC;

-- Query 14: Average order review score attributed to each category in that order
WITH category_reviews AS (
    SELECT DISTINCT COALESCE(p.category, 'Uncategorized') AS category,
           r.id AS review_id, r.score
    FROM reviews r
    JOIN orders o ON o.id = r.order_id
    JOIN order_items i ON i.order_id = o.id
    LEFT JOIN products p ON p.id = i.product_id
)
SELECT category, ROUND(CAST(AVG(score) AS NUMERIC), 2) AS average_review_score,
       COUNT(review_id) AS review_count
FROM category_reviews
GROUP BY category
ORDER BY average_review_score DESC, review_count DESC;

-- Query 15: Freight cost share of sales by customer state
SELECT COALESCE(c.state, 'Unknown') AS state,
       ROUND(CAST(SUM(i.freight_value) AS NUMERIC), 2) AS freight_value,
       ROUND(CAST(SUM(i.qty * i.price) AS NUMERIC), 2) AS item_revenue,
       ROUND(CAST(100.0 * SUM(i.freight_value) /
             NULLIF(SUM(i.qty * i.price), 0) AS NUMERIC), 2) AS freight_share_percent
FROM orders o
JOIN customers c ON c.id = o.customer_id
JOIN order_items i ON i.order_id = o.id
GROUP BY COALESCE(c.state, 'Unknown')
ORDER BY freight_share_percent DESC;

-- Query 16: Late delivery rate by customer state
SELECT COALESCE(c.state, 'Unknown') AS state,
       COUNT(*) AS delivered_orders,
       SUM(CASE WHEN o.delivered_at > o.estimated_delivery_at THEN 1 ELSE 0 END)
           AS late_orders,
       ROUND(CAST(100.0 * SUM(CASE WHEN o.delivered_at > o.estimated_delivery_at
                              THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0) AS NUMERIC), 2)
           AS late_delivery_rate_percent
FROM orders o
JOIN customers c ON c.id = o.customer_id
WHERE o.delivered_at IS NOT NULL AND o.estimated_delivery_at IS NOT NULL
GROUP BY COALESCE(c.state, 'Unknown')
ORDER BY late_delivery_rate_percent DESC;

-- Query 17: Monthly product ranking
WITH monthly_products AS (
    SELECT substr(CAST(o.order_date AS VARCHAR), 1, 7) AS month,
           COALESCE(p.name, p.external_id, 'Unknown') AS product,
           SUM(i.qty * i.price) AS revenue
    FROM orders o
    JOIN order_items i ON i.order_id = o.id
    LEFT JOIN products p ON p.id = i.product_id
    WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
    GROUP BY substr(CAST(o.order_date AS VARCHAR), 1, 7), p.id, p.name, p.external_id
)
SELECT month, product, ROUND(CAST(revenue AS NUMERIC), 2) AS revenue,
       ROW_NUMBER() OVER (PARTITION BY month ORDER BY revenue DESC) AS product_rank
FROM monthly_products
ORDER BY month, product_rank;

-- Query 18: Three-month moving average of monthly revenue
WITH monthly_revenue AS (
    SELECT substr(CAST(o.order_date AS VARCHAR), 1, 7) AS month,
           SUM(i.qty * i.price) AS revenue
    FROM orders o
    JOIN order_items i ON i.order_id = o.id
    WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
    GROUP BY substr(CAST(o.order_date AS VARCHAR), 1, 7)
)
SELECT month, ROUND(CAST(revenue AS NUMERIC), 2) AS revenue,
       ROUND(CAST(AVG(revenue) OVER (
           ORDER BY month ROWS BETWEEN 2 PRECEDING AND CURRENT ROW
       ) AS NUMERIC), 2) AS moving_average_3_months
FROM monthly_revenue
ORDER BY month;

-- Query 19: First and most recent purchase for each customer
SELECT COALESCE(c.customer_unique_id, CAST(c.id AS VARCHAR)) AS customer,
       MIN(o.order_date) AS first_order_date,
       MAX(o.order_date) AS latest_order_date,
       COUNT(DISTINCT o.id) AS order_count
FROM customers c
JOIN orders o ON o.customer_id = c.id
GROUP BY COALESCE(c.customer_unique_id, CAST(c.id AS VARCHAR))
ORDER BY latest_order_date DESC;

-- Query 20: New versus returning customer revenue by month
WITH customer_first_order AS (
    SELECT COALESCE(c.customer_unique_id, CAST(c.id AS VARCHAR)) AS customer,
           MIN(o.order_date) AS first_order_date
    FROM customers c
    JOIN orders o ON o.customer_id = c.id
    WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
    GROUP BY COALESCE(c.customer_unique_id, CAST(c.id AS VARCHAR))
)
SELECT substr(CAST(o.order_date AS VARCHAR), 1, 7) AS month,
       CASE WHEN substr(CAST(o.order_date AS VARCHAR), 1, 7) =
                      substr(CAST(first_order.first_order_date AS VARCHAR), 1, 7)
            THEN 'New' ELSE 'Returning' END AS customer_type,
       ROUND(CAST(SUM(i.qty * i.price) AS NUMERIC), 2) AS revenue
FROM orders o
JOIN customers c ON c.id = o.customer_id
JOIN customer_first_order first_order
  ON first_order.customer = COALESCE(c.customer_unique_id, CAST(c.id AS VARCHAR))
JOIN order_items i ON i.order_id = o.id
WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
GROUP BY substr(CAST(o.order_date AS VARCHAR), 1, 7), customer_type
ORDER BY month, customer_type;

-- Query 21: Monthly cancellation rate
SELECT substr(CAST(order_date AS VARCHAR), 1, 7) AS month,
       COUNT(*) AS total_orders,
       SUM(CASE WHEN LOWER(COALESCE(status, '')) IN ('canceled', 'cancelled')
                THEN 1 ELSE 0 END) AS canceled_orders,
       ROUND(CAST(100.0 * SUM(CASE WHEN LOWER(COALESCE(status, ''))
                                   IN ('canceled', 'cancelled')
                              THEN 1 ELSE 0 END) /
             NULLIF(COUNT(*), 0) AS NUMERIC), 2) AS cancellation_rate_percent
FROM orders
GROUP BY substr(CAST(order_date AS VARCHAR), 1, 7)
ORDER BY month;

-- Query 22: Payment installment distribution
SELECT installments, COUNT(*) AS payment_count,
       ROUND(CAST(AVG(value) AS NUMERIC), 2) AS average_payment_value,
       ROUND(CAST(SUM(value) AS NUMERIC), 2) AS total_payment_value
FROM payments
GROUP BY installments
ORDER BY installments;

-- Query 23: Month-over-month regional revenue change using LAG
WITH regional_monthly AS (
    SELECT COALESCE(c.state, 'Unknown') AS state,
           substr(CAST(o.order_date AS VARCHAR), 1, 7) AS month,
           SUM(i.qty * i.price) AS revenue
    FROM orders o
    JOIN customers c ON c.id = o.customer_id
    JOIN order_items i ON i.order_id = o.id
    WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
    GROUP BY COALESCE(c.state, 'Unknown'), substr(CAST(o.order_date AS VARCHAR), 1, 7)
),
with_previous AS (
    SELECT state, month, revenue,
           LAG(revenue) OVER (PARTITION BY state ORDER BY month) AS previous_revenue
    FROM regional_monthly
)
SELECT state, month, ROUND(CAST(revenue AS NUMERIC), 2) AS revenue,
       ROUND(CAST(previous_revenue AS NUMERIC), 2) AS previous_revenue,
       ROUND(CAST(100.0 * (revenue - previous_revenue) /
             NULLIF(previous_revenue, 0) AS NUMERIC), 2) AS growth_percent
FROM with_previous
ORDER BY state, month;

-- Query 24: Seller revenue ranking within each state
WITH seller_sales AS (
    SELECT s.id, COALESCE(s.state, 'Unknown') AS state,
           COALESCE(s.external_id, CAST(s.id AS VARCHAR)) AS seller,
           SUM(i.qty * i.price) AS revenue
    FROM sellers s
    JOIN order_items i ON i.seller_id = s.id
    JOIN orders o ON o.id = i.order_id
    WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
    GROUP BY s.id, s.state, s.external_id
)
SELECT state, seller, ROUND(CAST(revenue AS NUMERIC), 2) AS revenue,
       RANK() OVER (PARTITION BY state ORDER BY revenue DESC) AS state_rank
FROM seller_sales
ORDER BY state, state_rank;

-- Query 25: Product contribution to total revenue using a window aggregate
WITH product_sales AS (
    SELECT COALESCE(p.name, p.external_id, 'Unknown') AS product,
           SUM(i.qty * i.price) AS revenue
    FROM order_items i
    JOIN orders o ON o.id = i.order_id
    LEFT JOIN products p ON p.id = i.product_id
    WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
    GROUP BY p.id, p.name, p.external_id
)
SELECT product, ROUND(CAST(revenue AS NUMERIC), 2) AS revenue,
       ROUND(CAST(100.0 * revenue / NULLIF(SUM(revenue) OVER (), 0) AS NUMERIC), 2)
           AS revenue_contribution_percent
FROM product_sales
ORDER BY revenue DESC;

-- Query 26: Average basket size and item revenue by order
SELECT o.id AS order_id, o.order_date,
       SUM(i.qty) AS total_units,
       COUNT(i.id) AS line_items,
       ROUND(CAST(SUM(i.qty * i.price) AS NUMERIC), 2) AS item_revenue
FROM orders o
JOIN order_items i ON i.order_id = o.id
GROUP BY o.id, o.order_date
ORDER BY item_revenue DESC;

-- Query 27: Products with no recorded order items
SELECT p.id, p.external_id, p.name, p.category
FROM products p
LEFT JOIN order_items i ON i.product_id = p.id
WHERE i.id IS NULL
ORDER BY p.category, p.name;

-- Query 28: Top customer by revenue in each customer state
WITH customer_sales AS (
    SELECT c.state, COALESCE(c.customer_unique_id, CAST(c.id AS VARCHAR)) AS customer,
           SUM(i.qty * i.price) AS revenue
    FROM customers c
    JOIN orders o ON o.customer_id = c.id
    JOIN order_items i ON i.order_id = o.id
    WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
    GROUP BY c.state, COALESCE(c.customer_unique_id, CAST(c.id AS VARCHAR))
),
ranked_customers AS (
    SELECT state, customer, revenue,
           ROW_NUMBER() OVER (PARTITION BY state ORDER BY revenue DESC) AS state_rank
    FROM customer_sales
)
SELECT state, customer, ROUND(CAST(revenue AS NUMERIC), 2) AS revenue
FROM ranked_customers
WHERE state_rank = 1
ORDER BY state;

-- Query 29: Order value quartiles using NTILE
WITH order_totals AS (
    SELECT o.id AS order_id, SUM(i.qty * i.price) AS order_revenue
    FROM orders o
    JOIN order_items i ON i.order_id = o.id
    WHERE LOWER(COALESCE(o.status, '')) NOT IN ('canceled', 'cancelled')
    GROUP BY o.id
),
segmented AS (
    SELECT order_id, order_revenue,
           NTILE(4) OVER (ORDER BY order_revenue) AS revenue_quartile
    FROM order_totals
)
SELECT revenue_quartile, COUNT(*) AS order_count,
       ROUND(CAST(AVG(order_revenue) AS NUMERIC), 2) AS average_order_revenue,
       ROUND(CAST(MIN(order_revenue) AS NUMERIC), 2) AS minimum_order_revenue,
       ROUND(CAST(MAX(order_revenue) AS NUMERIC), 2) AS maximum_order_revenue
FROM segmented
GROUP BY revenue_quartile
ORDER BY revenue_quartile;

-- Query 30: Difference between order item totals and payment totals
WITH item_totals AS (
    SELECT order_id, SUM(qty * price) AS item_total
    FROM order_items
    GROUP BY order_id
),
payment_totals AS (
    SELECT order_id, SUM(value) AS payment_total
    FROM payments
    GROUP BY order_id
)
SELECT o.id AS order_id, o.external_id,
       ROUND(CAST(COALESCE(item_totals.item_total, 0) AS NUMERIC), 2) AS item_total,
       ROUND(CAST(COALESCE(payment_totals.payment_total, 0) AS NUMERIC), 2) AS payment_total,
       ROUND(CAST(COALESCE(payment_totals.payment_total, 0)
             - COALESCE(item_totals.item_total, 0) AS NUMERIC), 2) AS payment_difference
FROM orders o
LEFT JOIN item_totals ON item_totals.order_id = o.id
LEFT JOIN payment_totals ON payment_totals.order_id = o.id
ORDER BY ABS(COALESCE(payment_totals.payment_total, 0)
             - COALESCE(item_totals.item_total, 0)) DESC;
