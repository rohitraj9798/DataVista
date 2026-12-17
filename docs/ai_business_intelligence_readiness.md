# AI Business Intelligence Assistant Readiness

## Architecture

The authenticated `/intelligence` page sends a bounded natural-language question and the selected dataset ID to `POST /api/intelligence/ask`. The route verifies the signed-in user and resolves the dataset through the existing tenant-scoped ORM. Completed synthetic datasets are excluded.

The optional language-model provider is used only to translate ordinary analytics questions into a small, allow-listed query plan. The server validates every field and executes the calculation through existing tenant-scoped analytics code. The provider never receives database rows, calculated customer lists, credentials, or SQL. No model-generated SQL is accepted or executed. If the provider is not configured or fails, a rule-based parser handles supported questions.

Forecast questions call the existing chronological forecasting module. Churn questions call the existing eligibility-checked churn model and return only aggregate risk counts and evaluation information; customer-level identifiers and scores are omitted. Business overviews reuse the existing executive dashboard, financial conventions, and data-backed alerts. Conversation turns are displayed in page memory only and are not persisted to the database or browser storage.

## Supported questions

- Actual sales and revenue by month, year, product, category, region, or status.
- Gross revenue, recorded discounts, net revenue, COGS, estimated profit, estimated loss, and profit margin.
- Order counts, identified customer counts, average order value, repeat-customer rate, and cancellation rate.
- Business overview, data-backed product performance, period-over-period changes, and existing alert recommendations.
- Daily, weekly, or monthly revenue and order forecasts for 7, 30, or 90 days; eligible product-unit demand forecasts.
- Aggregate churn-risk insights when the existing churn model reports representative-history and evaluation eligibility.

Unsupported or unavailable calculations are reported as unavailable. In particular, net revenue and estimated profit require complete discounts; estimated profit/loss and margin also require complete cost inputs. Missing financial data is not substituted with zero.

Forecast history thresholds and evaluation limits are documented in [forecasting_model_readiness.md](./forecasting_model_readiness.md). Churn is a non-contractual retail inactivity proxy, not confirmed churn; see [churn_model_readiness.md](./churn_model_readiness.md).

## AI provider configuration

The application supports a configurable OpenAI-compatible chat-completions endpoint:

```dotenv
LLM_API_KEY=...
LLM_API_BASE_URL=https://provider.example/v1/chat/completions
LLM_MODEL=provider-model-name
LLM_TIMEOUT_SECONDS=8
```

Keep the API key in an untracked secret store or `.env` file. Do not commit credentials. Remote endpoints must use HTTPS; HTTP is accepted only for localhost development. The timeout must be an integer from 1 through 120 seconds. No new provider SDK or package is required.

Only the user's question is sent to the configured provider for query planning. Users should not include personal or sensitive customer information in questions. Review provider privacy, data-retention, regional-processing, and contractual terms before enabling it.

## Security and privacy

- Authentication is required for the page and API.
- Dataset lookup and ORM reads are scoped to the authenticated company; cross-company dataset IDs are not disclosed.
- Inputs are bounded and validated. Explicit dates, filters, metric names, groupings, and limits are validated server-side.
- The LLM has no database connection and cannot select SQL or add unrecognized query-plan fields.
- Answers are calculated server-side from one selected tenant dataset. Customer-level churn predictions are not included in assistant responses.
- Frontend text is rendered as text, not trusted HTML.
- The optional provider key stays server-side and is never returned in API responses.

## Limitations

- The LLM is a query planner, not an unrestricted conversational generator. Answers and recommendations are derived from deterministic calculations and existing thresholds.
- Rule-based parsing is intentionally limited; ambiguous questions may need to be rephrased with a metric, time range, or grouping.
- The dataset must contain sufficient, representative history for forecasts and churn evaluation. Insufficient-data responses do not fabricate predictions.
- Forecast uncertainty bands are empirical error bands, not guaranteed intervals. Forecast outputs are estimates, not actual results.
- Churn scores use the existing 90-day inactivity proxy and remain estimates, not confirmed customer loss.
- Conversation history is temporary page-session UI state and is cleared on reload or with the Clear action.
- Provider outages, timeouts, invalid responses, or unavailable credentials fall back to the rule-based query planner.

## Deployment requirements

Before enabling in a real deployment, configure and protect provider credentials, approve the provider and data-processing terms, use HTTPS, set a suitable timeout, monitor provider failures and spend, and test the application against representative tenant data. Confirm tenant-scoped access controls, forecast/churn eligibility, retention policy, and data-source accounting conventions in the target environment. This implementation has not been deployed or validated against production data and is not a production-readiness certification.
