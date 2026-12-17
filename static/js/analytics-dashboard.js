(() => {
  const root = document.querySelector("[data-analytics-root]");
  if (!root) return;

  const chartColors = ["#a38bff", "#70a5ff", "#72dfc4", "#efbe72", "#eb8fb3", "#70cddd"];
  const chartInstances = new Map();
  const chartIds = [
    "chart-monthly",
    "chart-categories",
    "chart-products",
    "chart-customers",
    "chart-regions",
    "chart-status",
    "chart-payments",
    "chart-profit-category",
  ];
  const filters = {
    dataset: document.getElementById("analytics-dataset"),
    start: document.getElementById("filter-start"),
    end: document.getElementById("filter-end"),
    category: document.getElementById("filter-category"),
    region: document.getElementById("filter-region"),
    payment: document.getElementById("filter-payment"),
  };
  const alert = document.getElementById("analytics-alert");
  let currencyCode = null;
  let tableRows = {};

  const formatMoney = (value) => {
    if (value === null || value === undefined || !Number.isFinite(Number(value))) return "Unavailable";
    const options = { minimumFractionDigits: 2, maximumFractionDigits: 2 };
    if (currencyCode) {
      return new Intl.NumberFormat("pt-BR", {
        ...options,
        style: "currency",
        currency: currencyCode,
      }).format(Number(value));
    }
    return new Intl.NumberFormat(undefined, options).format(Number(value));
  };
  const formatCount = (value) => new Intl.NumberFormat(undefined, {
    maximumFractionDigits: 0,
  }).format(Number(value || 0));

  const setAlert = (message) => {
    if (!alert) return;
    alert.hidden = !message;
    alert.textContent = message || "";
  };

  const currentParams = () => {
    const params = new URLSearchParams();
    const datasetId = filters.dataset?.value || root.dataset.datasetId;
    if (datasetId) params.set("dataset_id", datasetId);
    if (filters.start?.value) params.set("start", filters.start.value);
    if (filters.end?.value) params.set("end", filters.end.value);
    if (filters.category?.value) params.set("category", filters.category.value);
    if (filters.region?.value) params.set("region", filters.region.value);
    if (filters.payment?.value) params.set("payment_type", filters.payment.value);
    return params;
  };

  const updateLinks = () => {
    const params = currentParams();
    document.querySelectorAll("[data-section-link]").forEach((link) => {
      const url = new URL(link.href, window.location.origin);
      url.search = params.toString();
      link.href = url.toString();
    });
    const exportLink = document.getElementById("export-analytics");
    if (exportLink) {
      const url = new URL(root.dataset.exportUrl, window.location.origin);
      url.search = params.toString();
      exportLink.href = url.toString();
    }
  };

  const setOptions = (select, values, placeholder) => {
    if (!select) return;
    const previous = select.value;
    select.replaceChildren(new Option(placeholder, ""));
    values.forEach((value) => select.add(new Option(value, value)));
    if (values.includes(previous)) select.value = previous;
  };

  const setMetric = (id, value, formatter, unavailableLabel = "Unavailable") => {
    const element = document.getElementById(id);
    if (!element) return;
    if (value === null || value === undefined || !Number.isFinite(Number(value))) {
      element.textContent = unavailableLabel;
      return;
    }
    element.textContent = formatter(value);
  };

  const chartPlaceholder = (id, message) => {
    const canvas = document.getElementById(id);
    if (!canvas) return;
    canvas.style.display = "none";
    chartInstances.get(id)?.destroy();
    chartInstances.delete(id);
    const placeholder = canvas.parentElement.querySelector("[data-chart-empty]");
    if (placeholder) {
      placeholder.hidden = false;
      placeholder.querySelector("strong").textContent = message;
    }
  };

  const drawChart = (id, type, labels, datasets, options = {}) => {
    const canvas = document.getElementById(id);
    if (!canvas) return;
    if (!window.Chart) {
      chartPlaceholder(id, "Chart library is unavailable.");
      return;
    }
    if (!labels.length || !datasets.length) {
      chartPlaceholder(id, "No records for the selected filters.");
      return;
    }
    const placeholder = canvas.parentElement.querySelector("[data-chart-empty]");
    if (placeholder) placeholder.hidden = true;
    canvas.style.display = "block";
    chartInstances.get(id)?.destroy();
    const styles = getComputedStyle(document.documentElement);
    const foreground = styles.getPropertyValue("--muted").trim();
    const grid = styles.getPropertyValue("--line").trim();
    const isDonut = type === "doughnut";
    const prepared = datasets.map((dataset, index) => ({
      ...dataset,
      borderColor: dataset.borderColor || chartColors[index % chartColors.length],
      backgroundColor: dataset.backgroundColor || (
        isDonut ? chartColors : `${chartColors[index % chartColors.length]}35`
      ),
      borderWidth: isDonut ? 0 : 2,
      borderRadius: type === "bar" ? 5 : undefined,
      tension: type === "line" ? 0.32 : undefined,
      pointRadius: type === "line" ? 2 : undefined,
    }));
    chartInstances.set(id, new window.Chart(canvas, {
      type,
      data: { labels, datasets: prepared },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        indexAxis: options.indexAxis || "x",
        plugins: {
          legend: {
            display: isDonut || prepared.length > 1,
            position: "bottom",
            labels: { color: foreground, usePointStyle: true, boxWidth: 7, padding: 14, font: { size: 9 } },
          },
          tooltip: {
            callbacks: {
              label: (context) => ` ${context.dataset.label}: ${formatMoney(context.parsed.y ?? context.parsed)}`,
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
              callback: (value) => formatMoney(value),
            },
            grid: { color: grid },
          },
        },
        ...options,
      },
    }));
  };

  const addEmptyRow = (body, colspan, message) => {
    const row = document.createElement("tr");
    row.className = "empty-row";
    const cell = document.createElement("td");
    cell.colSpan = colspan;
    cell.textContent = message;
    row.append(cell);
    body.replaceChildren(row);
  };

  const renderTable = (bodyId, key, rows, columns, emptyMessage) => {
    const body = document.getElementById(bodyId);
    if (!body) return;
    tableRows[key] = rows.slice();
    if (!rows.length) {
      addEmptyRow(body, columns.length, emptyMessage);
      return;
    }
    body.replaceChildren(...rows.map((item) => {
      const row = document.createElement("tr");
      columns.forEach((column) => {
        const cell = document.createElement("td");
        const value = item[column.key];
        if (column.key === "revenue" || column.key === "profit") {
          cell.textContent = formatMoney(value);
        } else if (column.key === "orders" || column.key === "customers" || column.key === "units") {
          cell.textContent = formatCount(value);
        } else {
          cell.textContent = value === null || value === undefined ? "—" : String(value);
        }
        if (column.align) cell.className = "align-right";
        row.append(cell);
      });
      return row;
    }));
  };

  const render = (data) => {
    currencyCode = data.dataset.currency || null;
    setOptions(filters.category, data.filters.categories, "All categories");
    setOptions(filters.region, data.filters.regions, "All regions");
    setOptions(filters.payment, data.filters.payment_types, "All payment types");
    setMetric("kpi-revenue", data.kpis.revenue, formatMoney);
    setMetric("kpi-profit", data.kpis.profit, formatMoney, "Unavailable");
    const grossRevenue = data.kpis.revenue;
    const netRevenue = data.kpis.net_sales;
    const discounts = grossRevenue !== null && grossRevenue !== undefined
      && netRevenue !== null && netRevenue !== undefined
      ? Number(grossRevenue) - Number(netRevenue)
      : null;
    [
      ["analytics-gross-revenue", grossRevenue],
      ["analytics-discounts", discounts],
      ["analytics-net-revenue", netRevenue],
    ].forEach(([id, value]) => {
      const element = document.getElementById(id);
      if (element) element.textContent = formatMoney(value);
    });
    setMetric("kpi-orders", data.kpis.orders, formatCount);
    setMetric("kpi-customers", data.kpis.customers, formatCount);
    setMetric("kpi-aov", data.kpis.average_order_value, formatMoney);
    setMetric(
      "kpi-margin",
      data.kpis.profit_margin,
      (value) => `${Number(value).toFixed(1)}%`,
    );
    const profitHelper = document.getElementById("profit-helper");
    if (profitHelper) {
      profitHelper.textContent = data.profit_available
        ? "Estimated from recorded unit costs and discounts"
        : "Unavailable: unit cost or discount data is missing for at least one row";
    }
    const repeatRate = document.getElementById("customer-repeat-rate");
    const repeatCount = document.getElementById("repeat-customer-count");
    const customerSummary = data.customer_summary || {};
    if (repeatRate) {
      repeatRate.textContent = customerSummary.repeat_rate_percent === null
        || customerSummary.repeat_rate_percent === undefined
        ? "Unavailable"
        : `${customerSummary.repeat_rate_percent}%`;
    }
    if (repeatCount) {
      repeatCount.textContent = customerSummary.repeat === undefined
        ? "—"
        : formatCount(customerSummary.repeat);
    }

    drawChart(
      "chart-monthly",
      "line",
      data.monthly.map((item) => item.month),
      [
        { label: "Gross Revenue", data: data.monthly.map((item) => item.revenue) },
        ...(data.profit_available
          ? [{ label: "Estimated Profit", data: data.monthly.map((item) => item.profit), borderColor: chartColors[2] }]
          : []),
      ],
    );
    drawChart(
      "chart-categories",
      "bar",
      data.categories.slice(0, 10).map((item) => item.category),
      [{ label: "Gross Revenue", data: data.categories.slice(0, 10).map((item) => item.revenue) }],
      { indexAxis: "y" },
    );
    drawChart(
      "chart-products",
      "bar",
      data.products.slice(0, 10).map((item) => item.product),
      [{ label: "Gross Revenue", data: data.products.slice(0, 10).map((item) => item.revenue) }],
      { indexAxis: "y" },
    );
    drawChart(
      "chart-customers",
      "line",
      data.customer_growth.map((item) => item.month),
      [{ label: "Customers", data: data.customer_growth.map((item) => item.customers) }],
    );
    drawChart(
      "chart-regions",
      "bar",
      data.regions.map((item) => item.region),
      [{ label: "Gross Revenue", data: data.regions.map((item) => item.revenue) }],
    );
    drawChart(
      "chart-status",
      "doughnut",
      data.statuses.map((item) => item.status),
      [{ label: "Orders", data: data.statuses.map((item) => item.orders) }],
    );
    drawChart(
      "chart-payments",
      "doughnut",
      data.payments.map((item) => item.payment_type),
      [{ label: "Payment value", data: data.payments.map((item) => item.value) }],
    );
    drawChart(
      "chart-profit-category",
      "bar",
      data.profit_available ? data.profit_by_category.map((item) => item.category) : [],
      data.profit_available
        ? [{ label: "Estimated Profit", data: data.profit_by_category.map((item) => item.profit) }]
        : [],
      { indexAxis: "y" },
    );
    renderTable(
      "customer-rows",
      "customers",
      data.customers,
      [
        { key: "customer" },
        { key: "orders", align: true },
        { key: "revenue", align: true },
      ],
      "No customer IDs in this selection.",
    );
    renderTable(
      "product-rows",
      "products",
      data.products,
      [
        { key: "product" },
        { key: "category" },
        { key: "units", align: true },
        { key: "revenue", align: true },
      ],
      "No product sales in this selection.",
    );
    renderTable(
      "profit-product-rows",
      "profit-products",
      data.profit_available ? data.products : [],
      [
        { key: "product" },
        { key: "revenue", align: true },
        { key: "profit", align: true },
      ],
      "Estimated profit is unavailable without complete cost and discount data.",
    );
    renderTable(
      "region-rows",
      "regions",
      data.regions,
      [
        { key: "region" },
        { key: "orders", align: true },
        { key: "customers", align: true },
        { key: "revenue", align: true },
      ],
      "No regional sales in this selection.",
    );
    renderTable(
      "order-rows",
      "orders",
      data.orders,
      [
        { key: "order" },
        { key: "date" },
        { key: "status" },
        { key: "revenue", align: true },
      ],
      "No orders in this selection.",
    );
    const view = root.dataset.section;
    document.querySelectorAll("[data-view]").forEach((element) => {
      element.hidden = !element.dataset.view.split(" ").includes(view);
    });
    document.querySelectorAll("[data-kpi]").forEach((element) => {
      element.setAttribute("aria-live", "polite");
    });
    window.lucide?.createIcons();
  };

  const loadData = async () => {
    const params = currentParams();
    if (!params.get("dataset_id")) return;
    setAlert("");
    const button = document.getElementById("apply-analytics-filters");
    if (button) button.disabled = true;
    try {
      const response = await fetch(`${root.dataset.dataUrl}?${params.toString()}`);
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Analytics could not be loaded.");
      updateLinks();
      window.history.replaceState(null, "", `${window.location.pathname}?${params.toString()}`);
      if (data.empty) {
        render({
          dataset: data.dataset,
          filters: data.filters,
          kpis: {},
          monthly: [],
          categories: [],
          products: [],
          customers: [],
          customer_growth: [],
          regions: [],
          profit_by_category: [],
          payments: [],
          statuses: [],
          orders: [],
          profit_available: false,
        });
        setAlert("No records match the selected filters.");
      } else {
        render(data);
      }
    } catch (error) {
      setAlert(error instanceof Error ? error.message : "Analytics could not be loaded.");
    } finally {
      if (button) button.disabled = false;
    }
  };

  document.getElementById("apply-analytics-filters")?.addEventListener("click", loadData);
  filters.dataset?.addEventListener("change", () => {
    const url = new URL(window.location.href);
    url.search = "";
    url.searchParams.set("dataset_id", filters.dataset.value);
    window.location.assign(url.toString());
  });

  document.querySelectorAll(".sortable-table th[data-sort-key]").forEach((heading) => {
    heading.addEventListener("click", () => {
      const table = heading.closest("[data-table]");
      const key = table.dataset.table;
      const rows = tableRows[key];
      if (!rows?.length) return;
      const sortKey = heading.dataset.sortKey;
      const direction = heading.dataset.sortDirection === "asc" ? "desc" : "asc";
      heading.dataset.sortDirection = direction;
      const sorted = rows.slice().sort((left, right) => {
        const a = left[sortKey];
        const b = right[sortKey];
        const comparison = typeof a === "number" && typeof b === "number"
          ? a - b
          : String(a ?? "").localeCompare(String(b ?? ""));
        return direction === "asc" ? comparison : -comparison;
      });
      tableRows[key] = sorted;
      const renderers = {
        customers: ["customer-rows", [{ key: "customer" }, { key: "orders", align: true }, { key: "revenue", align: true }]],
        products: ["product-rows", [{ key: "product" }, { key: "category" }, { key: "units", align: true }, { key: "revenue", align: true }]],
        "profit-products": ["profit-product-rows", [{ key: "product" }, { key: "revenue", align: true }, { key: "profit", align: true }]],
        regions: ["region-rows", [{ key: "region" }, { key: "orders", align: true }, { key: "customers", align: true }, { key: "revenue", align: true }]],
        orders: ["order-rows", [{ key: "order" }, { key: "date" }, { key: "status" }, { key: "revenue", align: true }]],
      };
      const [bodyId, columns] = renderers[key];
      renderTable(bodyId, key, sorted, columns, "No records in this selection.");
    });
  });

  updateLinks();
  loadData();
})();
