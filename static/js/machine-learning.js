(() => {
  const root = document.querySelector("[data-ml-root]");
  if (!root) return;

  const datasetId = root.dataset.datasetId;
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const chartColors = ["#a38bff", "#70a5ff", "#72dfc4"];
  let forecastChart = null;
  let forecastRequestId = 0;

  const text = (element, value) => {
    if (element) element.textContent = value ?? "";
  };
  const appendCell = (row, value, align = false) => {
    const cell = document.createElement("td");
    cell.textContent = value === null || value === undefined ? "—" : String(value);
    if (align) cell.className = "align-right";
    row.append(cell);
  };
  const money = (value, currency) => {
    if (value === null || value === undefined || !Number.isFinite(Number(value))) return "Unavailable";
    const options = { maximumFractionDigits: 2, minimumFractionDigits: 2 };
    return currency
      ? new Intl.NumberFormat(undefined, { ...options, style: "currency", currency }).format(Number(value))
      : new Intl.NumberFormat(undefined, options).format(Number(value));
  };
  const showError = (elementId, error) => {
    const element = document.getElementById(elementId);
    if (element) {
      element.hidden = false;
      text(element, error.message || "Unable to load model results.");
    }
  };
  const getJson = async (endpoint, extraParams = {}) => {
    const params = new URLSearchParams({ dataset_id: datasetId, ...extraParams });
    const response = await fetch(`${endpoint}?${params}`);
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "Unable to load model results.");
    return payload;
  };

  const renderForecast = (data) => {
    text(document.getElementById("forecast-status"), data.status);
    const empty = document.getElementById("forecast-empty");
    const canvas = document.getElementById("forecast-chart");
    const clearForecastChart = (message) => {
      forecastChart?.destroy();
      forecastChart = null;
      canvas.style.display = "none";
      empty.hidden = false;
      text(empty, message);
    };
    if (data.status !== "ready") {
      clearForecastChart(data.message);
      document.getElementById("forecast-model-rows").replaceChildren();
      text(document.getElementById("forecast-total"), "Unavailable");
      text(document.getElementById("forecast-best"), "—");
      text(document.getElementById("forecast-rmse"), "—");
      text(document.getElementById("forecast-history"), data.history_days ?? "—");
      const productBody = document.getElementById("forecast-product-rows");
      productBody.replaceChildren();
      const row = document.createElement("tr");
      appendCell(row, data.message || "Insufficient history for product demand.");
      row.firstElementChild.colSpan = 5;
      productBody.append(row);
      return;
    }

    const metric = document.getElementById("forecast-metric").value;
    const metricResult = data.series[metric];
    const measureLabels = {
      revenue: "Revenue",
      orders: "Expected orders",
      units: "Expected units",
    };
    const formatMeasure = (value) => metric === "revenue"
      ? money(value, data.currency)
      : Number(value).toLocaleString(undefined, { maximumFractionDigits: 1 });
    const total = metricResult.status === "ready"
      ? metricResult.forecast.reduce((sum, point) => sum + point.predicted, 0)
      : null;
    text(document.getElementById("forecast-total"), total === null ? "Unavailable" : formatMeasure(total));
    text(
      document.getElementById("forecast-total-label"),
      `${measureLabels[metric]} · next ${data.horizon_days} days`,
    );
    text(document.getElementById("forecast-history"), data.history_days);
    text(document.getElementById("forecast-method"), data.forecast_method);

    if (metricResult.status !== "ready") {
      clearForecastChart(metricResult.message || "This measure has insufficient history.");
      document.getElementById("forecast-model-rows").replaceChildren();
      const row = document.createElement("tr");
      appendCell(row, metricResult.message || "This measure has insufficient history.");
      row.firstElementChild.colSpan = 6;
      document.getElementById("forecast-model-rows").append(row);
      text(document.getElementById("forecast-best"), "Unavailable");
      text(document.getElementById("forecast-rmse"), "Unavailable");
      return;
    }

    const selectedModel = metricResult.models.find(
      (model) => model.model === metricResult.selected_model,
    );
    text(document.getElementById("forecast-best"), metricResult.selected_model.replaceAll("_", " "));
    text(
      document.getElementById("forecast-rmse"),
      selectedModel?.rmse === null || selectedModel?.rmse === undefined
        ? "N/A"
        : formatMeasure(selectedModel.rmse),
    );
    const uncertaintyText = metricResult.uncertainty.supported
      ? metricResult.uncertainty.method
      : metricResult.uncertainty.message;
    text(
      document.getElementById("forecast-warning"),
      `${metricResult.uncertainty.supported ? "Empirical error band available. " : ""}${uncertaintyText}`,
    );
    text(
      document.getElementById("forecast-validation-note"),
      `${metricResult.selection_window.method} Selection: ${metricResult.selection_window.start}–${metricResult.selection_window.end}. ${metricResult.test_window.method} Test: ${metricResult.test_window.start}–${metricResult.test_window.end}. ${data.mape_note} ${data.history_note}`,
    );

    const modelBody = document.getElementById("forecast-model-rows");
    modelBody.replaceChildren();
    metricResult.models.forEach((model) => {
      const row = document.createElement("tr");
      appendCell(row, model.label);
      appendCell(row, formatMeasure(model.selection_validation_rmse), true);
      appendCell(row, formatMeasure(model.mae), true);
      appendCell(row, formatMeasure(model.rmse), true);
      appendCell(
        row,
        model.mape_percent === null ? "N/A" : `${model.mape_percent}%`,
        true,
      );
      appendCell(row, `${model.mape_eligible_periods} / ${model.validation_periods}`, true);
      if (model.model === metricResult.selected_model) row.className = "model-selected-row";
      modelBody.append(row);
    });

    const productBody = document.getElementById("forecast-product-rows");
    productBody.replaceChildren();
    const products = data.product_demand.products || [];
    if (products.length) {
      products.forEach((product) => {
        const row = document.createElement("tr");
        appendCell(row, product.product_name);
        appendCell(row, product.historical_active_days, true);
        appendCell(row, product.selected_model.replaceAll("_", " "));
        appendCell(row, product.forecast_units, true);
        appendCell(
          row,
          product.uncertainty.supported ? "Empirical band" : "Unavailable",
          true,
        );
        productBody.append(row);
      });
    } else {
      const row = document.createElement("tr");
      appendCell(row, data.product_demand.message || "No eligible product history.");
      row.firstElementChild.colSpan = 5;
      productBody.append(row);
    }

    if (!window.Chart) {
      clearForecastChart("Chart library is unavailable; validation values remain available in the table.");
      return;
    }
    empty.hidden = true;
    canvas.style.display = "block";
    forecastChart?.destroy();
    const labels = [
      ...metricResult.validation.map((point) => point.date),
      ...metricResult.forecast.map((point) => point.date),
    ];
    const chartData = [...metricResult.validation.map((point) => point.actual), ...metricResult.forecast.map(() => null)];
    const testPredictions = [...metricResult.validation.map((point) => point.predicted), ...metricResult.forecast.map(() => null)];
    const futurePredictions = [...metricResult.validation.map(() => null), ...metricResult.forecast.map((point) => point.predicted)];
    const lowerBounds = [...metricResult.validation.map(() => null), ...metricResult.forecast.map((point) => point.lower ?? null)];
    const upperBounds = [...metricResult.validation.map(() => null), ...metricResult.forecast.map((point) => point.upper ?? null)];
    const isRevenue = metric === "revenue";
    const formatAxis = (value) => isRevenue
      ? money(value, data.currency)
      : Number(value).toLocaleString(undefined, { maximumFractionDigits: 1 });
    forecastChart = new window.Chart(canvas, {
      type: "line",
      data: {
        labels,
        datasets: [
          { label: "Test actual", data: chartData, borderColor: chartColors[0], pointRadius: 1, tension: 0.2 },
          { label: "Test predicted", data: testPredictions, borderColor: chartColors[1], pointRadius: 1, borderDash: [4, 3], tension: 0.2 },
          { label: "Forecast", data: futurePredictions, borderColor: chartColors[2], pointRadius: 0, borderDash: [5, 4], tension: 0.2 },
          { label: "Error band lower", data: lowerBounds, borderColor: "transparent", pointRadius: 0 },
          { label: "Empirical error band", data: upperBounds, borderColor: "transparent", backgroundColor: "rgba(114,223,196,.14)", pointRadius: 0, fill: "-1" },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { intersect: false, mode: "index" },
        plugins: {
          legend: {
            position: "bottom",
            labels: { filter: (item) => !item.text.startsWith("Error band") },
          },
        },
        scales: {
          x: { ticks: { maxTicksLimit: 10, maxRotation: 0 }, grid: { display: false } },
          y: {
            beginAtZero: true,
            ticks: { callback: formatAxis },
          },
        },
      },
    });
  };

  const loadForecast = async () => {
    const requestId = ++forecastRequestId;
    const horizon = document.getElementById("forecast-horizon").value;
    const granularity = document.getElementById("forecast-granularity").value;
    try {
      const data = await getJson(root.dataset.forecastUrl, { horizon, granularity });
      if (requestId !== forecastRequestId) return;
      renderForecast(data);
    } catch (error) {
      if (requestId !== forecastRequestId) return;
      showError("forecast-empty", error);
    }
  };

  const renderSegments = (data) => {
    text(document.getElementById("segments-status"), data.status);
    text(
      document.getElementById("segments-method"),
      `${data.model.message}${data.model.silhouette_score === null ? "" : ` Silhouette score: ${data.model.silhouette_score}.`}`,
    );
    const countGrid = document.getElementById("segment-counts");
    countGrid.replaceChildren();
    Object.entries(data.segment_counts).forEach(([name, count]) => {
      const card = document.createElement("article");
      const strong = document.createElement("strong");
      strong.textContent = String(count);
      const label = document.createElement("span");
      label.textContent = name;
      card.append(strong, label);
      countGrid.append(card);
    });
    const body = document.getElementById("segment-rows");
    body.replaceChildren();
    data.customers.forEach((customer) => {
      const row = document.createElement("tr");
      appendCell(row, customer.customer_id);
      appendCell(row, customer.segment);
      appendCell(row, customer.recency_days, true);
      appendCell(row, customer.frequency, true);
      appendCell(row, money(customer.monetary, data.currency), true);
      appendCell(row, customer.cluster ?? "Not trained", true);
      body.append(row);
    });
    if (!data.customers.length) {
      const row = document.createElement("tr");
      appendCell(row, "No identified customer purchase history is available.");
      row.firstElementChild.colSpan = 6;
      body.append(row);
    }
  };

  const metricCard = (name, value) => {
    const card = document.createElement("article");
    const label = document.createElement("span");
    const result = document.createElement("strong");
    label.textContent = name;
    result.textContent = value === null || value === undefined ? "N/A" : String(value);
    card.append(label, result);
    return card;
  };

  const renderChurn = (data) => {
    text(document.getElementById("churn-status"), data.status);
    text(document.getElementById("churn-definition"), data.definition);
    const metrics = document.getElementById("churn-evaluation");
    metrics.replaceChildren();
    if (data.evaluation) {
      const evaluation = data.evaluation;
      if (evaluation.accuracy !== undefined) {
        metrics.append(
          metricCard("Accuracy", evaluation.accuracy),
          metricCard("Precision", evaluation.precision),
          metricCard("Recall", evaluation.recall),
          metricCard("F1", evaluation.f1),
          metricCard("ROC-AUC", evaluation.roc_auc),
          metricCard("Majority baseline F1", evaluation.baseline?.f1),
        );
        const note = document.createElement("p");
        note.className = "ml-note ml-full-width";
        note.textContent =
          `${evaluation.method} ${evaluation.training_examples} training examples; ${evaluation.validation_examples} later validation examples (${evaluation.validation_start}–${evaluation.validation_end}). Validation confusion matrix (actual rows: not inactive, inactive proxy; predicted columns in same order): ${JSON.stringify(evaluation.confusion_matrix)}.`;
        metrics.append(note);
      } else {
        metrics.append(
          metricCard("Evaluation", data.message || "Insufficient validation data"),
          metricCard("Majority baseline F1", evaluation.baseline?.f1),
        );
      }
    } else {
      metrics.append(
        metricCard("Evaluation", data.message || "Unavailable"),
        metricCard("Independent customers", data.eligibility?.identified_customers),
        metricCard("Repeat customers", data.eligibility?.repeat_purchase_customers),
        metricCard("History days", data.eligibility?.history_days),
      );
    }
    const eligibility = document.getElementById("churn-eligibility");
    text(
      eligibility,
      `Scores are model estimates, not confirmed churn. Minimum screening thresholds are data sufficiency checks, not proof of predictive reliability. ${data.prediction_note || ""}`,
    );

    const riskGrid = document.getElementById("churn-risk-counts");
    riskGrid.replaceChildren();
    Object.entries(data.risk_counts).forEach(([band, count]) => {
      const card = document.createElement("article");
      card.className = `risk-${band}`;
      const strong = document.createElement("strong");
      strong.textContent = String(count);
      const label = document.createElement("span");
      label.textContent = `${band} risk`;
      card.append(strong, label);
      riskGrid.append(card);
    });

    const recommendations = document.getElementById("churn-recommendations");
    recommendations.replaceChildren();
    (data.recommendations || []).forEach((recommendation) => {
      const item = document.createElement("li");
      item.textContent = recommendation;
      recommendations.append(item);
    });

    const body = document.getElementById("churn-rows");
    body.replaceChildren();
    data.predictions.forEach((customer) => {
      const row = document.createElement("tr");
      appendCell(row, customer.customer_id);
      appendCell(row, customer.risk_band);
      appendCell(row, `${customer.risk_percent}%`, true);
      appendCell(row, customer.recency_days, true);
      appendCell(row, customer.orders_90d, true);
      appendCell(row, (customer.explanation || []).join("; "));
      body.append(row);
    });
    if (!data.predictions.length) {
      const row = document.createElement("tr");
      appendCell(row, data.message || "No churn predictions are available.");
      row.firstElementChild.colSpan = 6;
      body.append(row);
    }
  };

  const renderScenario = (data) => {
    const actual = document.getElementById("scenario-actual");
    actual.replaceChildren();
    if (data.status !== "ready") {
      const span = document.createElement("span");
      span.textContent = data.message;
      actual.append(span);
      text(document.getElementById("scenario-estimates"), "Unavailable");
      text(document.getElementById("scenario-assumptions"), "");
      return;
    }
    const baseline = data.actual_baseline;
    [
      ["Orders", baseline.orders],
      ["Revenue", money(baseline.revenue, data.currency)],
      ["Average order value", money(baseline.average_order_value, data.currency)],
      ["Estimated profit", money(baseline.profit, data.currency)],
    ].forEach(([label, value]) => {
      const item = document.createElement("span");
      item.textContent = `${label}: ${value}`;
      actual.append(item);
    });
    const estimate = data.scenario;
    const estimateContainer = document.getElementById("scenario-estimates");
    estimateContainer.replaceChildren();
    [
      ["Order volume", estimate.order_volume],
      ["Average order value", money(estimate.average_order_value, data.currency)],
      ["Estimated revenue", money(estimate.estimated_revenue, data.currency)],
      ["Estimated profit", money(estimate.estimated_profit, data.currency)],
    ].forEach(([label, value]) => {
      const item = document.createElement("span");
      item.textContent = `${label}: ${value}`;
      estimateContainer.append(item);
    });
    text(
      document.getElementById("scenario-assumptions"),
      data.assumptions.join(" "),
    );
  };

  const loadSection = async (endpoint, renderer, errorElement) => {
    try {
      renderer(await getJson(endpoint));
    } catch (error) {
      showError(errorElement, error);
    }
  };

  document.getElementById("ml-dataset")?.addEventListener("change", (event) => {
    window.location.search = new URLSearchParams({ dataset_id: event.target.value });
  });

  const growth = document.getElementById("scenario-growth");
  const discount = document.getElementById("scenario-discount");
  const budget = document.getElementById("scenario-marketing");
  const updateSliderLabels = () => {
    text(document.getElementById("growth-value"), `${growth.value}%`);
    text(document.getElementById("discount-value"), `${discount.value}%`);
  };
  growth?.addEventListener("input", updateSliderLabels);
  discount?.addEventListener("input", updateSliderLabels);

  document.getElementById("scenario-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const submit = document.getElementById("scenario-submit");
    submit.disabled = true;
    text(document.getElementById("scenario-message"), "Calculating a hypothetical scenario…");
    try {
      const response = await fetch(root.dataset.simulateUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": csrfToken,
        },
        body: JSON.stringify({
          dataset_id: Number(datasetId),
          growth_percent: Number(growth.value),
          discount_percent: Number(discount.value),
          marketing_budget: Number(budget.value),
        }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "Unable to calculate scenario.");
      renderScenario(payload);
      text(document.getElementById("scenario-message"), "");
    } catch (error) {
      text(document.getElementById("scenario-message"), error.message);
    } finally {
      submit.disabled = false;
    }
  });

  updateSliderLabels();
  ["forecast-metric", "forecast-granularity", "forecast-horizon"].forEach((id) => {
    document.getElementById(id)?.addEventListener("change", loadForecast);
  });
  loadForecast();
  loadSection(root.dataset.segmentsUrl, renderSegments, "segments-method");
  loadSection(root.dataset.churnUrl, renderChurn, "churn-definition");
  document.getElementById("scenario-form")?.requestSubmit();
})();
