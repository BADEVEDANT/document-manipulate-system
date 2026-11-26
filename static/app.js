const state = {
  sessionId: null,
  filename: "",
  fileType: "", // "pdf" | "docx" | "image"
  ext: "",
  fields: [],
  graphics: [],
  autoReplacements: {},   // field_id -> new_text
  manualReplacements: {}, // field_id -> new_text
  offsets: {},            // field_id -> {dx, dy} in doc units (PDF pts or image px)
  graphicOffsets: {},     // graphic_id -> {dx, dy} in doc units
  addedTexts: [],         // [{id, page, text, x, y, font_size, family, bold, italic, color_hex}]
  originalPreviews: [],
  clonedPreviews: [],
  activeTab: "original",
  infoDebounceTimer: null,
  previewDebounceTimer: null,
  undoStack: [],
  redoStack: [],
  activeRequests: 0,
};

const el = {
  statusBadge: document.getElementById("statusBadge"),
  statusSpinner: document.getElementById("statusSpinner"),
  loadingOverlay: document.getElementById("loadingOverlay"),
  loadingMessage: document.getElementById("loadingMessage"),
  docDropzone: document.getElementById("docDropzone"),
  docFileInput: document.getElementById("docFileInput"),
  docFileLabel: document.getElementById("docFileLabel"),
  infoFileInput: document.getElementById("infoFileInput"),
  infoTextarea: document.getElementById("infoTextarea"),
  autoMapBtn: document.getElementById("autoMapBtn"),
  mapSummary: document.getElementById("mapSummary"),
  fieldCount: document.getElementById("fieldCount"),
  fieldsList: document.getElementById("fieldsList"),
  addedCount: document.getElementById("addedCount"),
  addedTextsList: document.getElementById("addedTextsList"),
  addTextBtn: document.getElementById("addTextBtn"),
  undoBtn: document.getElementById("undoBtn"),
  redoBtn: document.getElementById("redoBtn"),
  resetFieldsBtn: document.getElementById("resetFieldsBtn"),
  liveAutoToggle: document.getElementById("liveAutoToggle"),
  previewClonedBtn: document.getElementById("previewClonedBtn"),
  exportFormatSelect: document.getElementById("exportFormatSelect"),
  generateBtn: document.getElementById("generateBtn"),
  previewTabs: document.getElementById("previewTabs"),
  previewStage: document.getElementById("previewStage"),
};

function setStatus(msg) {
  el.statusBadge.textContent = msg;
}

function setLoading(isLoading, message = "Processing...") {
  if (isLoading) {
    state.activeRequests += 1;
    if (el.statusSpinner) el.statusSpinner.classList.remove("hidden");
    if (el.loadingOverlay) {
      el.loadingMessage.textContent = message;
      el.loadingOverlay.classList.remove("hidden");
    }
  } else {
    state.activeRequests = Math.max(0, state.activeRequests - 1);
    if (state.activeRequests === 0) {
      if (el.statusSpinner) el.statusSpinner.classList.add("hidden");
      if (el.loadingOverlay) el.loadingOverlay.classList.add("hidden");
    }
  }
}

function getEffectiveReplacements() {
  return { ...state.autoReplacements, ...state.manualReplacements };
}

function supportsVisualPreview() {
  return state.fileType === "pdf" || state.fileType === "image";
}

function isLiveAutoEnabled() {
  return el.liveAutoToggle ? el.liveAutoToggle.checked : true;
}

function createSnapshot() {
  return JSON.stringify({
    autoReplacements: state.autoReplacements,
    manualReplacements: state.manualReplacements,
    offsets: state.offsets,
    graphicOffsets: state.graphicOffsets,
    addedTexts: state.addedTexts,
    infoText: el.infoTextarea.value,
  });
}

function pushHistorySnapshot(prevSnapshot) {
  if (!state.sessionId) return;
  const current = createSnapshot();
  if (prevSnapshot === current) return;
  state.undoStack.push(prevSnapshot);
  if (state.undoStack.length > 50) state.undoStack.shift();
  state.redoStack = [];
  updateUndoRedoButtons();
}

