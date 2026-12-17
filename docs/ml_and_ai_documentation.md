# ML and AI documentation

DataVista's prediction and language features are analytical decision support,
not automated business decisions. Eligibility checks can withhold outputs when
data is incomplete or insufficient.

## Sales forecasting

### Supported output

- Revenue and order-volume forecasts.
- Unit-volume forecasts when quantities are complete, non-negative, and
  product identifiers are usable.
- Product-level demand forecasts for eligible items among the ten
  highest-volume products considered.
- 7-, 30-, or 90-day forecast horizons.
- Daily, weekly, or monthly aggregation.
- Historical actual versus validation predictions and future predictions.
- An empirical error-based uncertainty range when the validation data supports
  it; it is not a guarantee of calibrated coverage.

### Eligibility and models

The daily history is regularized across calendar dates. Minimum history is
90 days for a 7-day forecast, 180 days for 30 days, and 455 days for 90 days.
The forecasts return an explicit insufficient-history state rather than
manufacturing a result. Product demand also requires at least 30 active selling
days for an individual product.

Candidate models include a 7-day seasonal-naive baseline and 7-day rolling mean.
A Random Forest candidate is considered only when its training features meet
the implementation's minimum history condition. Candidate selection uses an
earlier chronological recursive validation window; a later holdout remains
untouched for evaluation, after which the selected model is refit on available
history. The returned metrics include error summaries such as MAE, RMSE, and
MAPE where mathematically applicable. MAPE excludes zero and negative actuals
and reports that limitation.

Missing calendar dates are filled with zero sales or demand. This assumes that
no source rows on a date means no activity; if the export is incomplete, the
result can be biased. Outliers, promotions, holidays, catalog changes, and
structural breaks are not automatically explained. Negative point forecasts
are clipped to zero.

Profit forecasts are not implemented. A natural-language question asking for
future profit must not be interpreted as a validated profit prediction.

## Churn-risk proxy

The label is an operational non-contractual retail proxy: no non-canceled
purchase in the next 90 days. The code creates time-ordered customer snapshots,
uses a purged chronological train/validation split so training labels do not
overlap the validation start, and fits preprocessing on training data.

Eligibility includes at least:

- 30 identified customers.
- 20 repeat-purchase customers.
- 365 days of history.
- Five or more historical snapshots.
- Adequate independent customers and examples in both classes in training and
  validation.

The model is a standardized logistic regression with class weighting, evaluated
against a majority-class baseline. Returned classification metrics include
accuracy, precision, recall, F1, ROC AUC when both classes are present, and a
confusion matrix. Risk bands are low at or below 40%, medium above 40% through
70%, and high above 70%. The API can return customer keys and behavior
features; treat those outputs as sensitive business data.

This score is not a confirmed churn event. The 90-day window may be inappropriate
for businesses with longer purchase cycles. Class balance, customer identity
quality, marketing actions, and data capture affect reliability; the model has
not been validated on production outcomes.

## Customer segmentation and business alerts

Customer segmentation and health/alert calculations use the selected dataset
and currently available activity fields. They are descriptive summaries, not
causal claims or independently validated recommendations. Missing identifiers
reduce the population that can be analyzed.

## AI Business Intelligence Assistant

### Request flow

The assistant supports an allowlist of metrics (revenue, gross/net revenue,
discounts, COGS, estimated profit/loss, margin, orders, units, customers, AOV,
repeat-customer rate, and cancellation rate) and groupings (month, year,
category, region, product, and status). It can route forecast and churn
questions to the existing model functions.

With no `LLM_API_KEY`, a deterministic rule-based parser creates the plan. With
a configured OpenAI-compatible endpoint, the service sends the question and
fixed planning instructions and expects a JSON plan. The result is checked for
allowed keys, metrics, groupings, dates, filters, and limits before the
application runs its own tenant-scoped analytics. Arbitrary SQL and commands
are not accepted or executed.

The remote provider receives the user's question and fixed planning schema; it
does not receive database rows or computed query results through this path.
Questions themselves may contain personal or confidential information, so
users should avoid submitting such details unless the configured provider and
organization have approved that data flow.

### Configuration and failure behavior

Configuration uses server-side `LLM_API_KEY`, `LLM_API_BASE_URL`, `LLM_MODEL`,
and `LLM_TIMEOUT_SECONDS`. Remote URLs must use HTTPS; HTTP is allowed only for
localhost. The key is not returned to the browser. Provider, network, timeout,
or parsing failures are logged without the key and fall back to the rule-based
parser. Review provider data handling before enabling the integration.

### Financial semantics

The assistant uses existing analytics and financial routines. Revenue labels
and financial availability depend on source fields. Discounts must be complete
to calculate net revenue, and unit costs must be complete to calculate COGS.
Estimated profit requires both; unavailable profit is returned as unavailable,
not zero. Predictions are identified as forecasts rather than actuals.

## Reproducibility and limitations

- Models are fit at request time; there is no model registry, scheduled
  retraining service, or persisted model artifact lifecycle.
- Random Forest is a candidate, not an unconditional improvement over a
  baseline.
- Thresholds and model choices are implementation defaults, not business-wide
  standards.
- Synthetic data is explicitly marked and excluded from normal real-dataset
  intelligence endpoints.
- No production dataset, deployment, latency target, business outcome, or
  generalization claim is represented by the repository tests.
