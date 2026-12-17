# Customer inactivity-risk model readiness

## Definition and scope

The current target is a **90-day no-purchase proxy**: at a historical snapshot, a
customer is labeled inactive when there is no non-canceled purchase during the
following 90 days. The target is not a confirmed churn event. It is only a
candidate definition for non-contractual, repeat-purchase retail and must be
approved against the business's actual purchase cadence before operational use.
It is not suitable without revision for subscriptions, contracts, seasonal
purchases, or businesses with naturally long repurchase cycles.

Features use orders dated on or before each snapshot. Canceled and returned
orders are not treated as purchases; their recent rates are retained as
behavioral features. Historical labels use the future 90-day outcome window.
Evaluation is time-ordered, and training snapshots whose outcome windows overlap
the validation period are purged.

## Fail-closed data gates

The application does not produce scores unless the dataset has at least:

- 30 identified customers;
- 20 customers with repeat purchases;
- 365 days of recorded history;
- five historical snapshots, adequate independent training/validation
  customers, and at least five examples of each class in both periods.

These are conservative screening gates, not statistical guarantees or evidence
of model reliability. Even passing them requires a business-approved target,
representative data, and a review of holdout performance against a
majority-class baseline before using predictions.

The model is a standardized logistic-regression baseline. Its API reports
precision, recall, F1, ROC-AUC, class counts, a confusion matrix, and a
majority-class baseline. Risk explanations describe positive model feature
contributions; they are not causal explanations. Retention suggestions are
experiments to evaluate, not guaranteed interventions.

## Data collection and evaluation plan

1. Confirm the business model, normal repeat-purchase cadence, seasonality,
   returns/cancellations policy, and the meaning of a retained customer with the
   business owner.
2. Collect tenant-scoped customer/order history with stable pseudonymous
   customer identifiers, order timestamps, final order status, returns, and
   cancellations. Avoid adding names, email addresses, or other direct
   identifiers to the feature set.
3. Gather representative coverage of multiple purchase cycles and seasonal
   periods. The current 90-day horizon should only be retained if it is
   defensible for that business; otherwise define and version a cadence-based
   horizon before training.
4. Evaluate on later, untouched time periods and compare against a
   majority-class baseline. Report independent customer counts, class balance,
   confusion matrix, precision, recall, F1, and ROC-AUC. Review calibration and
   performance across relevant customer cohorts before any user-facing
   operational use.
5. Keep estimates labeled as risk estimates, monitor drift and outcomes, and
   retrain only under a documented review process.

No claim of production predictive reliability is made by this implementation.