function restoreSnapshot(snapJson) {
  const snap = JSON.parse(snapJson);
  state.autoReplacements = snap.autoReplacements || {};
  state.manualReplacements = snap.manualReplacements || {};
  state.offsets = snap.offsets || {};
  state.graphicOffsets = snap.graphicOffsets || {};
  state.addedTexts = snap.addedTexts || [];
  el.infoTextarea.value = snap.infoText || "";
  renderFields();
  renderAddedTexts();
  renderPreview();
  if (supportsVisualPreview() && isLiveAutoEnabled()) {
    refreshClonedPreview();
  }
  updateUndoRedoButtons();
}

function undo() {
  if (!state.undoStack.length) return;
  state.redoStack.push(createSnapshot());
  const prev = state.undoStack.pop();
  restoreSnapshot(prev);
  setStatus("Undid last change");
}

function redo() {
  if (!state.redoStack.length) return;
  state.undoStack.push(createSnapshot());
  const next = state.redoStack.pop();
  restoreSnapshot(next);
  setStatus("Redid change");
}

function updateUndoRedoButtons() {
  if (el.undoBtn) el.undoBtn.disabled = state.undoStack.length === 0;
  if (el.redoBtn) el.redoBtn.disabled = state.redoStack.length === 0;
}

function applyLoadedDocument(data) {
  state.sessionId = data.session_id;
  state.filename = data.filename;
  state.fileType = data.file_type;
  state.ext = data.ext || data.filename.split(".").pop().toLowerCase();
  state.fields = data.fields || [];
  state.graphics = data.graphics || [];
  state.autoReplacements = {};
  state.manualReplacements = {};
  state.offsets = {};
  state.graphicOffsets = {};
  state.addedTexts = [];
  state.originalPreviews = data.previews || [];
  state.clonedPreviews = [];
  state.activeTab = "original";
  state.undoStack = [];
  state.redoStack = [];

  el.docFileLabel.textContent = `Loaded: ${data.filename} (${state.ext.toUpperCase()})`;
  el.autoMapBtn.disabled = false;
  el.resetFieldsBtn.disabled = false;
  el.generateBtn.disabled = false;
  el.exportFormatSelect.disabled = false;
  el.addTextBtn.disabled = !supportsVisualPreview();
  el.previewClonedBtn.disabled = !supportsVisualPreview();
  el.mapSummary.textContent = "";
  updateUndoRedoButtons();

  renderFields();
  renderAddedTexts();
  renderPreview();
  setStatus(`Ready - ${state.fields.length} fields, ${state.graphics.length} graphics`);
}

async function uploadDocFile(file) {
  setStatus(`Parsing ${file.name}...`);
  setLoading(true, `Analyzing ${file.name}...`);
  try {
    const fd = new FormData();
    fd.append("file", file);
    const res = await fetch("/api/upload-doc", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) {
      alert(data.detail || "Upload failed");
      setStatus("Upload error");
      return;
    }
    applyLoadedDocument(data);
    if (el.infoTextarea.value.trim()) {
      await runAutoMap();
    }
  } finally {
    setLoading(false);
  }
}

async function runAutoMap(infoFile = null, forcePreview = false) {
  if (!state.sessionId) return;
  const prevSnap = createSnapshot();

  const rawText = el.infoTextarea.value.trim();
  if (!rawText && !infoFile) {
    state.autoReplacements = {};
    el.mapSummary.textContent = "";
    pushHistorySnapshot(prevSnap);
    renderFields();
    if (forcePreview || isLiveAutoEnabled()) schedulePreviewUpdate();
    return;
  }

  setStatus("Mapping fields...");
  setLoading(true, "Mapping information to fields...");
  try {
    const fd = new FormData();
    fd.append("session_id", state.sessionId);
    fd.append("info_text", el.infoTextarea.value);
    if (infoFile) {
      fd.append("info_file", infoFile);
    }

    const res = await fetch("/api/auto-map", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) {
      state.autoReplacements = {};
      el.mapSummary.textContent = data.detail || "No valid Key: Value pairs found.";
      pushHistorySnapshot(prevSnap);
      renderFields();
      if (forcePreview || isLiveAutoEnabled()) schedulePreviewUpdate();
      setStatus("Waiting for valid info");
      return;
    }

    state.autoReplacements = {};
    for (const prop of data.proposals) {
      state.autoReplacements[prop.field_id] = prop.new_text;
    }
    pushHistorySnapshot(prevSnap);

    el.mapSummary.textContent = `Mapped ${data.mapped_count} of ${data.parsed_count} info entries.`;
    renderFields();
    setStatus(`Mapped ${data.mapped_count} fields`);

    if (supportsVisualPreview() && (forcePreview || isLiveAutoEnabled())) {
      await refreshClonedPreview();
    }
  } finally {
    setLoading(false);
  }
}

