(() => {
  const form = document.getElementById("csv-upload-form");
  if (!form) return;

  const fileInput = document.getElementById("csv-file");
  const previewButton = document.getElementById("preview-csv");
  const importButton = document.getElementById("import-csv");
  const temporaryUploadMode = form.dataset.uploadMode === "temporary";
  const alert = document.getElementById("upload-alert");
  const preview = document.getElementById("csv-preview");
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";
  let previewReady = false;
  let activeUploadId = null;
  let requestInProgress = false;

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

  const postJSON = async (endpoint, payload) => {
    const response = await fetch(endpoint, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": csrfToken,
      },
      body: JSON.stringify(payload),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.error || "The request could not be completed.");
    }
    return data;
  };

  const postFile = async (endpoint) => {
    const file = fileInput.files?.[0];
    if (!file) throw new Error("Choose a CSV or Excel (.xlsx) file first.");
    const payload = new FormData();
    payload.append("file", file);
    const response = await fetch(endpoint, {
      method: "POST",
      headers: { "X-CSRFToken": csrfToken },
      body: payload,
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.error || "The request could not be completed.");
    }
    return data;
  };

  const expectedContentType = (file) =>
    file.name.toLowerCase().endsWith(".xlsx")
      ? "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
      : "text/csv";

  const putFile = (file, upload) =>
    new Promise((resolve, reject) => {
      const request = new XMLHttpRequest();
      request.open("PUT", upload.upload_url);
      request.timeout = 240000;
      Object.entries(upload.headers).forEach(([name, value]) => {
        request.setRequestHeader(name, value);
      });
      request.upload.addEventListener("progress", (event) => {
        if (event.lengthComputable) {
          setAlert(`Uploading your file… ${Math.round((event.loaded / event.total) * 100)}%`);
        } else {
          setAlert("Uploading your file…");
        }
      });
      request.addEventListener("load", () => {
        if (request.status >= 200 && request.status < 300) {
          resolve();
        } else {
          reject(Object.assign(new Error("Direct upload failed."), { status: request.status }));
        }
      });
      request.addEventListener("error", () => reject(new Error("Could not reach temporary storage. Check the bucket CORS configuration and retry.")));
      request.addEventListener("timeout", () => reject(new Error("The direct upload timed out. Start a new upload and retry.")));
      request.send(file);
    });

  const initiateAndUpload = async (file, allowExpiredRetry = true) => {
    const upload = await postJSON("/api/uploads/initiate", {
      filename: file.name,
      content_type: expectedContentType(file),
      size_bytes: file.size,
    });
    activeUploadId = upload.upload_id;
    try {
      await putFile(file, upload);
    } catch (error) {
      const expired = error?.status === 403;
      if (expired && allowExpiredRetry) {
        activeUploadId = null;
        setAlert("The upload link may have expired. Creating a fresh upload link…");
        return initiateAndUpload(file, false);
      }
      throw error;
    }
    return upload.upload_id;
  };

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (requestInProgress) return;
    requestInProgress = true;
    previewReady = false;
    activeUploadId = null;
    importButton.hidden = true;
    previewButton.disabled = true;
    fileInput.disabled = true;
    const file = fileInput.files?.[0];
    try {
      if (!file) throw new Error("Choose a CSV or Excel (.xlsx) file first.");
      const maxBytes = Number(fileInput.dataset.maxBytes);
      if (Number.isFinite(maxBytes) && maxBytes > 0 && file.size > maxBytes) {
        throw new Error(`This file is larger than ${fileInput.dataset.maxSize}. Choose a smaller file.`);
      }
      let data;
      if (temporaryUploadMode) {
        const uploadId = await initiateAndUpload(file);
        setAlert("Upload complete. Checking file contents and preparing a preview…");
        data = await postJSON("/api/uploads/validate", { upload_id: uploadId });
      } else {
        setAlert("Reading and validating your file…");
        data = await postFile("/api/datasets/preview");
      }
      renderPreview(data);
      setAlert("Preview ready. Review the profile and quality checks before importing.");
    } catch (error) {
      preview.hidden = true;
      activeUploadId = null;
      setAlert(error instanceof Error ? error.message : "Could not preview this file.", true);
    } finally {
      previewButton.disabled = false;
      fileInput.disabled = false;
      requestInProgress = false;
    }
  });

  fileInput.addEventListener("change", () => {
    previewReady = false;
    activeUploadId = null;
    preview.hidden = true;
    importButton.hidden = true;
    setAlert("");
  });

  importButton.addEventListener("click", async () => {
    if (
      !previewReady ||
      (temporaryUploadMode && !activeUploadId) ||
      requestInProgress
    ) return;
    requestInProgress = true;
    importButton.disabled = true;
    fileInput.disabled = true;
    setAlert("Verifying the upload again and importing cleaned rows…");
    try {
      const result = temporaryUploadMode
        ? await postJSON("/api/uploads/complete", { upload_id: activeUploadId })
        : await postFile("/api/datasets/import");
      setAlert(`Imported ${result.records_imported} cleaned rows. Quality score: ${result.quality_score}%.`);
      const analysisLink = document.getElementById("analysis-link");
      analysisLink.href = `/analytics?dataset_id=${encodeURIComponent(result.import_id)}`;
      analysisLink.hidden = false;
      importButton.hidden = true;
      previewReady = false;
      activeUploadId = null;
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
      fileInput.disabled = false;
      requestInProgress = false;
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
