(() => {
  const root = document.querySelector("[data-dashboard]");
  if (!root) return;

  const chartInstances = new Map();
  const metricCounters = new Map();
  const chartColors = ["#9b80ff", "#70a5ff", "#72dfc4", "#efbe72", "#eb8fb3", "#70cddd"];
  const dateStart = document.getElementById("date-start");
  const dateEnd = document.getElementById("date-end");
  const datePreset = document.getElementById("date-preset");
  const refreshButton = document.getElementById("refresh-data");
  const alert = document.getElementById("dashboard-alert");
  const accountingNote = document.getElementById("accounting-note");
  let currency = "INR";
  let granularity = "monthly";
  let forecastRequestId = 0;

  const locale = () => currency === "INR" ? "en-IN" : "pt-BR";
  const formatMoney = (value) => new Intl.NumberFormat(locale(), {
    style: "currency",
    currency,
    maximumFractionDigits: 0,
  }).format(value);
  const formatCompactMoney = (value) => new Intl.NumberFormat(locale(), {
    style: "currency",
    currency,
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(value);
  const formatCount = (value) => new Intl.NumberFormat("en-IN", {
    maximumFractionDigits: 0,
  }).format(value);
  const formatPercent = (value) => `${Number(value).toLocaleString("en-IN", {
    maximumFractionDigits: 1,
  })}%`;

  const cancelMetricCounter = (element) => {
    const counter = metricCounters.get(element);
    if (!counter) return;
    window.gsap?.killTweensOf(counter);
    metricCounters.delete(element);
  };

  const setAlert = (message) => {
    if (!alert) return;
    alert.hidden = !message;
    alert.textContent = message || "";
  };

  const setChartPlaceholder = (canvas, message, loading = false) => {
    if (!canvas) return;
    chartInstances.get(canvas.id)?.destroy();
    chartInstances.delete(canvas.id);
    canvas.style.display = "none";
    const placeholder = canvas.parentElement.querySelector("[data-chart-placeholder]");
    if (!placeholder) return;
    placeholder.hidden = false;
    const title = placeholder.querySelector("strong");
    if (title) title.textContent = message;
    const skeleton = placeholder.querySelector("[data-loading-skeleton]");
    if (skeleton) skeleton.hidden = !loading;
  };

  const loadForecastSummary = async () => {
    if (root.dataset.ready !== "true") return;
    const requestId = ++forecastRequestId;
    const status = document.getElementById("dashboard-forecast-status");
    const metric = document.getElementById("dashboard-forecast-metric").value;
    const horizon = document.getElementById("dashboard-forecast-horizon").value;
    const granularity = document.getElementById("dashboard-forecast-granularity").value;
    if (status) status.textContent = "Loading selected forecast…";
    try {
      const params = new URLSearchParams({
        dataset_id: root.dataset.datasetId,
        horizon,
        granularity,
      });
      const response = await fetch(`${root.dataset.forecastEndpoint}?${params}`);
      const data = await response.json();
      if (requestId !== forecastRequestId) return;
      if (!response.ok) throw new Error(data.error || "Could not load forecast.");
      if (data.status !== "ready") {
        setChartPlaceholder(
          document.getElementById("chart-forecast"),
          data.message || "Insufficient history for this forecast.",
        );
        if (status) status.textContent = data.message || "Insufficient history";
        ["dashboard-forecast-total", "dashboard-forecast-model", "dashboard-forecast-rmse", "dashboard-forecast-uncertainty"]
          .forEach((id) => {
            const element = document.getElementById(id);
            if (element) element.textContent = "Unavailable";
          });
        return;
      }

      currency = data.currency || currency;
      const selected = data.series[metric];
      if (selected.status !== "ready") {
        setChartPlaceholder(
          document.getElementById("chart-forecast"),
          selected.message || "This measure has insufficient history.",
        );
        if (status) status.textContent = selected.message || "Measure unavailable";
        document.getElementById("dashboard-forecast-total").textContent = "Unavailable";
        document.getElementById("dashboard-forecast-model").textContent = "—";
        document.getElementById("dashboard-forecast-rmse").textContent = "—";
        document.getElementById("dashboard-forecast-uncertainty").textContent = "Unavailable";
        return;
      }

      const formatForecastValue = (value) => metric === "revenue"
        ? formatMoney(value)
        : Number(value).toLocaleString(undefined, { maximumFractionDigits: 1 });
      const total = selected.forecast.reduce((sum, point) => sum + point.predicted, 0);
      const best = selected.models.find((model) => model.model === selected.selected_model);
      const metricLabel = metric === "revenue"
        ? "Revenue"
        : metric === "orders" ? "Expected orders" : "Expected units";
      document.getElementById("dashboard-forecast-total").textContent = formatForecastValue(total);
      document.getElementById("dashboard-forecast-total-label").textContent =
        `${metricLabel} · next ${data.horizon_days} days`;
      document.getElementById("dashboard-forecast-model").textContent =
        selected.selected_model.replaceAll("_", " ");
      document.getElementById("dashboard-forecast-rmse").textContent =
        best ? formatForecastValue(best.rmse) : "Unavailable";
      document.getElementById("dashboard-forecast-uncertainty").textContent =
        selected.uncertainty.supported ? "Empirical band" : "Unavailable";
      if (status) {
        status.textContent = `Estimate only · ${selected.uncertainty.supported ? "empirical error band available" : selected.uncertainty.message}`;
      }
      if (!window.Chart) {
        setChartPlaceholder(
          document.getElementById("chart-forecast"),
          "Chart library is unavailable; forecast totals remain available.",
        );
        return;
      }

      const canvas = document.getElementById("chart-forecast");
      const placeholder = canvas.parentElement.querySelector("[data-chart-placeholder]");
      if (placeholder) placeholder.hidden = true;
      canvas.style.display = "block";
      chartInstances.get(canvas.id)?.destroy();
      const labels = [
        ...selected.validation.map((point) => point.date),
        ...selected.forecast.map((point) => point.date),
      ];
      const datasets = [
        {
          label: "Test actual",
          data: [...selected.validation.map((point) => point.actual), ...selected.forecast.map(() => null)],
          borderColor: chartColors[0],
          tension: 0.25,
          pointRadius: 1,
        },
        {
          label: "Test predicted",
          data: [...selected.validation.map((point) => point.predicted), ...selected.forecast.map(() => null)],
          borderColor: chartColors[1],
          borderDash: [4, 3],
          tension: 0.25,
          pointRadius: 1,
        },
        {
          label: "Forecast",
          data: [...selected.validation.map(() => null), ...selected.forecast.map((point) => point.predicted)],
          borderColor: chartColors[2],
          borderDash: [5, 4],
          tension: 0.25,
          pointRadius: 0,
        },
        {
          label: "Error band lower",
          data: [...selected.validation.map(() => null), ...selected.forecast.map((point) => point.lower ?? null)],
          borderColor: "transparent",
          pointRadius: 0,
        },
        {
          label: "Empirical error band",
          data: [...selected.validation.map(() => null), ...selected.forecast.map((point) => point.upper ?? null)],
          borderColor: "transparent",
          backgroundColor: "rgba(114,223,196,.14)",
          pointRadius: 0,
          fill: "-1",
        },
      ];
      chartInstances.set(canvas.id, new window.Chart(canvas, {
        type: "line",
        data: { labels, datasets },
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
            x: {
              ticks: { color: getComputedStyle(document.documentElement).getPropertyValue("--muted").trim(), maxTicksLimit: 9, maxRotation: 0 },
              grid: { display: false },
            },
            y: {
              beginAtZero: true,
              ticks: {
                callback: (value) => metric === "revenue"
                  ? formatCompactMoney(value)
                  : Number(value).toLocaleString(undefined, { maximumFractionDigits: 1 }),
              },
            },
          },
        },
      }));
    } catch (error) {
      if (requestId !== forecastRequestId) return;
      setChartPlaceholder(
        document.getElementById("chart-forecast"),
        error instanceof Error ? error.message : "Could not load forecast.",
      );
      if (status) status.textContent = "Forecast unavailable";
    }
  };

  const drawChart = (id, type, labels, series, options = {}) => {
    const canvas = document.getElementById(id);
    if (!canvas) return;
    if (!window.Chart) {
      setChartPlaceholder(canvas, "Chart library is unavailable.");
      return;
    }
    if (!labels.length || !series.length || !series.some((item) => item.data.length)) {
      setChartPlaceholder(canvas, "No records for this selection.");
      return;
    }

    const placeholder = canvas.parentElement.querySelector("[data-chart-placeholder]");
    if (placeholder) placeholder.hidden = true;
    canvas.style.display = "block";
    chartInstances.get(id)?.destroy();

    const styles = getComputedStyle(document.documentElement);
    const foreground = styles.getPropertyValue("--muted").trim();
    const grid = styles.getPropertyValue("--line").trim();
    const isDonut = type === "doughnut";
    const datasets = series.map((item, index) => {
      const color = item.color || chartColors[index % chartColors.length];
      return {
        label: item.label,
        data: item.data,
        borderColor: color,
        backgroundColor: isDonut ? chartColors : `${color}30`,
        borderWidth: isDonut ? 0 : 2,
        borderRadius: type === "bar" ? 5 : undefined,
        tension: type === "line" ? 0.35 : undefined,
        fill: false,
        pointRadius: type === "line" ? 2 : undefined,
      };
    });

    chartInstances.set(id, new window.Chart(canvas, {
      type,
      data: { labels, datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: window.matchMedia("(prefers-reduced-motion: reduce)").matches
          ? false
          : { duration: 650, easing: "easeOutQuart" },
        indexAxis: options.indexAxis || "x",
        plugins: {
          legend: {
            display: isDonut || datasets.length > 1,
            position: "bottom",
            labels: {
              color: foreground,
              usePointStyle: true,
              boxWidth: 7,
              padding: 14,
              font: { size: 9 },
            },
          },
          tooltip: {
            callbacks: {
              label: (context) => {
                const amount = context.parsed?.y ?? context.parsed;
                return ` ${context.dataset.label || "Sales"}: ${formatMoney(amount)}`;
              },
            },
          },
        },
        scales: isDonut ? {} : {
          x: {
            ticks: { color: foreground, font: { size: 8 }, maxRotation: 0 },
            grid: { display: false },
          },
          y: {
            beginAtZero: true,
            ticks: {
              color: foreground,
              font: { size: 8 },
              maxTicksLimit: 5,
              callback: (value) => formatCompactMoney(value),
            },
            grid: { color: grid },
          },
        },
        ...options,
      },
    }));
  };

  const setMetric = (name, value, formatter, unavailableText = "Unavailable") => {
    const element = document.getElementById(`metric-${name}`);
    if (!element) return;
    cancelMetricCounter(element);
    element.classList.remove("is-skeleton");
    if (value === null || value === undefined || !Number.isFinite(Number(value))) {
      element.textContent = unavailableText;
      element.classList.add("is-unavailable");
      element.removeAttribute("aria-busy");
      return;
    }
    element.classList.remove("is-unavailable");
    const target = Number(value);
    const update = (current) => { element.textContent = formatter(current); };
    if (window.gsap && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      const counter = { value: 0 };
      metricCounters.set(element, counter);
      window.gsap.to(counter, {
        value: target,
        duration: 0.8,
        ease: "power2.out",
        onUpdate: () => update(counter.value),
        onComplete: () => {
          if (metricCounters.get(element) === counter) metricCounters.delete(element);
        },
      });
    } else {
      update(target);
    }
    element.removeAttribute("aria-busy");
  };

  const setHelper = (name, text) => {
    const helper = document.getElementById(`metric-${name}-helper`);
    if (helper) helper.textContent = text;
  };

  const resetFilteredSummary = (message) => {
    ["accounting-gross-sales", "accounting-discounts", "accounting-net-sales", "accounting-cogs", "accounting-shipping"]
      .forEach((id) => {
        const element = document.getElementById(id);
        if (element) element.textContent = "—";
      });
    if (accountingNote) accountingNote.textContent = message;
    renderPerformance({
      revenue_growth: null,
      profit_growth: null,
      cancellation_rate: null,
      customer_retention: null,
      retention_basis: message,
    });
    const trendSubtitle = document.getElementById("trend-subtitle");
    if (trendSubtitle) trendSubtitle.textContent = message;
    ["legend-profit", "legend-loss"].forEach((id) => {
      const legend = document.getElementById(id);
      if (legend) legend.hidden = true;
    });
    const paymentBasis = document.getElementById("payment-basis");
    if (paymentBasis) paymentBasis.textContent = message;
    const bestRegion = document.getElementById("best-region");
    if (bestRegion) bestRegion.textContent = "Best-performing region: unavailable";
    ["revenue", "profit", "loss", "orders", "customers", "aov", "margin", "cancelled-returned"]
      .forEach((name) => setHelper(name, message));
  };

  const showLoading = () => {
    document.querySelectorAll("[data-metric]").forEach((element) => {
      cancelMetricCounter(element);
      element.textContent = "";
      element.classList.remove("is-unavailable");
      element.classList.add("is-skeleton");
      element.setAttribute("aria-busy", "true");
    });
    document.querySelectorAll(".chart-area canvas:not(#chart-forecast)").forEach((canvas) => {
      setChartPlaceholder(canvas, "Loading connected records…", true);
    });
    resetFilteredSummary("Loading filtered records…");
    renderProducts([], false);
    renderLocations("city-sales", []);
    renderLocations("state-sales", []);
    const body = document.getElementById("recent-orders");
    if (body) {
      body.innerHTML = `<tr class="table-loading"><td colspan="4"><span class="skeleton-line"></span><span class="skeleton-line"></span></td></tr>`;
    }
  };

  const setUnavailable = (name, text = "Unavailable") => {
    const element = document.getElementById(name);
    if (!element) return;
    element.textContent = text;
    element.classList.add("is-unavailable");
  };

  const renderPerformance = (performance) => {
    const metrics = [
      ["performance-revenue-growth", performance.revenue_growth],
      ["performance-profit-growth", performance.profit_growth],
      ["performance-cancellation-rate", performance.cancellation_rate],
      ["performance-customer-retention", performance.customer_retention],
    ];
    metrics.forEach(([id, value]) => {
      const element = document.getElementById(id);
      if (!element) return;
      element.classList.remove("is-unavailable");
      if (value === null || value === undefined) {
        element.textContent = "Unavailable";
        element.classList.add("is-unavailable");
      } else {
        element.textContent = formatPercent(value);
      }
    });
    const note = document.getElementById("performance-note");
    if (note) note.textContent = performance.retention_basis;
  };

  const appendCell = (row, value, className = "") => {
    const cell = document.createElement("td");
    if (className) cell.className = className;
    cell.textContent = value;
    row.append(cell);
    return cell;
  };

  const renderProducts = (products, profitAvailable, unavailableReason = "Cost data unavailable") => {
    const body = document.getElementById("top-products");
    if (!body) return;
    if (!products.length) {
      body.innerHTML = `<tr class="empty-row"><td colspan="5"><strong>No product rows for this range</strong></td></tr>`;
      return;
    }
    body.replaceChildren(...products.map((product) => {
      const row = document.createElement("tr");
      const nameCell = appendCell(row, product.name);
      if (product.category) {
        const category = document.createElement("span");
        category.className = "product-category";
        category.textContent = product.category;
        nameCell.append(category);
      }
      appendCell(row, formatCount(product.units));
      appendCell(row, formatMoney(product.revenue), "align-right");
      const profitCell = appendCell(
        row,
        profitAvailable && product.profit !== null ? formatMoney(product.profit) : "Unavailable",
        "align-right",
      );
      if (!profitAvailable) {
        profitCell.classList.add("profit-unavailable");
        profitCell.title = unavailableReason;
      }
      appendCell(
        row,
        profitAvailable && product.margin !== null ? formatPercent(product.margin) : "Unavailable",
        "align-right",
      );
      return row;
    }));
  };

  const renderLocations = (id, values) => {
    const container = document.getElementById(id);
    if (!container) return;
    if (!values.length || values.every((item) => item.name === "Unspecified")) {
      container.innerHTML = `<span class="location-empty">Location data not available in this dataset.</span>`;
      return;
    }
    container.replaceChildren(...values.slice(0, 5).map((item) => {
      const row = document.createElement("div");
      const name = document.createElement("span");
      name.textContent = item.name;
      const value = document.createElement("span");
      value.textContent = formatMoney(item.value);
      row.append(name, value);
      return row;
    }));
  };

  const statusClass = (status) => String(status || "").toLowerCase().replace(/[^a-z0-9-]/g, "");
  const renderOrders = (orders) => {
    const body = document.getElementById("recent-orders");
    if (!body) return;
    if (!orders.length) {
      body.innerHTML = `<tr class="empty-row"><td colspan="4"><strong>No orders in this date range</strong><span>Try adjusting the selected dates.</span></td></tr>`;
      return;
    }
    body.replaceChildren(...orders.map((order) => {
      const row = document.createElement("tr");
      const idCell = document.createElement("td");
      const orderId = document.createElement("span");
      orderId.className = "order-reference";
      orderId.textContent = order.id;
      idCell.append(orderId);
      appendCell(row, order.date || "—");
      const statusCell = document.createElement("td");
      const status = document.createElement("span");
      status.className = `status-pill ${statusClass(order.status)}`;
      status.textContent = order.status || "Unknown";
      statusCell.append(status);
      row.append(idCell, statusCell);
      appendCell(row, formatMoney(order.revenue), "align-right");
      return row;
    }));
  };

  const updateExportLink = () => {
    const link = document.getElementById("export-report");
    if (!link || root.dataset.ready !== "true") return;
    const query = new URLSearchParams({
      dataset_id: root.dataset.datasetId,
      start: dateStart.value,
      end: dateEnd.value,
    });
    link.href = `${root.dataset.exportEndpoint}?${query}`;
  };

  const loadData = async () => {
    if (root.dataset.ready !== "true") return;
    setAlert("");
    showLoading();
    if (refreshButton) refreshButton.disabled = true;
    try {
      if (dateStart.value && dateEnd.value && dateStart.value > dateEnd.value) {
        throw new Error("The start date must be on or before the end date.");
      }
      const query = new URLSearchParams({
        start: dateStart.value,
        end: dateEnd.value,
        granularity,
        dataset_id: root.dataset.datasetId,
      });
      updateExportLink();
      const response = await fetch(`${root.dataset.endpoint}?${query}`);
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not load the connected dataset.");
      if (data.empty) {
        resetFilteredSummary("No accounting or performance values are available for this date range.");
        document.querySelectorAll("[data-metric]").forEach((element) => {
          cancelMetricCounter(element);
          element.classList.remove("is-skeleton", "is-unavailable");
          element.textContent = "—";
          element.removeAttribute("aria-busy");
        });
        document.querySelectorAll(".chart-area canvas:not(#chart-forecast)").forEach((canvas) => {
          setChartPlaceholder(canvas, "No records for this date range.");
        });
        renderProducts([], false);
        renderOrders([]);
        renderLocations("city-sales", []);
        renderLocations("state-sales", []);
        setAlert("No order records were found for the selected date range.");
        return;
      }

      currency = data.currency || "INR";
      const { kpis, accounting } = data;
      const profitUnavailable = !accounting.costs_available
        ? "Cost data unavailable"
        : "Discount data unavailable";
      setMetric("revenue", kpis.revenue, formatMoney);
      setMetric("profit", kpis.profit, formatMoney, profitUnavailable);
      setMetric("loss", kpis.loss, formatMoney, profitUnavailable);
      setMetric("orders", kpis.orders, formatCount);
      setMetric("customers", kpis.customers, formatCount);
      setMetric("aov", kpis.aov, formatMoney, "Unavailable");
      setMetric("margin", kpis.margin, formatPercent, profitUnavailable);
      setMetric("cancelled-returned", kpis.cancelled_returned_orders, formatCount);

      setHelper(
        "revenue",
        accounting.discount_status === "recorded"
          ? "Net sales after recorded line discounts"
          : "Recorded unit price × quantity; no separate discounts",
      );
      setHelper(
        "profit",
        !accounting.costs_available
          ? "Cost data unavailable"
          : accounting.profit_available
            ? "Net sales − COGS; based on uploaded unit costs"
            : "Discount data unavailable",
      );
      setHelper(
        "loss",
        kpis.loss_orders === null
          ? profitUnavailable
          : `${formatCount(kpis.loss_orders)} loss-making orders only`,
      );
      setHelper("orders", `${formatCount(kpis.realized_orders)} with realized sales`);
      setHelper("customers", "Unique customers with eligible sales");
      setHelper(
        "aov",
        accounting.discount_status === "recorded"
          ? "Net sales ÷ orders with realized sales"
          : "Gross sales ÷ orders; discounts unavailable",
      );
      setHelper(
        "margin",
        !accounting.costs_available
          ? "Cost data unavailable"
          : accounting.profit_available
            ? "Estimated profit ÷ net sales"
            : "Discount data unavailable",
      );
      setHelper(
        "cancelled-returned",
        `${formatCount(kpis.cancelled_orders)} cancelled · ${formatCount(kpis.returned_orders)} returned`,
      );

      const accountingValues = {
        "accounting-gross-sales": formatMoney(accounting.gross_sales),
        "accounting-discounts": accounting.discount === null
          ? accounting.discount_status === "incomplete" ? "Incomplete" : "Not recorded"
          : formatMoney(accounting.discount),
        "accounting-net-sales": accounting.net_sales === null
          ? accounting.discount_status === "incomplete" ? "Incomplete" : "Not recorded"
          : formatMoney(accounting.net_sales),
        "accounting-cogs": accounting.cogs === null ? "Cost data unavailable" : formatMoney(accounting.cogs),
        "accounting-shipping": accounting.shipping_fee === null
          ? "Not recorded"
          : formatMoney(accounting.shipping_fee),
      };
      Object.entries(accountingValues).forEach(([id, value]) => {
        const element = document.getElementById(id);
        if (element) element.textContent = value;
      });
      if (accountingNote) accountingNote.textContent = accounting.notes.join(" ");

      const trendSeries = [{ label: "Realized revenue", data: data.trend.revenue, color: chartColors[0] }];
      if (data.trend.profit) {
        trendSeries.push({ label: "Estimated profit", data: data.trend.profit, color: chartColors[2] });
        trendSeries.push({ label: "Loss", data: data.trend.loss, color: "#ff8c9a" });
      }
      drawChart("chart-trend", "line", data.trend.labels, trendSeries);
      ["legend-profit", "legend-loss"].forEach((id) => {
        const legend = document.getElementById(id);
        if (legend) legend.hidden = !accounting.profit_available;
      });
      const trendSubtitle = document.getElementById("trend-subtitle");
      if (trendSubtitle) {
        trendSubtitle.textContent = accounting.profit_available
          ? "Realized revenue, estimated profit, and estimated loss by period."
          : "Estimated profit and loss trends require complete cost and discount data.";
      }
      const chartValues = (values) => ({
        labels: values.map((item) => item.name),
        values: values.map((item) => item.value),
      });
      const category = chartValues(data.breakdowns.category);
      drawChart("chart-category", "doughnut", category.labels, [
        { label: "Realized revenue", data: category.values },
      ]);
      const payment = chartValues(data.payment.values);
      drawChart("chart-payment", "doughnut", payment.labels, [
        { label: "Recorded payments", data: payment.values },
      ]);
      const region = chartValues(data.breakdowns.region);
      drawChart("chart-region", "bar", region.labels, [
        { label: "Realized revenue", data: region.values },
      ], { indexAxis: "y" });

      const paymentBasis = document.getElementById("payment-basis");
      if (paymentBasis) paymentBasis.textContent = data.payment.basis;
      renderPerformance(data.performance);
      renderProducts(data.products, accounting.profit_available, profitUnavailable);
      renderLocations("city-sales", data.breakdowns.city);
      renderLocations("state-sales", data.breakdowns.state);
      const bestRegion = document.getElementById("best-region");
      if (bestRegion) {
        bestRegion.textContent = data.breakdowns.region.length
          ? `Best-performing region: ${data.breakdowns.region[0].name} · ${formatMoney(data.breakdowns.region[0].value)}`
          : "Best-performing region: unavailable";
      }
      renderOrders(data.recent_orders || []);
    } catch (error) {
      resetFilteredSummary("Accounting and performance metrics are unavailable until data loads successfully.");
      document.querySelectorAll("[data-metric]").forEach((element) => {
        cancelMetricCounter(element);
        element.classList.remove("is-skeleton");
        element.classList.add("is-unavailable");
        element.textContent = "Unavailable";
        element.removeAttribute("aria-busy");
      });
      document.querySelectorAll(".chart-area canvas:not(#chart-forecast)").forEach((canvas) => {
        setChartPlaceholder(canvas, "Could not load connected data.");
      });
      renderOrders([]);
      setAlert(error instanceof Error ? error.message : "Could not load the connected dataset.");
    } finally {
      if (refreshButton) refreshButton.disabled = false;
      window.lucide?.createIcons();
    }
  };

  const localDate = (date) => {
    const year = date.getFullYear();
    const month = String(date.getMonth() + 1).padStart(2, "0");
    const day = String(date.getDate()).padStart(2, "0");
    return `${year}-${month}-${day}`;
  };

  const subtractMonths = (date, months) => {
    const day = date.getDate();
    const result = new Date(date.getFullYear(), date.getMonth() - months, 1);
    result.setDate(Math.min(day, new Date(result.getFullYear(), result.getMonth() + 1, 0).getDate()));
    return result;
  };

  datePreset?.addEventListener("change", () => {
    const preset = datePreset.value;
    const isCustom = preset === "custom";
    dateStart.disabled = !isCustom;
    dateEnd.disabled = !isCustom;
    if (isCustom) return;
    const endDate = new Date();
    const startDate = new Date(endDate);
    if (preset === "7") startDate.setDate(startDate.getDate() - 6);
    if (preset === "30") startDate.setDate(startDate.getDate() - 29);
    if (preset === "6m") startDate.setTime(subtractMonths(endDate, 6).getTime());
    dateStart.value = localDate(startDate);
    dateEnd.value = localDate(endDate);
    loadData();
  });
  [dateStart, dateEnd].forEach((input) => input?.addEventListener("change", () => {
    if (datePreset) datePreset.value = "custom";
    if (dateStart) dateStart.disabled = false;
    if (dateEnd) dateEnd.disabled = false;
    updateExportLink();
  }));
  document.getElementById("apply-dates")?.addEventListener("click", loadData);
  refreshButton?.addEventListener("click", () => {
    loadData();
    loadForecastSummary();
  });
  ["dashboard-forecast-metric", "dashboard-forecast-granularity", "dashboard-forecast-horizon"]
    .forEach((id) => document.getElementById(id)?.addEventListener("change", loadForecastSummary));
  document.getElementById("export-report")?.addEventListener("click", (event) => {
    if (root.dataset.ready !== "true") event.preventDefault();
    updateExportLink();
  });
  document.querySelectorAll("[data-granularity]").forEach((button) => {
    button.addEventListener("click", () => {
      granularity = button.dataset.granularity;
      document.querySelectorAll("[data-granularity]").forEach((item) => {
        const active = item === button;
        item.classList.toggle("active", active);
        item.setAttribute("aria-pressed", String(active));
      });
      loadData();
    });
  });

  if (root.dataset.ready === "true") {
    document.querySelectorAll("[data-metric]").forEach((element) => {
      element.classList.add("is-skeleton");
      element.setAttribute("aria-busy", "true");
    });
    loadData();
    loadForecastSummary();
  } else {
    document.querySelectorAll("[data-metric]").forEach((element) => {
      element.textContent = "—";
      element.classList.add("is-unavailable");
    });
    document.querySelectorAll("[data-chart-placeholder] strong").forEach((element) => {
      element.textContent = "Connect a verified dataset";
    });
    const profitHelper = document.getElementById("metric-profit-helper");
    if (profitHelper) profitHelper.textContent = "Cost data unavailable";
    const forecastStatus = document.getElementById("dashboard-forecast-status");
    if (forecastStatus) forecastStatus.textContent = "Import a non-synthetic dataset to evaluate a forecast.";
  }
})();