function scheduleAutoMap() {
  if (!state.sessionId || !isLiveAutoEnabled()) return;
  clearTimeout(state.infoDebounceTimer);
  state.infoDebounceTimer = setTimeout(() => {
    runAutoMap();
  }, 350);
}

function schedulePreviewUpdate() {
  if (!state.sessionId || !supportsVisualPreview() || !isLiveAutoEnabled()) return;
  clearTimeout(state.previewDebounceTimer);
  state.previewDebounceTimer = setTimeout(() => {
    refreshClonedPreview();
  }, 320);
}

function renderFields() {
  el.fieldCount.textContent = state.fields.length;
  if (!state.fields.length) {
    el.fieldsList.innerHTML = `<div class="empty-state">No editable text fields found.</div>`;
    return;
  }

  const effective = getEffectiveReplacements();
  el.fieldsList.innerHTML = "";
  for (const f of state.fields) {
    const currentVal = effective[f.id] ?? f.text;
    const isModified = currentVal !== f.text || Boolean(state.offsets[f.id]);

    const row = document.createElement("div");
    row.className = `field-row ${isModified ? "modified" : ""}`;
    row.dataset.fieldId = f.id;

    const labelText = f.label_hint ? f.label_hint : `Field ${f.id}`;
    const metaText = f.entity_type !== "text" ? f.entity_type : (f.font_size ? `${f.font_size}pt` : "text");

    row.innerHTML = `
      <div class="field-meta">
        <span class="field-label">${escapeHtml(labelText)}</span>
        <span class="field-meta-info">${escapeHtml(metaText)}</span>
      </div>
      <input class="field-input" type="text" value="${escapeAttr(currentVal)}" />
    `;

    const input = row.querySelector("input");
    let preEditSnap = null;
    input.addEventListener("focus", () => {
      preEditSnap = createSnapshot();
    });
    input.addEventListener("input", (e) => {
      const val = e.target.value;
      if (val === f.text && state.autoReplacements[f.id] === undefined) {
        delete state.manualReplacements[f.id];
        row.classList.remove("modified");
      } else if (val === state.autoReplacements[f.id]) {
        delete state.manualReplacements[f.id];
        row.classList.toggle("modified", val !== f.text);
      } else {
        state.manualReplacements[f.id] = val;
        row.classList.toggle("modified", val !== f.text);
      }
      updateOverlayHighlight(f.id);
      schedulePreviewUpdate();
    });
    input.addEventListener("blur", () => {
      if (preEditSnap !== null) {
        pushHistorySnapshot(preEditSnap);
        preEditSnap = null;
      }
    });

    el.fieldsList.appendChild(row);
  }
}

function addCustomTextAt(page, x, y) {
  if (!state.sessionId || !supportsVisualPreview()) return;
  const prevSnap = createSnapshot();
  const pageInfo = state.originalPreviews.find((p) => p.page === page) || state.originalPreviews[0];
  const defaultFs = state.fileType === "image" ? Math.max(18, Math.round(pageInfo.height * 0.025)) : 16;
  const id = `add_${Date.now()}_${Math.floor(Math.random() * 1000)}`;
  state.addedTexts.push({
    id,
    page,
    text: "New Text",
    x: Number(x.toFixed(1)),
    y: Number(y.toFixed(1)),
    font_size: defaultFs,
    family: "sans",
    bold: false,
    italic: false,
    color_hex: "#1e293b",
  });
  pushHistorySnapshot(prevSnap);
  renderAddedTexts();
  renderPreview();
  schedulePreviewUpdate();
  setStatus("Added new text - drag to reposition or edit on the left");
}

