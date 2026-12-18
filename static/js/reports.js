(() => {
  const root = document.querySelector("[data-reports-root]");
  if (!root) return;

  const fields = {
    dataset: document.getElementById("reports-dataset"),
    type: document.getElementById("report-type"),
    start: document.getElementById("report-start"),
    end: document.getElementById("report-end"),
    year: document.getElementById("report-year"),
    month: document.getElementById("report-month"),
  };
  const columns = {
    summary: [
      ["period", "Period"],
      ["orders", "Orders"],
      ["customers", "Customers"],
      ["revenue", "Gross Revenue"],
      ["profit", "Estimated Profit"],
    ],
    monthly: [
      ["date", "Date"],
      ["orders", "Orders"],
      ["customers", "Customers"],
      ["revenue", "Gross Revenue"],
      ["profit", "Estimated Profit"],
    ],
    weekly: [
      ["date", "Date"],
      ["orders", "Orders"],
      ["customers", "Customers"],
      ["revenue", "Gross Revenue"],
      ["profit", "Estimated Profit"],
    ],
    customers: [
      ["customer_id", "Customer ID"],
      ["orders", "Orders"],
      ["revenue", "Gross Revenue"],
      ["profit", "Estimated Profit"],
      ["average_order_value", "Average Order Value"],
      ["last_order", "Last Order"],
    ],
    products: [
      ["product_id", "Product ID"],
      ["product", "Product"],
      ["category", "Category"],
      ["units", "Units"],
      ["orders", "Orders"],
      ["revenue", "Gross Revenue"],
      ["profit", "Estimated Profit"],
    ],
    geography: [
      ["region", "Region"],
      ["orders", "Orders"],
      ["customers", "Customers"],
      ["revenue", "Gross Revenue"],
      ["profit", "Estimated Profit"],
      ["revenue_share_percent", "Revenue Share"],
    ],
  };
  const text = (id, value) => {
    const element = document.getElementById(id);
    if (element) element.textContent = value ?? "";
  };
  const currency = (value, code) => {
    if (value === null || value === undefined || !Number.isFinite(Number(value))) return "Unavailable";
    const options = { minimumFractionDigits: 2, maximumFractionDigits: 2 };
    return code
      ? new Intl.NumberFormat(undefined, { ...options, style: "currency", currency: code }).format(Number(value))
      : new Intl.NumberFormat(undefined, options).format(Number(value));
  };
  const valueFor = (key, value, code) => {
    if (["revenue", "profit", "average_order_value"].includes(key)) return currency(value, code);
    if (key === "revenue_share_percent") {
      return value === null || value === undefined ? "Unavailable" : `${value}%`;
    }
    return value === null || value === undefined ? "—" : String(value);
  };
  const setAlert = (message) => {
    const alert = document.getElementById("reports-alert");
    alert.hidden = !message;
    alert.textContent = message || "";
  };
  const clearReport = () => {
    [
      "report-revenue",
      "report-discounts",
      "report-net-revenue",
      "report-profit",
      "report-orders",
      "report-customers",
      "report-aov",
      "report-cancellations",
    ].forEach((id) => text(id, "—"));
    text("report-title", "Report unavailable");
    text("report-period", "");
    text("report-status", "Limit exceeded");
    text("report-summary", "");
    text("report-profit-note", "");
    text("report-row-count", "");
    text("report-table-title", "Report unavailable");
    document.getElementById("report-table-head").replaceChildren();
    document.getElementById("report-table-body").replaceChildren();
    document.getElementById("report-map-panel").hidden = true;
    document.getElementById("reports-map-points").replaceChildren();
    ["download-report-csv", "download-report-excel", "download-report-pdf"].forEach(
      (id) => {
        const link = document.getElementById(id);
        link.removeAttribute("href");
        link.setAttribute("aria-disabled", "true");
      },
    );
  };
  const parameters = () => {
    const params = new URLSearchParams({
      dataset_id: fields.dataset?.value || root.dataset.datasetId,
      report_type: fields.type.value,
    });
    ["start", "end", "year", "month"].forEach((key) => {
      if (fields[key]?.value) params.set(key, fields[key].value);
    });
    return params;
  };
  const renderMap = (report) => {
    const panel = document.getElementById("report-map-panel");
    const group = document.getElementById("reports-map-points");
    const note = document.getElementById("reports-map-note");
    panel.hidden = report.report_type !== "geography";
    group.replaceChildren();
    if (report.report_type !== "geography") return;
    note.textContent = report.map_note || "";
    const points = report.map_points || [];
    if (!points.length) {
      note.textContent += " No recognized Brazilian region or state codes were found in this report.";
      return;
    }
    const maxRevenue = Math.max(...points.map((point) => Math.max(0, Number(point.revenue) || 0)), 1);
    points.forEach((point) => {
      const revenue = Number(point.revenue) || 0;
      const radius = 7 + 17 * Math.sqrt(Math.max(0, revenue) / maxRevenue);
      const marker = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      marker.setAttribute("cx", String(point.x));
      marker.setAttribute("cy", String(point.y));
      marker.setAttribute("r", String(radius));
      marker.setAttribute("class", "reports-map-marker");
      const title = document.createElementNS("http://www.w3.org/2000/svg", "title");
      title.textContent = `${point.region}: ${currency(point.revenue, report.currency)}`;
      marker.append(title);
      group.append(marker);
      const label = document.createElementNS("http://www.w3.org/2000/svg", "text");
      label.setAttribute("x", String(point.x));
      label.setAttribute("y", String(point.y + 3));
      label.setAttribute("class", "reports-map-label");
      label.textContent = point.region;
      group.append(label);
    });
  };
  const renderRows = (report) => {
    const header = document.getElementById("report-table-head");
    const body = document.getElementById("report-table-body");
    const tableColumns = columns[report.report_type] || [];
    const headRow = document.createElement("tr");
    tableColumns.forEach(([, label]) => {
      const cell = document.createElement("th");
      cell.textContent = label;
      headRow.append(cell);
    });
    header.replaceChildren(headRow);
    if (!report.rows.length) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = tableColumns.length || 1;
      cell.textContent = "No database rows are available for this report period.";
      row.append(cell);
      body.replaceChildren(row);
      return;
    }
    body.replaceChildren(...report.rows.map((item) => {
      const row = document.createElement("tr");
      tableColumns.forEach(([key]) => {
        const cell = document.createElement("td");
        cell.textContent = valueFor(key, item[key], report.currency);
        if (["orders", "customers", "units", "revenue", "profit", "average_order_value", "revenue_share_percent"].includes(key)) {
          cell.className = "align-right";
        }
        row.append(cell);
      });
      return row;
    }));
  };
  const render = (report) => {
    const metrics = report.metrics;
    text("report-title", report.title);
    text("report-period", `${report.period.start || "NO DATE"} — ${report.period.end || "NO DATE"}`);
    text("report-status", report.status.replaceAll("_", " "));
    text("report-summary", report.summary);
    text("report-revenue", currency(metrics.revenue, report.currency));
    text("report-discounts", currency(metrics.discount, report.currency));
    text("report-net-revenue", currency(metrics.net_sales, report.currency));
    text("report-profit", currency(metrics.profit, report.currency));
    text(
      "report-profit-note",
      metrics.profit_available
        ? "Estimated from recorded unit costs and discounts"
        : "Unavailable: unit costs or discounts are incomplete",
    );
    text("report-orders", new Intl.NumberFormat().format(metrics.orders));
    text("report-customers", new Intl.NumberFormat().format(metrics.customers));
    text("report-aov", currency(metrics.average_order_value, report.currency));
    text(
      "report-cancellations",
      metrics.cancellation_rate_percent === null
        ? "Unavailable"
        : `${metrics.cancellation_rate_percent}% (${metrics.cancelled_orders})`,
    );
    text(
      "report-row-count",
      report.rows_truncated
        ? `Showing ${report.rows.length} of ${report.row_count} grouped rows; CSV includes all rows.`
        : `${report.row_count} grouped database rows`,
    );
    text("report-table-title", report.title);
    renderRows(report);
    renderMap(report);
    const params = parameters();
    document.getElementById("download-report-csv").href = `${root.dataset.csvUrl}?${params}`;
    document.getElementById("download-report-excel").href = `${root.dataset.excelUrl}?${params}`;
    document.getElementById("download-report-pdf").href = `${root.dataset.pdfUrl}?${params}`;
    document.getElementById("download-report-csv").setAttribute("aria-disabled", "false");
    document.getElementById("download-report-excel").setAttribute("aria-disabled", "false");
    document.getElementById("download-report-pdf").setAttribute("aria-disabled", "false");
  };
  const loadReport = async () => {
    setAlert("");
    const params = parameters();
    const response = await fetch(`${root.dataset.dataUrl}?${params}`);
    const report = await response.json();
    if (!response.ok) {
      if (response.status === 413) clearReport();
      throw new Error(report.error || "Unable to generate this report.");
    }
    render(report);
  };

  document.getElementById("generate-report").addEventListener("click", () => {
    loadReport().catch((error) => setAlert(error.message));
  });
  fields.dataset?.addEventListener("change", () => {
    root.dataset.datasetId = fields.dataset.value;
    loadReport().catch((error) => setAlert(error.message));
  });
  fields.type.addEventListener("change", () => {
    loadReport().catch((error) => setAlert(error.message));
  });
  loadReport().catch((error) => setAlert(error.message));
})();
