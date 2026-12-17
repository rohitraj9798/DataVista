# Sales forecasting model readiness

## Forecast targets and model selection

The forecaster uses one tenant-scoped dataset at a time and builds daily series
for realized revenue, distinct realized orders, and recorded product units.
Canceled and returned orders follow the existing analytics convention and are
excluded. Weekly values are calendar weeks ending Sunday; monthly values are
calendar months. The selected horizon is 7, 30, or 90 calendar days. Weekly and
monthly charts aggregate the daily forecasts; they do not represent 7 or 30
weeks/months.

The initial candidates are a 7-day seasonal-naive model and a recursive
7-day rolling mean. A random forest is considered only when its chronological
training feature set contains at least 180 daily rows. It is not assumed to be
better than the baselines. All candidates predict recursively, so later
predictions use earlier predictions rather than actual future observations.
Negative forecasts are clipped at zero; source data is not transformed.

Model selection uses an earlier recursive validation window. The selected
candidate and all baseline comparators are then evaluated on a separate,
later recursive test window. Test outcomes do not select the reported model.
MAE and RMSE are reported at the selected daily, weekly, or monthly grain.
MAPE is reported only for positive actual periods; zero and negative actuals
are excluded and counted. RMSE is used for model selection on daily validation
values.

## Minimum data requirements

The configured minimum calendar history includes two complete horizon-sized
windows: one for selection and one for the final test. These are screening
requirements, not guarantees of accuracy.

| Forecast horizon | Minimum history | Selection window | Final test window |
|---|---:|---:|---:|
| 7 days | 90 days | 7 days | 7 days |
| 30 days | 180 days | 30 days | 30 days |
| 90 days | 455 days | 90 days | 90 days |

Product-level forecasts are limited to the ten highest-volume identified
products. A product must have at least 30 distinct selling days and meet the
same horizon-specific history requirement. Product forecasts are withheld when
quantity data is missing, negative, or insufficient.

## Missing dates, zeros, and uncertainty

Daily gaps between the first and last observed sale are filled with zero. This
assumes a missing date means no activity; incomplete source capture cannot be
distinguished from a true zero without an external completeness signal.
Recorded zero values remain zero. Outliers are not silently removed or
winsorized; they can affect model choice and the error metrics.

An empirical error band is shown only when the earlier validation window
contains at least 20 daily periods or 5 weekly/monthly periods. Its width is
the 90th percentile of absolute validation residuals at the selected grain.
This is a descriptive historical error band, not a calibrated confidence or
prediction interval, and temporal dependence may reduce its coverage.

## Tenant and privacy boundaries

The API requires authentication and resolves the dataset through the existing
tenant-scoped ORM filters. Aggregation reuses `dataset_sales_frame`, which
limits rows to that dataset. The forecast response contains aggregate measures
and limited product identifiers/names only; it does not return customer IDs or
other customer-level records.

## Limitations and known risks

- Minimum-history gates do not establish that the dataset is representative or
  that seasonal patterns will persist.
- A weekly seasonal-naive baseline assumes the prior week's pattern is useful;
  the model does not detect holidays or business-specific events.
- Random-forest recursive forecasts may flatten at historical values and
  should not be interpreted as causal or guaranteed.
- Currency is provided only for dataset types with an established currency
  convention; no currency conversion is performed.
- Product forecasts can omit low-volume and newly introduced products.
- The feature has not been validated against production data or operational
  outcomes. Production readiness is not claimed.
