(() => {
  const root = document.querySelector("[data-intelligence-root]");
  if (!root) return;

  const datasetId = root.dataset.datasetId;
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const form = document.getElementById("intelligence-ask-form");
  const question = document.getElementById("intelligence-question");
  const askButton = document.getElementById("intelligence-ask-button");
  const message = document.getElementById("intelligence-message");
  const history = document.getElementById("intelligence-history");
  const clearHistory = document.getElementById("intelligence-clear-history");
  const conversationCharts = [];

  const showMessage = (text, isError = false) => {
    message.hidden = !text;
    message.textContent = text || "";
    message.classList.toggle("is-error", isError);
  };

  const getJson = async (url) => {
    const response = await fetch(url);
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "Could not load intelligence data.");
    return payload;
  };

  const appendText = (parent, tag, className, text) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    element.textContent = text;
    parent.append(element);
    return element;
  };

  const renderHealth = (data) => {
    const score = document.getElementById("health-score");
    score.textContent = data.score === null ? "—" : Number(data.score).toFixed(1);
    document.getElementById("health-coverage").textContent =
      `${data.coverage_percent}% of component weight available`;
    document.getElementById("health-formula").textContent = data.formula;
    const container = document.getElementById("health-components");
    container.replaceChildren();

    data.components.forEach((component) => {
      const item = document.createElement("section");
      item.className = "health-component";
      const heading = document.createElement("div");
      heading.className = "health-component-heading";
      appendText(heading, "strong", "", component.name);
      appendText(
        heading,
        "span",
        "",
        component.available
          ? `${component.score}/100 · ${component.weight}% weight`
          : `Unavailable · ${component.weight}% weight`,
      );
      item.append(heading);
      const track = document.createElement("div");
      track.className = "health-meter";
      const fill = document.createElement("span");
      fill.style.width = `${component.available ? Math.max(0, Math.min(100, component.score)) : 0}%`;
      track.append(fill);
      item.append(track);
      if (component.value !== null) {
        const measure = component.unit === "percent"
          ? `${Number(component.value).toFixed(1)}%`
          : String(component.value);
        appendText(item, "small", "health-measure", `Observed: ${measure}`);
      }
      appendText(item, "p", "", component.explanation);
      container.append(item);
    });
  };

  const renderAlerts = (data) => {
    const container = document.getElementById("intelligence-alerts");
    container.replaceChildren();
    if (!data.alerts.length) {
      appendText(
        container,
        "p",
        "intelligence-muted",
        data.observed_month
          ? `No configured alert thresholds were crossed in the latest available period (${data.observed_month}).`
          : "No monthly records are available for comparison.",
      );
      return;
    }

    data.alerts.forEach((alert) => {
      const card = document.createElement("article");
      card.className = `intelligence-alert-card severity-${alert.severity}`;
      const heading = document.createElement("div");
      heading.className = "intelligence-alert-heading";
      appendText(heading, "strong", "", alert.title);
      appendText(heading, "span", "severity-pill", alert.severity);
      card.append(heading);
      appendText(card, "p", "", alert.explanation);
      const metrics = document.createElement("dl");
      metrics.className = "alert-metrics";
      Object.entries(alert.supporting_metrics).forEach(([key, value]) => {
        appendText(metrics, "dt", "", key.replaceAll("_", " "));
        appendText(metrics, "dd", "", Array.isArray(value) ? value.join(", ") : String(value));
      });
      card.append(metrics);
      appendText(card, "p", "alert-action", `Suggested action: ${alert.suggested_action}`);
      container.append(card);
    });
  };

  const formatValue = (value, unit, currency = null) => {
    const number = Number(value);
    if (!Number.isFinite(number)) return String(value);
    if (unit === "percent") return `${number.toFixed(1)}%`;
    if (unit === "currency" && currency) {
      return new Intl.NumberFormat(undefined, {
        style: "currency",
        currency,
      }).format(number);
    }
    return new Intl.NumberFormat(undefined, {
      maximumFractionDigits: 2,
      minimumFractionDigits: 2,
    }).format(number);
  };

  const appendKpis = (parent, kpis, currency) => {
    if (!kpis?.length) return;
    const grid = document.createElement("div");
    grid.className = "intelligence-kpi-grid";
    kpis.forEach((kpi) => {
      const card = document.createElement("article");
      appendText(card, "span", "", kpi.label);
      appendText(
        card,
        "strong",
        kpi.available ? "" : "is-unavailable",
        kpi.available && kpi.value !== null
          ? formatValue(kpi.value, kpi.unit, currency)
          : "Unavailable",
      );
      if (kpi.kind) appendText(card, "small", "", kpi.kind);
      grid.append(card);
    });
    parent.append(grid);
  };

  const appendChart = (parent, chartData, metric) => {
    if (!chartData?.labels?.length || !window.Chart) return;
    const wrapper = document.createElement("div");
    wrapper.className = "intelligence-result-chart";
    const canvas = document.createElement("canvas");
    canvas.setAttribute("aria-label", `${metric} chart`);
    wrapper.append(canvas);
    parent.append(wrapper);

    const palette = ["#a38bff", "#42d3b5", "#ffba62", "#6db9ff"];
    const datasets = chartData.datasets?.length
      ? chartData.datasets.map((dataset, index) => ({
        label: dataset.label,
        data: dataset.values,
        backgroundColor: `${palette[index % palette.length]}45`,
        borderColor: palette[index % palette.length],
        borderWidth: 2,
        tension: 0.3,
        spanGaps: false,
      }))
      : [{
        label: metric.replaceAll("_", " "),
        data: chartData.values,
        backgroundColor: chartData.type === "bar" ? "#a38bff70" : "#a38bff20",
        borderColor: "#a38bff",
        borderWidth: 2,
        tension: 0.3,
      }];

    const instance = new window.Chart(canvas, {
      type: chartData.type,
      data: { labels: chartData.labels, datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: datasets.length > 1 } },
        scales: {
          x: { grid: { display: false } },
          y: {
            beginAtZero: true,
            ticks: {
              callback: (value) => formatValue(
                value,
                chartData.unit,
                chartData.currency,
              ),
            },
          },
        },
      },
    });
    conversationCharts.push(instance);
  };

  const renderAnswer = (data, turn) => {
    const body = turn.querySelector(".intelligence-turn-answer");
    body.replaceChildren();
    appendText(body, "p", "intelligence-answer-text", data.answer);
    appendKpis(body, data.kpis, data.currency);

    if (data.result?.rows?.length) {
      const table = document.createElement("table");
      table.className = "orders-table";
      const thead = document.createElement("thead");
      const headerRow = document.createElement("tr");
      appendText(headerRow, "th", "", "GROUP");
      appendText(headerRow, "th", "align-right", "VALUE");
      thead.append(headerRow);
      table.append(thead);
      const tbody = document.createElement("tbody");
      data.result.rows.forEach((row) => {
        const tr = document.createElement("tr");
        appendText(tr, "td", "", row.label);
        appendText(
          tr,
          "td",
          "align-right",
          formatValue(row.value, data.chart?.unit || data.result.unit, data.currency),
        );
        tbody.append(tr);
      });
      table.append(tbody);
      const tableWrap = document.createElement("div");
      tableWrap.className = "table-scroll";
      tableWrap.append(table);
      body.append(tableWrap);
    }

    appendChart(body, data.chart, data.metric);
    if (data.insights?.length) {
      const insights = document.createElement("ul");
      insights.className = "intelligence-recommendations";
      data.insights.forEach((insight) => appendText(insights, "li", "", insight));
      body.append(insights);
    }
    if (data.recommendations?.length) {
      const heading = appendText(body, "h4", "intelligence-section-label", "Suggested actions");
      heading.setAttribute("aria-label", "Suggested actions");
      const recommendations = document.createElement("ul");
      recommendations.className = "intelligence-recommendations";
      data.recommendations.forEach((item) => appendText(recommendations, "li", "", item));
      body.append(recommendations);
    }
    if (data.notice) appendText(body, "small", "intelligence-data-note", data.notice);
    if (data.data_explanation) {
      appendText(body, "small", "intelligence-data-note", data.data_explanation);
    }
    const meta = turn.querySelector(".intelligence-turn-meta");
    meta.textContent = `${data.query_mode || "database"} · ${data.data_source || "Selected dataset"} · ${data.result_type || "actual"}`;
  };

  const createTurn = (prompt) => {
    history.querySelector(".intelligence-muted")?.remove();
    const turn = document.createElement("article");
    turn.className = "intelligence-turn";
    appendText(turn, "p", "intelligence-user-question", prompt);
    appendText(turn, "p", "intelligence-turn-meta", "");
    const body = document.createElement("div");
    body.className = "intelligence-turn-answer";
    appendText(body, "p", "intelligence-muted intelligence-loading", "Calculating from the selected dataset…");
    turn.append(body);
    history.append(turn);
    turn.scrollIntoView({ block: "nearest", behavior: "smooth" });
    return turn;
  };

  const loadHealthAndAlerts = async () => {
    const params = new URLSearchParams({ dataset_id: datasetId });
    const outcomes = await Promise.allSettled([
      getJson(`${root.dataset.healthUrl}?${params}`),
      getJson(`${root.dataset.alertsUrl}?${params}`),
    ]);
    if (outcomes[0].status === "fulfilled") {
      renderHealth(outcomes[0].value);
    } else {
      document.getElementById("health-components").textContent =
        outcomes[0].reason.message;
    }
    if (outcomes[1].status === "fulfilled") {
      renderAlerts(outcomes[1].value);
    } else {
      document.getElementById("intelligence-alerts").textContent =
        outcomes[1].reason.message;
    }
  };

  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const prompt = question.value.trim();
    if (!prompt) return;
    askButton.disabled = true;
    showMessage("Analyzing selected database records…");
    const turn = createTurn(prompt);
    try {
      const response = await fetch(root.dataset.askUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": csrfToken,
        },
        body: JSON.stringify({ dataset_id: Number(datasetId), question: prompt }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "The analysis request failed.");
      renderAnswer(payload, turn);
      showMessage("");
    } catch (error) {
      const body = turn.querySelector(".intelligence-turn-answer");
      body.replaceChildren();
      appendText(
        body,
        "p",
        "intelligence-answer-text is-error",
        error.message || "The analysis request failed.",
      );
      showMessage("The question could not be answered.", true);
    } finally {
      askButton.disabled = false;
    }
  });

  clearHistory?.addEventListener("click", () => {
    conversationCharts.forEach((instance) => instance.destroy());
    conversationCharts.length = 0;
    history.replaceChildren();
    appendText(
      history,
      "p",
      "intelligence-muted",
      "Ask a question to start a conversation. History stays in this page session.",
    );
    showMessage("");
  });

  document.querySelectorAll("[data-question-example]").forEach((button) => {
    button.addEventListener("click", () => {
      question.value = button.dataset.questionExample;
      question.focus();
    });
  });

  document.getElementById("intelligence-dataset")?.addEventListener("change", (event) => {
    const params = new URLSearchParams({ dataset_id: event.target.value });
    window.location.search = params.toString();
  });

  loadHealthAndAlerts();
})();