function renderAddedTexts() {
  el.addedCount.textContent = state.addedTexts.length;
  if (!state.addedTexts.length) {
    el.addedTextsList.innerHTML = `<div class="empty-state-compact">No custom texts added yet.</div>`;
    return;
  }

  el.addedTextsList.innerHTML = "";
  for (const item of state.addedTexts) {
    const row = document.createElement("div");
    row.className = "added-row";
    row.innerHTML = `
      <input class="field-input added-txt-inp" type="text" value="${escapeAttr(item.text)}" placeholder="Enter text..." />
      <div class="added-row-controls">
        <select class="added-mini-select added-fam">
          <option value="sans" ${item.family === "sans" ? "selected" : ""}>Sans</option>
          <option value="serif" ${item.family === "serif" ? "selected" : ""}>Serif</option>
          <option value="script" ${item.family === "script" ? "selected" : ""}>Script</option>
        </select>
        <input class="added-mini-num added-size" type="number" min="8" max="240" value="${item.font_size}" title="Font size" />
        <input class="added-color-input added-clr" type="color" value="${item.color_hex}" title="Text color" />
        <label class="toggle-label"><input type="checkbox" class="added-bold" ${item.bold ? "checked" : ""} /> Bold</label>
        <button class="clay-btn clay-btn-ghost clay-btn-sm added-del" type="button" title="Remove">Remove</button>
      </div>
    `;

    const txtInp = row.querySelector(".added-txt-inp");
    let preSnap = null;
    txtInp.addEventListener("focus", () => { preSnap = createSnapshot(); });
    txtInp.addEventListener("input", (e) => {
      item.text = e.target.value;
      if (state.activeTab === "original") renderPreview();
      schedulePreviewUpdate();
    });
    txtInp.addEventListener("blur", () => {
      if (preSnap !== null) { pushHistorySnapshot(preSnap); preSnap = null; }
    });

    row.querySelector(".added-fam").addEventListener("change", (e) => {
      const snap = createSnapshot();
      item.family = e.target.value;
      pushHistorySnapshot(snap);
      if (state.activeTab === "original") renderPreview();
      schedulePreviewUpdate();
    });

    row.querySelector(".added-size").addEventListener("change", (e) => {
      const snap = createSnapshot();
      item.font_size = Math.max(8, Number(e.target.value) || 16);
      pushHistorySnapshot(snap);
      if (state.activeTab === "original") renderPreview();
      schedulePreviewUpdate();
    });

    row.querySelector(".added-clr").addEventListener("input", (e) => {
      item.color_hex = e.target.value;
      if (state.activeTab === "original") renderPreview();
      schedulePreviewUpdate();
    });

    row.querySelector(".added-bold").addEventListener("change", (e) => {
      const snap = createSnapshot();
      item.bold = e.target.checked;
      pushHistorySnapshot(snap);
      if (state.activeTab === "original") renderPreview();
      schedulePreviewUpdate();
    });

    row.querySelector(".added-del").addEventListener("click", () => {
      const snap = createSnapshot();
      state.addedTexts = state.addedTexts.filter((x) => x.id !== item.id);
      pushHistorySnapshot(snap);
      renderAddedTexts();
      renderPreview();
      schedulePreviewUpdate();
    });

    el.addedTextsList.appendChild(row);
  }
}

function updateOverlayHighlight(fieldId) {
  const overlay = el.previewStage.querySelector(`[data-overlay-id="${fieldId}"]`);
  if (!overlay) return;
  const f = state.fields.find((x) => x.id === fieldId);
  const effective = getEffectiveReplacements();
  const modified =
    (f && effective[fieldId] !== undefined && effective[fieldId] !== f.text) || Boolean(state.offsets[fieldId]);
  overlay.classList.toggle("modified", Boolean(modified));
}

function makeDraggable(overlayEl, item, pageInfo, offsetMap, onClickNoDrag) {
  overlayEl.addEventListener("mousedown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const wrapper = overlayEl.parentElement;
    const rect = wrapper.getBoundingClientRect();
    const startX = e.clientX;
    const startY = e.clientY;
    const prevOff = offsetMap[item.id] || { dx: 0, dy: 0 };
    const preDragSnap = createSnapshot();
    const [x0, y0] = item.bbox;
    let moved = false;

    overlayEl.classList.add("dragging");

    function onMove(ev) {
      const dxPx = ev.clientX - startX;
      const dyPx = ev.clientY - startY;
      if (Math.abs(dxPx) > 3 || Math.abs(dyPx) > 3) moved = true;

      const scaleX = pageInfo.width / rect.width;
      const scaleY = pageInfo.height / rect.height;
      const newDx = prevOff.dx + dxPx * scaleX;
      const newDy = prevOff.dy + dyPx * scaleY;

      overlayEl.style.left = `${((x0 + newDx) / pageInfo.width) * 100}%`;
      overlayEl.style.top = `${((y0 + newDy) / pageInfo.height) * 100}%`;
    }

    function onUp(ev) {
      document.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseup", onUp);
      overlayEl.classList.remove("dragging");

      if (!moved) {
        if (onClickNoDrag) onClickNoDrag();
        return;
      }

      const dxPx = ev.clientX - startX;
      const dyPx = ev.clientY - startY;
      const scaleX = pageInfo.width / rect.width;
      const scaleY = pageInfo.height / rect.height;
      offsetMap[item.id] = {
        dx: Number((prevOff.dx + dxPx * scaleX).toFixed(2)),
        dy: Number((prevOff.dy + dyPx * scaleY).toFixed(2)),
      };
      pushHistorySnapshot(preDragSnap);
      overlayEl.classList.add("modified");
      setStatus(`Moved ${item.id} - ${isLiveAutoEnabled() ? "updating preview..." : "click Update Preview"}`);
      schedulePreviewUpdate();
    }

    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
  });
}

