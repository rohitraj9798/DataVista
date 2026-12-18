(() => {
  const form = document.getElementById("csv-upload-form");
  if (!form) return;

  const fileInput = document.getElementById("csv-file");
  const previewButton = document.getElementById("preview-csv");
  const importButton = document.getElementById("import-csv");
  const alert = document.getElementById("upload-alert");
  const preview = document.getElementById("csv-preview");
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";
  let previewReady = false;

  const setAlert = (message, isError = false) => {
    alert.hidden = !message;
    alert.textContent = message || "";
    alert.classList.toggle("tool-alert-error", isError);
  };

  const appendCell = (row, value, heading = false) => {
    const cell = document.createElement(heading ? "th" : "td");
    cell.textContent = value === null || value === undefined ? "—" : String(value);
    row.append(cell);
  };

  const renderPreview = (data) => {
    document.getElementById("preview-title").textContent = data.filename;
    document.getElementById("preview-summary").textContent =
      `${data.quality_report.rows_imported} cleaned rows · ${data.quality_report.invalid_rows_removed} invalid rows and ${data.quality_report.duplicate_rows_removed} exact duplicates removed`;
    const badge = document.getElementById("quality-badge");
    badge.textContent = `Quality ${data.quality_score}%`;
    badge.classList.toggle("quality-low", data.quality_score < 70);

    const head = document.getElementById("preview-head");
    const body = document.getElementById("preview-body");
    head.replaceChildren();
    body.replaceChildren();
    const heading = document.createElement("tr");
    data.columns.forEach((column) => appendCell(heading, column.replaceAll("_", " "), true));
    head.append(heading);
    data.preview.forEach((record) => {
      const row = document.createElement("tr");
      data.columns.forEach((column) => appendCell(row, record[column]));
      body.append(row);
    });

    const profiles = document.getElementById("column-profiles");
    profiles.replaceChildren();
    data.column_profiles.forEach((profile) => {
      const card = document.createElement("div");
      const title = document.createElement("strong");
      title.textContent = profile.field;
      const details = document.createElement("span");
      details.textContent = `${profile.inferred_type} · ${profile.unique_count} unique · ${profile.missing_count} missing`;
      const samples = document.createElement("small");
      samples.textContent = `Examples: ${profile.sample_values.join(", ") || "none"}`;
      card.append(title, details, samples);
      profiles.append(card);
    });

    const details = document.getElementById("quality-details");
    details.replaceChildren();
    Object.entries(data.quality_report.outliers_detected).forEach(([field, count]) => {
      const item = document.createElement("span");
      item.textContent = `${field} outliers: ${count} (retained)`;
      details.append(item);
    });
    preview.hidden = false;
    importButton.hidden = false;
    previewReady = true;
  };

  const postFile = async (endpoint) => {
    const file = fileInput.files?.[0];
    if (!file) throw new Error("Choose a CSV or Excel (.xlsx) file first.");
    const maxBytes = Number(fileInput.dataset.maxBytes);
    if (Number.isFinite(maxBytes) && maxBytes > 0 && file.size > maxBytes) {
      throw new Error(
        `This file is larger than ${fileInput.dataset.maxSize}. Choose a smaller file.`,
      );
    }
    const payload = new FormData();
    payload.append("file", file);
    const response = await fetch(endpoint, {
      method: "POST",
      headers: { "X-CSRFToken": csrfToken },
      body: payload,
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "The request could not be completed.");
    return data;
  };

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    previewReady = false;
    importButton.hidden = true;
    previewButton.disabled = true;
    setAlert("Reading and validating your file…");
    try {
      const data = await postFile("/api/datasets/preview");
      renderPreview(data);
      setAlert("Preview ready. Review the profile and quality checks before importing.");
    } catch (error) {
      preview.hidden = true;
      setAlert(error instanceof Error ? error.message : "Could not preview this file.", true);
    } finally {
      previewButton.disabled = false;
    }
  });

  fileInput.addEventListener("change", () => {
    previewReady = false;
    preview.hidden = true;
    importButton.hidden = true;
    setAlert("");
  });

  importButton.addEventListener("click", async () => {
    if (!previewReady) return;
    importButton.disabled = true;
    setAlert("Importing cleaned rows…");
    try {
      const result = await postFile("/api/datasets/import");
      setAlert(`Imported ${result.records_imported} cleaned rows. Quality score: ${result.quality_score}%.`);
      const analysisLink = document.getElementById("analysis-link");
      analysisLink.href = `/analytics?dataset_id=${encodeURIComponent(result.import_id)}`;
      analysisLink.hidden = false;
      importButton.hidden = true;
      previewReady = false;
      try {
        await refreshHistory();
      } catch {
        setAlert("Import completed, but import history could not be refreshed.", true);
      }
    } catch (error) {
      setAlert(error instanceof Error ? error.message : "Could not import this file.", true);
      try {
        await refreshHistory();
      } catch {
        setAlert("Import failed, and import history could not be refreshed.", true);
      }
    } finally {
      importButton.disabled = false;
    }
  });

  const refreshHistory = async () => {
    const response = await fetch("/api/datasets/imports");
    if (!response.ok) throw new Error("Could not refresh import history.");
    const data = await response.json();
    const body = document.getElementById("import-history");
    body.replaceChildren();
    if (!data.imports.length) {
      const row = document.createElement("tr");
      row.className = "empty-row";
      const cell = document.createElement("td");
      cell.colSpan = 6;
      cell.textContent = "No imports recorded.";
      row.append(cell);
      body.append(row);
      return;
    }
    data.imports.forEach((item) => {
      const row = document.createElement("tr");
      const dataset = document.createElement("td");
      const name = document.createElement("span");
      name.className = "order-reference";
      name.textContent = item.dataset_name;
      dataset.append(name);
      if (item.error_message) {
        const error = document.createElement("small");
        error.className = "history-error";
        error.textContent = item.error_message;
        dataset.append(error);
      }
      const type = document.createElement("td");
      type.textContent = item.dataset_type.toUpperCase();
      const statusCell = document.createElement("td");
      const status = document.createElement("span");
      status.className = `status-pill ${item.status === "completed" ? "delivered" : "canceled"}`;
      status.textContent = item.status;
      statusCell.append(status);
      const rows = document.createElement("td");
      rows.className = "align-right";
      rows.textContent = String(item.records_imported);
      const quality = document.createElement("td");
      quality.className = "align-right";
      quality.textContent = item.quality_score === null ? "—" : `${item.quality_score}%`;
      const importedAt = document.createElement("td");
      importedAt.textContent = new Date(item.imported_at).toLocaleString();
      row.append(dataset, type, statusCell, rows, quality, importedAt);
      body.append(row);
    });
  };
})();
