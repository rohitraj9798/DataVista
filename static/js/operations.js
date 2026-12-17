const message = document.getElementById("operations-message");
const errorRows = document.getElementById("error-rows");
const auditRows = document.getElementById("audit-rows");
const operationsPage = document.querySelector(".operations-page");
const statusUrl = operationsPage.dataset.statusUrl;

function addCell(row, value) {
  const cell = document.createElement("td");
  cell.textContent = value;
  row.append(cell);
}

async function refreshOperations() {
  message.textContent = "";
  try {
    const response = await fetch(statusUrl, {
      headers: { Accept: "application/json" },
    });
    const data = await response.json();
    if (!response.ok && response.status !== 503) {
      throw new Error(data.error || "Status request failed.");
    }
    document.getElementById("application-status").textContent = data.status;
    document.getElementById("database-status").textContent = data.database;
    document.getElementById("error-count").textContent = data.error_count;
    document.getElementById("audit-count").textContent = data.audit_event_count;
    errorRows.replaceChildren();
    if (!data.recent_errors.length) {
      const row = errorRows.insertRow();
      addCell(row, "No captured errors");
      row.firstChild.colSpan = 4;
    }
    for (const error of data.recent_errors) {
      const row = errorRows.insertRow();
      addCell(row, error.occurred_at);
      addCell(row, error.route);
      addCell(row, error.error_type);
      addCell(row, error.trace_id);
    }
    const auditResponse = await fetch(`${operationsPage.dataset.auditUrl}?limit=20`, {
      headers: { Accept: "application/json" },
    });
    const auditData = await auditResponse.json();
    if (!auditResponse.ok) throw new Error(auditData.error || "Audit request failed.");
    auditRows.replaceChildren();
    if (!auditData.events.length) {
      const row = auditRows.insertRow();
      addCell(row, "No audit activity");
      row.firstChild.colSpan = 4;
    }
    for (const item of auditData.events) {
      const row = auditRows.insertRow();
      addCell(row, item.created_at);
      addCell(row, item.action);
      addCell(row, item.resource_type);
      addCell(row, item.resource_id || "-");
    }
    if (!response.ok) message.textContent = "The database health check is degraded.";
  } catch (error) {
    message.textContent = error.message || "Unable to load operations status.";
  }
}

document
  .getElementById("refresh-operations")
  .addEventListener("click", refreshOperations);
refreshOperations();