function makeAddedTextDraggable(overlayEl, item, pageInfo) {
  overlayEl.addEventListener("mousedown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const wrapper = overlayEl.parentElement;
    const rect = wrapper.getBoundingClientRect();
    const startX = e.clientX;
    const startY = e.clientY;
    const startItemX = item.x;
    const startItemY = item.y;
    const preSnap = createSnapshot();
    let moved = false;
    overlayEl.classList.add("dragging");

    function onMove(ev) {
      const dxPx = ev.clientX - startX;
      const dyPx = ev.clientY - startY;
      if (Math.abs(dxPx) > 3 || Math.abs(dyPx) > 3) moved = true;
      const nx = Math.max(0, startItemX + dxPx * (pageInfo.width / rect.width));
      const ny = Math.max(0, startItemY + dyPx * (pageInfo.height / rect.height));
      overlayEl.style.left = `${(nx / pageInfo.width) * 100}%`;
      overlayEl.style.top = `${(ny / pageInfo.height) * 100}%`;
    }

    function onUp(ev) {
      document.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseup", onUp);
      overlayEl.classList.remove("dragging");
      if (!moved) return;
      const dxPx = ev.clientX - startX;
      const dyPx = ev.clientY - startY;
      item.x = Number(Math.max(0, startItemX + dxPx * (pageInfo.width / rect.width)).toFixed(1));
      item.y = Number(Math.max(0, startItemY + dyPx * (pageInfo.height / rect.height)).toFixed(1));
      pushHistorySnapshot(preSnap);
      schedulePreviewUpdate();
    }

    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
  });
}

function renderPreview() {
  const showCloned = state.activeTab === "cloned" && state.clonedPreviews.length > 0;
  const previews = showCloned ? state.clonedPreviews : state.originalPreviews;

  if (supportsVisualPreview() && state.originalPreviews.length > 0) {
    el.previewTabs.style.display = "flex";
    el.previewTabs.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === state.activeTab);
    });
  } else {
    el.previewTabs.style.display = "none";
  }

  if (!previews.length) {
    if (state.fileType === "docx") {
      el.previewStage.innerHTML = `<div class="empty-state">DOCX loaded (${escapeHtml(state.filename)}).<br/>Edit fields on the left and click <strong>Generate and Download</strong> to download in your chosen format.</div>`;
    } else {
      el.previewStage.innerHTML = `<div class="empty-state">Document preview will appear here after upload.</div>`;
    }
    return;
  }

  const effective = getEffectiveReplacements();
  el.previewStage.innerHTML = "";
  for (const p of previews) {
    const wrapper = document.createElement("div");
    wrapper.className = "page-wrapper";

    // Enable drag-and-drop new text placement directly onto any page
    wrapper.addEventListener("dragover", (e) => {
      if (e.dataTransfer.types.includes("application/x-add-text")) {
        e.preventDefault();
        wrapper.classList.add("drop-target");
      }
    });
    wrapper.addEventListener("dragleave", () => wrapper.classList.remove("drop-target"));
    wrapper.addEventListener("drop", (e) => {
      if (!e.dataTransfer.types.includes("application/x-add-text")) return;
      e.preventDefault();
      wrapper.classList.remove("drop-target");
      const rect = wrapper.getBoundingClientRect();
      const docX = ((e.clientX - rect.left) / rect.width) * p.width;
      const docY = ((e.clientY - rect.top) / rect.height) * p.height;
      addCustomTextAt(p.page, docX, docY);
    });

    const img = document.createElement("img");
    img.src = p.image_data_url;
    img.alt = `Page ${p.page + 1}`;
    wrapper.appendChild(img);

    if (!showCloned) {
      const pageGraphics = state.graphics.filter((g) => g.page === p.page && g.bbox);
      for (const g of pageGraphics) {
        const [x0, y0, x1, y1] = g.bbox;
        const off = state.graphicOffsets[g.id] || { dx: 0, dy: 0 };
        const gov = document.createElement("div");
        gov.className = "gfx-overlay";
        if (Math.abs(off.dx) >= 1 || Math.abs(off.dy) >= 1) gov.classList.add("modified");
        gov.style.left = `${((x0 + off.dx) / p.width) * 100}%`;
        gov.style.top = `${((y0 + off.dy) / p.height) * 100}%`;
        gov.style.width = `${((x1 - x0) / p.width) * 100}%`;
        gov.style.height = `${((y1 - y0) / p.height) * 100}%`;
        gov.title = `Graphic (${g.kind}) - drag to move`;
        makeDraggable(gov, g, p, state.graphicOffsets, null);
        wrapper.appendChild(gov);
      }

      const pageFields = state.fields.filter((f) => f.page === p.page && f.bbox);
      for (const f of pageFields) {
        const [x0, y0, x1, y1] = f.bbox;
        const off = state.offsets[f.id] || { dx: 0, dy: 0 };
        const ov = document.createElement("div");
        ov.className = "bbox-overlay";
        ov.dataset.overlayId = f.id;
        if ((effective[f.id] !== undefined && effective[f.id] !== f.text) || Math.abs(off.dx) >= 1 || Math.abs(off.dy) >= 1) {
          ov.classList.add("modified");
        }
        ov.style.left = `${((x0 + off.dx) / p.width) * 100}%`;
        ov.style.top = `${((y0 + off.dy) / p.height) * 100}%`;
        ov.style.width = `${((x1 - x0) / p.width) * 100}%`;
        ov.style.height = `${((y1 - y0) / p.height) * 100}%`;
        ov.title = `${f.label_hint ? f.label_hint + ": " : ""}${f.text} (Click to edit / Drag to move)`;
        makeDraggable(ov, f, p, state.offsets, () => focusField(f.id));
        wrapper.appendChild(ov);
      }

      const pageAdded = state.addedTexts.filter((a) => a.page === p.page);
      for (const item of pageAdded) {
        const aov = document.createElement("div");
        aov.className = "added-overlay";
        aov.style.left = `${(item.x / p.width) * 100}%`;
        aov.style.top = `${(item.y / p.height) * 100}%`;
        aov.style.color = item.color_hex;
        aov.style.fontSize = `${Math.max(11, Math.round((item.font_size / p.height) * 420))}px`;
        aov.textContent = item.text || "New Text";
        aov.title = "Drag to reposition added text";
        makeAddedTextDraggable(aov, item, p);
        wrapper.appendChild(aov);
      }
    }

    el.previewStage.appendChild(wrapper);
  }
}

function focusField(fieldId) {
  el.fieldsList.querySelectorAll(".field-row").forEach((r) => r.classList.remove("active-highlight"));
  const row = el.fieldsList.querySelector(`[data-field-id="${fieldId}"]`);
  if (row) {
    row.classList.add("active-highlight");
    row.scrollIntoView({ behavior: "smooth", block: "center" });
    const inp = row.querySelector("input");
    if (inp) {
      inp.focus();
      inp.select();
    }
  }
}

async function refreshClonedPreview() {
  if (!state.sessionId || !supportsVisualPreview()) return;
  setStatus("Updating preview...");
  setLoading(true, "Rendering cloned preview...");
  try {
    const fd = new FormData();
    fd.append("session_id", state.sessionId);
    fd.append("replacements_json", JSON.stringify(getEffectiveReplacements()));
    fd.append("offsets_json", JSON.stringify(state.offsets));
    fd.append("graphic_offsets_json", JSON.stringify(state.graphicOffsets));
    fd.append("added_texts_json", JSON.stringify(state.addedTexts));

    const res = await fetch("/api/preview-cloned", { method: "POST", body: fd });
    if (!res.ok) {
      setStatus("Preview failed");
      return;
    }
    const data = await res.json();
    state.clonedPreviews = data.previews || [];
    state.activeTab = "cloned";
    renderPreview();
    setStatus("Cloned preview updated");
  } finally {
    setLoading(false);
  }
}

async function generateAndDownload() {
  if (!state.sessionId) return;
  const targetFmt = el.exportFormatSelect ? el.exportFormatSelect.value : "original";
  setStatus("Generating cloned document...");
  setLoading(true, "Generating final document...");
  try {
    const fd = new FormData();
    fd.append("session_id", state.sessionId);
    fd.append("replacements_json", JSON.stringify(getEffectiveReplacements()));
    fd.append("offsets_json", JSON.stringify(state.offsets));
    fd.append("graphic_offsets_json", JSON.stringify(state.graphicOffsets));
    fd.append("added_texts_json", JSON.stringify(state.addedTexts));
    fd.append("output_format", targetFmt);

    const res = await fetch("/api/generate", { method: "POST", body: fd });
    if (!res.ok) {
      alert("Generation failed");
      setStatus("Generation error");
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    const stem = state.filename.replace(/\.[^.]+$/, "");
    const outExt = targetFmt === "original" ? state.ext : targetFmt;
    a.href = url;
    a.download = `${stem}_cloned.${outExt}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    setStatus(`Downloaded ${stem}_cloned.${outExt}`);
  } finally {
    setLoading(false);
  }
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function escapeAttr(s) {
  return escapeHtml(s);
}

// Event bindings
el.docFileInput.addEventListener("change", (e) => {
  if (e.target.files[0]) uploadDocFile(e.target.files[0]);
});

el.docDropzone.addEventListener("dragover", (e) => {
  e.preventDefault();
  el.docDropzone.classList.add("dragover");
});

el.docDropzone.addEventListener("dragleave", () => {
  el.docDropzone.classList.remove("dragover");
});

el.docDropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  el.docDropzone.classList.remove("dragover");
  if (e.dataTransfer.files[0]) uploadDocFile(e.dataTransfer.files[0]);
});

el.infoFileInput.addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  const text = await file.text();
  el.infoTextarea.value = text;
  if (state.sessionId) {
    await runAutoMap(file, true);
  }
});

el.infoTextarea.addEventListener("input", () => scheduleAutoMap());

el.autoMapBtn.addEventListener("click", () => runAutoMap(null, true));
el.previewClonedBtn.addEventListener("click", async () => {
  if (el.infoTextarea.value.trim()) {
    await runAutoMap(null, true);
  } else {
    await refreshClonedPreview();
  }
});
el.generateBtn.addEventListener("click", () => generateAndDownload());

el.addTextBtn.addEventListener("dragstart", (e) => {
  e.dataTransfer.setData("application/x-add-text", "1");
  e.dataTransfer.effectAllowed = "copy";
  if (state.activeTab !== "original") {
    state.activeTab = "original";
    renderPreview();
  }
});

el.addTextBtn.addEventListener("click", () => {
  const p = state.originalPreviews[0];
  if (!p) return;
  addCustomTextAt(p.page, p.width * 0.35, p.height * 0.45);
});

el.undoBtn.addEventListener("click", () => undo());
el.redoBtn.addEventListener("click", () => redo());

el.resetFieldsBtn.addEventListener("click", () => {
  const prevSnap = createSnapshot();
  state.autoReplacements = {};
  state.manualReplacements = {};
  state.offsets = {};
  state.graphicOffsets = {};
  state.addedTexts = [];
  state.clonedPreviews = [];
  state.activeTab = "original";
  el.infoTextarea.value = "";
  el.mapSummary.textContent = "";
  pushHistorySnapshot(prevSnap);
  renderFields();
  renderAddedTexts();
  renderPreview();
  setStatus("Reset all fields and positions");
});

el.previewTabs.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.activeTab = btn.dataset.tab;
    renderPreview();
  });
});

document.addEventListener("keydown", (e) => {
  const mod = e.ctrlKey || e.metaKey;
  if (!mod) return;
  const key = e.key.toLowerCase();
  if (key === "z" && !e.shiftKey) {
    if (state.undoStack.length > 0) {
      e.preventDefault();
      undo();
    }
  } else if (key === "y" || (key === "z" && e.shiftKey)) {
    if (state.redoStack.length > 0) {
      e.preventDefault();
      redo();
    }
  }
});
