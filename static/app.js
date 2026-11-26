const DB_NAME = "vertiq_doc_cloner_db";
const DB_STORE = "workspace_store";
const DB_KEY = "active_workspace";

const state = {
  sessionId: null,
  filename: "",
  fileType: "", // "pdf" | "docx" | "image"
  ext: "",
  themeFamily: "serif",
  fields: [],
  graphics: [],
  autoReplacements: {},   // field_id -> new_text
  manualReplacements: {}, // field_id -> new_text
  fontOverrides: {},      // field_id -> {font_size?, font_family?, is_bold?}
  selectedFieldIds: new Set(),
  offsets: {},            // field_id -> {dx, dy}
  graphicTransforms: {},  // graphic_id -> {dx, dy, width?, height?, crop?, deleted?}
  selectedGraphic: null,  // {kind: "detected" | "added", id: string}
  clipboardGraphic: null, // {name, data_url, width, height, x, y, page, remove_bg}
  marqueeMode: false,
  addedTexts: [],         // [{id, page, text, x, y, font_size, family, bold, italic, color_hex}]
  addedImages: [],        // [{id, page, name, data_url, x, y, width, height, remove_bg}]
  originalPreviews: [],
  clonedPreviews: [],
  activeTab: "original",  // "original" (Edit & Drag Mode) | "cloned"
  infoDebounceTimer: null,
  previewDebounceTimer: null,
  saveDebounceTimer: null,
  undoStack: [],
  redoStack: [],
  activeRequests: 0,
};

const el = {
  statusBadge: document.getElementById("statusBadge"),
  statusSpinner: document.getElementById("statusSpinner"),
  loadingOverlay: document.getElementById("loadingOverlay"),
  loadingMessage: document.getElementById("loadingMessage"),
  clearWorkspaceBtn: document.getElementById("clearWorkspaceBtn"),
  docDropzone: document.getElementById("docDropzone"),
  docFileInput: document.getElementById("docFileInput"),
  docFileLabel: document.getElementById("docFileLabel"),
  infoFileInput: document.getElementById("infoFileInput"),
  infoTextarea: document.getElementById("infoTextarea"),
  autoMapBtn: document.getElementById("autoMapBtn"),
  mapSummary: document.getElementById("mapSummary"),
  fieldCount: document.getElementById("fieldCount"),
  fieldsList: document.getElementById("fieldsList"),
  bulkBar: document.getElementById("bulkBar"),
  bulkCount: document.getElementById("bulkCount"),
  bulkMinusBtn: document.getElementById("bulkMinusBtn"),
  bulkPlusBtn: document.getElementById("bulkPlusBtn"),
  bulkSyncSizeBtn: document.getElementById("bulkSyncSizeBtn"),
  bulkFontSelect: document.getElementById("bulkFontSelect"),
  bulkClearBtn: document.getElementById("bulkClearBtn"),
  addedCount: document.getElementById("addedCount"),
  addedTextsList: document.getElementById("addedTextsList"),
  addTextBtn: document.getElementById("addTextBtn"),
  addedImgCount: document.getElementById("addedImgCount"),
  addedImagesList: document.getElementById("addedImagesList"),
  sigFileInput: document.getElementById("sigFileInput"),
  sigRemoveBgToggle: document.getElementById("sigRemoveBgToggle"),
  undoBtn: document.getElementById("undoBtn"),
  redoBtn: document.getElementById("redoBtn"),
  resetFieldsBtn: document.getElementById("resetFieldsBtn"),
  liveAutoToggle: document.getElementById("liveAutoToggle"),
  previewClonedBtn: document.getElementById("previewClonedBtn"),
  exportFormatSelect: document.getElementById("exportFormatSelect"),
  generateBtn: document.getElementById("generateBtn"),
  previewTabs: document.getElementById("previewTabs"),
  marqueeToolBtn: document.getElementById("marqueeToolBtn"),
  pasteGraphicBtn: document.getElementById("pasteGraphicBtn"),
  gfxActionBar: document.getElementById("gfxActionBar"),
  selectedGfxLabel: document.getElementById("selectedGfxLabel"),
  copyGfxBtn: document.getElementById("copyGfxBtn"),
  cropGfxBtn: document.getElementById("cropGfxBtn"),
  toggleDeleteGfxBtn: document.getElementById("toggleDeleteGfxBtn"),
  previewStage: document.getElementById("previewStage"),
  cropModal: document.getElementById("cropModal"),
  cropStage: document.getElementById("cropStage"),
  cropPreviewImg: document.getElementById("cropPreviewImg"),
  cropBox: document.getElementById("cropBox"),
  cropCancelBtn: document.getElementById("cropCancelBtn"),
  cropResetBtn: document.getElementById("cropResetBtn"),
  cropApplyBtn: document.getElementById("cropApplyBtn"),
};

// ---------------- IndexedDB Auto-Persistence ----------------
function openWorkspaceDB() {
  return new Promise((resolve, reject) => {
    if (!window.indexedDB) {
      reject(new Error("IndexedDB unavailable"));
      return;
    }
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(DB_STORE)) {
        db.createObjectStore(DB_STORE);
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function saveWorkspaceToDB() {
  if (!state.sessionId) return;
  try {
    const db = await openWorkspaceDB();
    const payload = {
      sessionId: state.sessionId,
      filename: state.filename,
      fileType: state.fileType,
      ext: state.ext,
      themeFamily: state.themeFamily,
      fields: state.fields,
      graphics: state.graphics,
      autoReplacements: state.autoReplacements,
      manualReplacements: state.manualReplacements,
      fontOverrides: state.fontOverrides,
      offsets: state.offsets,
      graphicTransforms: state.graphicTransforms,
      addedTexts: state.addedTexts,
      addedImages: state.addedImages,
      originalPreviews: state.originalPreviews,
      clonedPreviews: state.clonedPreviews,
      activeTab: state.activeTab,
      infoText: el.infoTextarea.value,
      liveAuto: el.liveAutoToggle.checked,
      exportFormat: el.exportFormatSelect.value,
      undoStack: state.undoStack.slice(-25),
      redoStack: state.redoStack.slice(-25),
    };
    const tx = db.transaction(DB_STORE, "readwrite");
    tx.objectStore(DB_STORE).put(payload, DB_KEY);
    db.close();
  } catch (err) {
    console.warn("Workspace autosave skipped:", err);
  }
}

function scheduleSaveWorkspace() {
  if (!state.sessionId) return;
  clearTimeout(state.saveDebounceTimer);
  state.saveDebounceTimer = setTimeout(() => {
    saveWorkspaceToDB();
  }, 200);
}

async function loadWorkspaceFromDB() {
  try {
    const db = await openWorkspaceDB();
    return await new Promise((resolve) => {
      const tx = db.transaction(DB_STORE, "readonly");
      const req = tx.objectStore(DB_STORE).get(DB_KEY);
      req.onsuccess = () => {
        db.close();
        resolve(req.result || null);
      };
      req.onerror = () => {
        db.close();
        resolve(null);
      };
    });
  } catch {
    return null;
  }
}

async function clearSavedWorkspaceDB() {
  try {
    const db = await openWorkspaceDB();
    const tx = db.transaction(DB_STORE, "readwrite");
    tx.objectStore(DB_STORE).delete(DB_KEY);
    db.close();
  } catch {
    // ignore
  }
}

async function restoreSavedWorkspace() {
  const saved = await loadWorkspaceFromDB();
  if (!saved || !saved.sessionId) return;

  try {
    const res = await fetch(`/api/session/${encodeURIComponent(saved.sessionId)}`);
    if (!res.ok) {
      await clearSavedWorkspaceDB();
      return;
    }
    const fresh = await res.json();
    state.sessionId = fresh.session_id;
    state.filename = fresh.filename;
    state.fileType = fresh.file_type;
    state.ext = fresh.ext;
    state.themeFamily = fresh.theme_family || saved.themeFamily || "serif";
    state.fields = fresh.fields || saved.fields || [];
    state.graphics = fresh.graphics || saved.graphics || [];
    state.autoReplacements = saved.autoReplacements || {};
    state.manualReplacements = saved.manualReplacements || {};
    state.fontOverrides = saved.fontOverrides || {};
    state.offsets = saved.offsets || {};
    state.graphicTransforms = saved.graphicTransforms || {};
    state.addedTexts = saved.addedTexts || [];
    state.addedImages = saved.addedImages || [];
    state.originalPreviews = fresh.previews || saved.originalPreviews || [];
    state.clonedPreviews = saved.clonedPreviews || [];
    state.activeTab = saved.activeTab || "original";
    state.undoStack = saved.undoStack || [];
    state.redoStack = saved.redoStack || [];

    el.infoTextarea.value = saved.infoText || "";
    if (typeof saved.liveAuto === "boolean") el.liveAutoToggle.checked = saved.liveAuto;
    if (saved.exportFormat) el.exportFormatSelect.value = saved.exportFormat;

    enableWorkspaceUI();
    renderFields();
    renderAddedTexts();
    renderAddedImages();
    renderPreview();
    updateGraphicActionBar();
    setStatus(`Restored saved session: ${state.filename}`);
  } catch (err) {
    console.warn("Restore failed:", err);
  }
}

// ---------------- UI Helpers ----------------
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

function enableWorkspaceUI() {
  el.docFileLabel.textContent = `Loaded: ${state.filename} (${state.ext.toUpperCase()})`;
  el.autoMapBtn.disabled = false;
  el.resetFieldsBtn.disabled = false;
  el.generateBtn.disabled = false;
  el.exportFormatSelect.disabled = false;
  el.addTextBtn.disabled = !supportsVisualPreview();
  el.sigFileInput.disabled = !supportsVisualPreview();
  el.previewClonedBtn.disabled = !supportsVisualPreview();
  el.clearWorkspaceBtn.classList.remove("hidden");
  updateUndoRedoButtons();
  updateBulkBar();
}

// ---------------- Undo / Redo ----------------
function createSnapshot() {
  return JSON.stringify({
    autoReplacements: state.autoReplacements,
    manualReplacements: state.manualReplacements,
    fontOverrides: state.fontOverrides,
    offsets: state.offsets,
    graphicTransforms: state.graphicTransforms,
    addedTexts: state.addedTexts,
    addedImages: state.addedImages,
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
  scheduleSaveWorkspace();
}

function restoreSnapshot(snapJson) {
  const snap = JSON.parse(snapJson);
  state.autoReplacements = snap.autoReplacements || {};
  state.manualReplacements = snap.manualReplacements || {};
  state.fontOverrides = snap.fontOverrides || {};
  state.offsets = snap.offsets || {};
  state.graphicTransforms = snap.graphicTransforms || {};
  state.addedTexts = snap.addedTexts || [];
  state.addedImages = snap.addedImages || [];
  el.infoTextarea.value = snap.infoText || "";
  renderFields();
  renderAddedTexts();
  renderAddedImages();
  updateGraphicActionBar();
  renderPreview();
  if (supportsVisualPreview() && isLiveAutoEnabled() && state.activeTab === "cloned") {
    refreshClonedPreview(true);
  }
  updateUndoRedoButtons();
  scheduleSaveWorkspace();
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

function updateBulkBar() {
  const n = state.selectedFieldIds.size;
  if (!el.bulkBar) return;
  el.bulkBar.classList.toggle("hidden", n === 0);
  el.bulkCount.textContent = `${n} selected`;
}

function applyLoadedDocument(data) {
  state.sessionId = data.session_id;
  state.filename = data.filename;
  state.fileType = data.file_type;
  state.ext = data.ext || data.filename.split(".").pop().toLowerCase();
  state.themeFamily = data.theme_family || "serif";
  state.fields = data.fields || [];
  state.graphics = data.graphics || [];
  state.autoReplacements = {};
  state.manualReplacements = {};
  state.fontOverrides = {};
  state.selectedFieldIds = new Set();
  state.offsets = {};
  state.graphicTransforms = {};
  state.selectedGraphic = null;
  state.addedTexts = [];
  state.addedImages = [];
  state.originalPreviews = data.previews || [];
  state.clonedPreviews = [];
  state.activeTab = "original";
  state.undoStack = [];
  state.redoStack = [];

  el.mapSummary.textContent = "";
  enableWorkspaceUI();
  updateGraphicActionBar();
  renderFields();
  renderAddedTexts();
  renderAddedImages();
  renderPreview();
  saveWorkspaceToDB();
  setStatus(`Ready - ${state.fields.length} fields, ${state.graphics.length} graphics (theme: ${state.themeFamily})`);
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

async function runAutoMap(infoFile = null, forceSwitchToCloned = false) {
  if (!state.sessionId) return;
  const prevSnap = createSnapshot();

  const rawText = el.infoTextarea.value.trim();
  if (!rawText && !infoFile) {
    state.autoReplacements = {};
    el.mapSummary.textContent = "";
    pushHistorySnapshot(prevSnap);
    renderFields();
    renderPreview();
    if (forceSwitchToCloned || (isLiveAutoEnabled() && state.activeTab === "cloned")) {
      schedulePreviewUpdate(forceSwitchToCloned);
    }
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
      if (forceSwitchToCloned || (isLiveAutoEnabled() && state.activeTab === "cloned")) {
        schedulePreviewUpdate(forceSwitchToCloned);
      }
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
    renderPreview();
    setStatus(`Mapped ${data.mapped_count} fields`);

    if (supportsVisualPreview() && (forceSwitchToCloned || (isLiveAutoEnabled() && state.activeTab === "cloned"))) {
      await refreshClonedPreview(forceSwitchToCloned);
    }
  } finally {
    setLoading(false);
  }
}

function scheduleAutoMap() {
  scheduleSaveWorkspace();
  if (!state.sessionId || !isLiveAutoEnabled()) return;
  clearTimeout(state.infoDebounceTimer);
  state.infoDebounceTimer = setTimeout(() => {
    runAutoMap(null, false);
  }, 350);
}

// Sticky Drag Mode: NEVER switches activeTab away from "original" unless switchToCloned === true!
function schedulePreviewUpdate(switchToCloned = false) {
  scheduleSaveWorkspace();
  if (!state.sessionId || !supportsVisualPreview()) return;
  if (!switchToCloned && (!isLiveAutoEnabled() || state.activeTab === "original")) {
    return;
  }
  clearTimeout(state.previewDebounceTimer);
  state.previewDebounceTimer = setTimeout(() => {
    refreshClonedPreview(switchToCloned);
  }, 320);
}

function setFieldFontOverride(fieldId, patch) {
  const f = state.fields.find((x) => x.id === fieldId);
  if (!f) return;
  const cur = state.fontOverrides[fieldId] || {};
  state.fontOverrides[fieldId] = { ...cur, ...patch };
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
    const ov = state.fontOverrides[f.id] || {};
    const curSize = Math.round(ov.font_size ?? f.font_size ?? 14);
    const curFam = ov.font_family || "auto";
    const isModified = currentVal !== f.text || Boolean(state.offsets[f.id]) || Boolean(state.fontOverrides[f.id]);
    const isChecked = state.selectedFieldIds.has(f.id);

    const row = document.createElement("div");
    row.className = `field-row ${isModified ? "modified" : ""}`;
    row.dataset.fieldId = f.id;

    const labelText = f.label_hint ? f.label_hint : `Field ${f.id}`;

    row.innerHTML = `
      <div class="field-meta">
        <div class="field-meta-left">
          <input type="checkbox" class="field-select-chk" ${isChecked ? "checked" : ""} title="Select for bulk resize/style" />
          <span class="field-label">${escapeHtml(labelText)}</span>
        </div>
        <div class="field-size-controls">
          <select class="field-font-select" title="Font family">
            <option value="auto" ${curFam === "auto" ? "selected" : ""}>Auto</option>
            <option value="serif" ${curFam === "serif" ? "selected" : ""}>Serif</option>
            <option value="script" ${curFam === "script" ? "selected" : ""}>Script</option>
            <option value="sans" ${curFam === "sans" ? "selected" : ""}>Sans</option>
          </select>
          <button type="button" class="clay-btn clay-btn-ghost clay-btn-xs size-minus" title="Decrease font size">-</button>
          <input type="number" class="field-size-input" min="6" max="300" value="${curSize}" title="Font size" />
          <button type="button" class="clay-btn clay-btn-ghost clay-btn-xs size-plus" title="Increase font size">+</button>
        </div>
      </div>
      <input class="field-input" type="text" value="${escapeAttr(currentVal)}" />
    `;

    row.querySelector(".field-select-chk").addEventListener("change", (e) => {
      if (e.target.checked) state.selectedFieldIds.add(f.id);
      else state.selectedFieldIds.delete(f.id);
      updateBulkBar();
    });

    const sizeInput = row.querySelector(".field-size-input");
    const applySize = (newSz) => {
      const clamped = Math.max(6, Math.min(300, Math.round(newSz)));
      const snap = createSnapshot();
      setFieldFontOverride(f.id, { font_size: clamped });
      sizeInput.value = clamped;
      row.classList.add("modified");
      pushHistorySnapshot(snap);
      schedulePreviewUpdate(false);
    };

    row.querySelector(".size-minus").addEventListener("click", () => applySize((Number(sizeInput.value) || curSize) - 2));
    row.querySelector(".size-plus").addEventListener("click", () => applySize((Number(sizeInput.value) || curSize) + 2));
    sizeInput.addEventListener("change", (e) => applySize(Number(e.target.value) || curSize));

    row.querySelector(".field-font-select").addEventListener("change", (e) => {
      const snap = createSnapshot();
      setFieldFontOverride(f.id, { font_family: e.target.value });
      row.classList.add("modified");
      pushHistorySnapshot(snap);
      schedulePreviewUpdate(false);
    });

    const input = row.querySelector(".field-input");
    let preEditSnap = null;
    input.addEventListener("focus", () => {
      preEditSnap = createSnapshot();
    });
    input.addEventListener("input", (e) => {
      const val = e.target.value;
      if (val === f.text && state.autoReplacements[f.id] === undefined) {
        delete state.manualReplacements[f.id];
      } else if (val === state.autoReplacements[f.id]) {
        delete state.manualReplacements[f.id];
      } else {
        state.manualReplacements[f.id] = val;
      }
      const mod = (val !== f.text) || Boolean(state.offsets[f.id]) || Boolean(state.fontOverrides[f.id]);
      row.classList.toggle("modified", mod);
      updateOverlayHighlight(f.id);
      schedulePreviewUpdate(false);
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
    family: state.themeFamily || "serif",
    bold: false,
    italic: false,
    color_hex: "#1e293b",
  });
  pushHistorySnapshot(prevSnap);
  renderAddedTexts();
  renderPreview();
  schedulePreviewUpdate(false);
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
          <option value="serif" ${item.family === "serif" ? "selected" : ""}>Serif</option>
          <option value="script" ${item.family === "script" ? "selected" : ""}>Script</option>
          <option value="sans" ${item.family === "sans" ? "selected" : ""}>Sans</option>
        </select>
        <button type="button" class="clay-btn clay-btn-ghost clay-btn-xs added-minus">-</button>
        <input class="added-mini-num added-size" type="number" min="6" max="300" value="${item.font_size}" title="Font size" />
        <button type="button" class="clay-btn clay-btn-ghost clay-btn-xs added-plus">+</button>
        <input class="added-color-input added-clr" type="color" value="${item.color_hex}" title="Text color" />
        <label class="toggle-label"><input type="checkbox" class="added-bold" ${item.bold ? "checked" : ""} /> Bold</label>
        <button class="clay-btn clay-btn-ghost clay-btn-sm added-del" type="button">Remove</button>
      </div>
    `;

    const txtInp = row.querySelector(".added-txt-inp");
    let preSnap = null;
    txtInp.addEventListener("focus", () => { preSnap = createSnapshot(); });
    txtInp.addEventListener("input", (e) => {
      item.text = e.target.value;
      if (state.activeTab === "original") renderPreview();
      schedulePreviewUpdate(false);
    });
    txtInp.addEventListener("blur", () => {
      if (preSnap !== null) { pushHistorySnapshot(preSnap); preSnap = null; }
    });

    const sizeInp = row.querySelector(".added-size");
    const setAddedSize = (ns) => {
      const snap = createSnapshot();
      item.font_size = Math.max(6, Math.min(300, Math.round(ns)));
      sizeInp.value = item.font_size;
      pushHistorySnapshot(snap);
      if (state.activeTab === "original") renderPreview();
      schedulePreviewUpdate(false);
    };
    row.querySelector(".added-minus").addEventListener("click", () => setAddedSize(item.font_size - 2));
    row.querySelector(".added-plus").addEventListener("click", () => setAddedSize(item.font_size + 2));
    sizeInp.addEventListener("change", (e) => setAddedSize(Number(e.target.value) || 16));

    row.querySelector(".added-fam").addEventListener("change", (e) => {
      const snap = createSnapshot();
      item.family = e.target.value;
      pushHistorySnapshot(snap);
      if (state.activeTab === "original") renderPreview();
      schedulePreviewUpdate(false);
    });

    row.querySelector(".added-clr").addEventListener("input", (e) => {
      item.color_hex = e.target.value;
      if (state.activeTab === "original") renderPreview();
      schedulePreviewUpdate(false);
    });

    row.querySelector(".added-bold").addEventListener("change", (e) => {
      const snap = createSnapshot();
      item.bold = e.target.checked;
      pushHistorySnapshot(snap);
      if (state.activeTab === "original") renderPreview();
      schedulePreviewUpdate(false);
    });

    row.querySelector(".added-del").addEventListener("click", () => {
      const snap = createSnapshot();
      state.addedTexts = state.addedTexts.filter((x) => x.id !== item.id);
      pushHistorySnapshot(snap);
      renderAddedTexts();
      renderPreview();
      schedulePreviewUpdate(false);
    });

    el.addedTextsList.appendChild(row);
  }
}

function renderAddedImages() {
  el.addedImgCount.textContent = state.addedImages.length;
  if (!state.addedImages.length) {
    el.addedImagesList.innerHTML = `<div class="empty-state-compact">Upload a signature or stamp image, or copy/capture a graphic from the preview.</div>`;
    return;
  }

  el.addedImagesList.innerHTML = "";
  for (const sig of state.addedImages) {
    const row = document.createElement("div");
    row.className = "added-row";
    row.innerHTML = `
      <div class="field-meta">
        <span class="field-label">${escapeHtml(sig.name)}</span>
        <div class="row-gap">
          <button class="clay-btn clay-btn-ghost clay-btn-sm sig-crop" type="button">Crop</button>
          <button class="clay-btn clay-btn-ghost clay-btn-sm sig-copy" type="button">Copy</button>
          <button class="clay-btn clay-btn-ghost clay-btn-sm sig-del" type="button">Remove</button>
        </div>
      </div>
      <div class="added-row-controls">
        <span class="muted">Width:</span>
        <input class="added-mini-num sig-w" type="number" min="16" max="2000" value="${Math.round(sig.width)}" />
        <span class="muted">Height:</span>
        <input class="added-mini-num sig-h" type="number" min="16" max="2000" value="${Math.round(sig.height)}" />
      </div>
    `;

    row.querySelector(".sig-w").addEventListener("change", (e) => {
      const snap = createSnapshot();
      const nw = Math.max(16, Number(e.target.value) || sig.width);
      const ratio = sig.height / Math.max(1, sig.width);
      sig.width = nw;
      sig.height = Math.max(16, Math.round(nw * ratio));
      pushHistorySnapshot(snap);
      renderAddedImages();
      renderPreview();
      schedulePreviewUpdate(false);
    });

    row.querySelector(".sig-h").addEventListener("change", (e) => {
      const snap = createSnapshot();
      sig.height = Math.max(16, Number(e.target.value) || sig.height);
      pushHistorySnapshot(snap);
      renderPreview();
      schedulePreviewUpdate(false);
    });

    row.querySelector(".sig-crop").addEventListener("click", () => {
      state.selectedGraphic = { kind: "added", id: sig.id };
      openCropModalForSelected();
    });

    row.querySelector(".sig-copy").addEventListener("click", () => {
      state.selectedGraphic = { kind: "added", id: sig.id };
      copySelectedGraphic();
    });

    row.querySelector(".sig-del").addEventListener("click", () => {
      const snap = createSnapshot();
      state.addedImages = state.addedImages.filter((x) => x.id !== sig.id);
      if (state.selectedGraphic?.id === sig.id) state.selectedGraphic = null;
      pushHistorySnapshot(snap);
      updateGraphicActionBar();
      renderAddedImages();
      renderPreview();
      schedulePreviewUpdate(false);
    });

    el.addedImagesList.appendChild(row);
  }
}

async function handleSignatureUpload(file) {
  if (!state.sessionId || !supportsVisualPreview()) return;
  setLoading(true, `Preparing ${file.name}...`);
  try {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("remove_bg", el.sigRemoveBgToggle.checked ? "true" : "false");
    const res = await fetch("/api/prepare-signature", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) {
      alert(data.detail || "Could not process image.");
      return;
    }

    const pageInfo = state.originalPreviews[0];
    const targetW = Math.min(pageInfo.width * 0.25, Math.max(80, data.width));
    const scale = targetW / Math.max(1, data.width);
    const targetH = Math.max(24, data.height * scale);

    const prevSnap = createSnapshot();
    const newId = `sig_${Date.now()}`;
    state.addedImages.push({
      id: newId,
      page: pageInfo.page,
      name: data.name,
      data_url: data.data_url,
      x: Number((pageInfo.width * 0.62).toFixed(1)),
      y: Number((pageInfo.height * 0.72).toFixed(1)),
      width: Number(targetW.toFixed(1)),
      height: Number(targetH.toFixed(1)),
      remove_bg: el.sigRemoveBgToggle.checked,
    });
    state.selectedGraphic = { kind: "added", id: newId };
    pushHistorySnapshot(prevSnap);
    updateGraphicActionBar();
    renderAddedImages();
    renderPreview();
    schedulePreviewUpdate(false);
    setStatus("Signature added - drag to move, corner handle to resize");
  } finally {
    setLoading(false);
  }
}

// ---------------- Graphic Selection, Copy, Paste, Crop, Remove ----------------
function updateGraphicActionBar() {
  if (el.pasteGraphicBtn) {
    el.pasteGraphicBtn.classList.toggle("hidden", !state.clipboardGraphic);
  }
  if (!state.selectedGraphic || state.activeTab !== "original") {
    el.gfxActionBar.classList.add("hidden");
    return;
  }
  el.gfxActionBar.classList.remove("hidden");
  if (state.selectedGraphic.kind === "detected") {
    const tr = state.graphicTransforms[state.selectedGraphic.id] || {};
    const deleted = Boolean(tr.deleted);
    el.selectedGfxLabel.textContent = `Graphic ${state.selectedGraphic.id}${deleted ? " (Removed)" : ""}`;
    el.toggleDeleteGfxBtn.textContent = deleted ? "Restore" : "Remove";
  } else {
    const item = state.addedImages.find((s) => s.id === state.selectedGraphic.id);
    el.selectedGfxLabel.textContent = item ? `Graphic: ${item.name}` : "Graphic selected";
    el.toggleDeleteGfxBtn.textContent = "Remove";
  }
}

async function copySelectedGraphic() {
  if (!state.selectedGraphic || !state.sessionId) return;
  if (state.selectedGraphic.kind === "added") {
    const item = state.addedImages.find((s) => s.id === state.selectedGraphic.id);
    if (!item) return;
    state.clipboardGraphic = { ...item };
    updateGraphicActionBar();
    setStatus(`Copied ${item.name} - press Ctrl+V or click Paste Graphic`);
    return;
  }

  const g = state.graphics.find((x) => x.id === state.selectedGraphic.id);
  if (!g) return;
  const tr = state.graphicTransforms[g.id] || {};
  const gb = g.bbox;
  const ow = gb[2] - gb[0];
  const oh = gb[3] - gb[1];
  let bbox = [...gb];
  if (tr.crop && tr.crop.length === 4) {
    bbox = [
      gb[0] + tr.crop[0] * ow,
      gb[1] + tr.crop[1] * oh,
      gb[0] + tr.crop[2] * ow,
      gb[1] + tr.crop[3] * oh,
    ];
  }
  setLoading(true, "Copying graphic...");
  try {
    const fd = new FormData();
    fd.append("session_id", state.sessionId);
    fd.append("page", String(g.page));
    fd.append("bbox_json", JSON.stringify(bbox));
    fd.append("remove_bg", "false");
    const res = await fetch("/api/extract-graphic", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) return;
    state.clipboardGraphic = {
      name: `Copy of ${g.id}`,
      data_url: data.data_url,
      width: tr.width || (bbox[2] - bbox[0]),
      height: tr.height || (bbox[3] - bbox[1]),
      x: gb[0] + (tr.dx || 0),
      y: gb[1] + (tr.dy || 0),
      page: g.page,
      remove_bg: false,
    };
    updateGraphicActionBar();
    setStatus(`Copied ${g.id} - press Ctrl+V or click Paste Graphic`);
  } finally {
    setLoading(false);
  }
}

function pasteCopiedGraphic() {
  if (!state.clipboardGraphic || !state.sessionId) return;
  const snap = createSnapshot();
  const c = state.clipboardGraphic;
  const newId = `pasted_${Date.now()}_${Math.floor(Math.random() * 1000)}`;
  const item = {
    id: newId,
    page: c.page || 0,
    name: c.name || "Pasted Graphic",
    data_url: c.data_url,
    x: Number((c.x + 24).toFixed(1)),
    y: Number((c.y + 24).toFixed(1)),
    width: Number(c.width.toFixed(1)),
    height: Number(c.height.toFixed(1)),
    remove_bg: Boolean(c.remove_bg),
  };
  state.addedImages.push(item);
  state.clipboardGraphic = { ...item }; // successive pastes cascade nicely
  state.selectedGraphic = { kind: "added", id: newId };
  pushHistorySnapshot(snap);
  updateGraphicActionBar();
  renderAddedImages();
  renderPreview();
  schedulePreviewUpdate(false);
  setStatus("Pasted graphic - drag to position or resize");
}

function toggleDeleteSelectedGraphic() {
  if (!state.selectedGraphic) return;
  const snap = createSnapshot();
  if (state.selectedGraphic.kind === "detected") {
    const gid = state.selectedGraphic.id;
    const cur = state.graphicTransforms[gid] || { dx: 0, dy: 0 };
    state.graphicTransforms[gid] = { ...cur, deleted: !cur.deleted };
    pushHistorySnapshot(snap);
    updateGraphicActionBar();
    renderPreview();
    schedulePreviewUpdate(false);
    setStatus(state.graphicTransforms[gid].deleted ? `Removed graphic ${gid}` : `Restored graphic ${gid}`);
  } else {
    const sid = state.selectedGraphic.id;
    state.addedImages = state.addedImages.filter((s) => s.id !== sid);
    state.selectedGraphic = null;
    pushHistorySnapshot(snap);
    updateGraphicActionBar();
    renderAddedImages();
    renderPreview();
    schedulePreviewUpdate(false);
    setStatus("Removed graphic");
  }
}

// ---------------- Interactive Crop Modal ----------------
const cropState = {
  target: null,
  crop: [0.05, 0.05, 0.95, 0.95],
};

function updateCropBoxUI() {
  const [x0, y0, x1, y1] = cropState.crop;
  el.cropBox.style.left = `${x0 * 100}%`;
  el.cropBox.style.top = `${y0 * 100}%`;
  el.cropBox.style.width = `${(x1 - x0) * 100}%`;
  el.cropBox.style.height = `${(y1 - y0) * 100}%`;
}

async function openCropModalForSelected() {
  if (!state.selectedGraphic || !state.sessionId) return;
  cropState.target = { ...state.selectedGraphic };

  if (state.selectedGraphic.kind === "added") {
    const item = state.addedImages.find((s) => s.id === state.selectedGraphic.id);
    if (!item) return;
    el.cropPreviewImg.src = item.data_url;
    cropState.crop = [0.05, 0.05, 0.95, 0.95];
    updateCropBoxUI();
    el.cropModal.classList.remove("hidden");
    return;
  }

  const g = state.graphics.find((x) => x.id === state.selectedGraphic.id);
  if (!g) return;
  const tr = state.graphicTransforms[g.id] || {};
  setLoading(true, "Loading graphic for crop...");
  try {
    const fd = new FormData();
    fd.append("session_id", state.sessionId);
    fd.append("page", String(g.page));
    fd.append("bbox_json", JSON.stringify(g.bbox));
    fd.append("remove_bg", "false");
    const res = await fetch("/api/extract-graphic", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) return;
    el.cropPreviewImg.src = data.data_url;
    cropState.crop = tr.crop ? [...tr.crop] : [0.05, 0.05, 0.95, 0.95];
    updateCropBoxUI();
    el.cropModal.classList.remove("hidden");
  } finally {
    setLoading(false);
  }
}

el.cropResetBtn.addEventListener("click", () => {
  cropState.crop = [0.0, 0.0, 1.0, 1.0];
  updateCropBoxUI();
});

el.cropCancelBtn.addEventListener("click", () => {
  el.cropModal.classList.add("hidden");
  cropState.target = null;
});

el.cropApplyBtn.addEventListener("click", async () => {
  if (!cropState.target) return;
  const snap = createSnapshot();
  const [cx0, cy0, cx1, cy1] = cropState.crop.map((v) => Number(v.toFixed(4)));

  if (cropState.target.kind === "detected") {
    const g = state.graphics.find((x) => x.id === cropState.target.id);
    if (g) {
      const cur = state.graphicTransforms[g.id] || { dx: 0, dy: 0 };
      const origW = g.bbox[2] - g.bbox[0];
      const origH = g.bbox[3] - g.bbox[1];
      state.graphicTransforms[g.id] = {
        ...cur,
        crop: [cx0, cy0, cx1, cy1],
        width: Number(((cx1 - cx0) * origW).toFixed(2)),
        height: Number(((cy1 - cy0) * origH).toFixed(2)),
      };
    }
    el.cropModal.classList.add("hidden");
    pushHistorySnapshot(snap);
    renderPreview();
    schedulePreviewUpdate(false);
    setStatus("Applied crop to graphic");
  } else {
    const item = state.addedImages.find((s) => s.id === cropState.target.id);
    if (!item) return;
    setLoading(true, "Applying crop...");
    try {
      const fd = new FormData();
      fd.append("data_url", item.data_url);
      fd.append("crop_json", JSON.stringify([cx0, cy0, cx1, cy1]));
      const res = await fetch("/api/crop-image-data", { method: "POST", body: fd });
      const data = await res.json();
      if (res.ok) {
        item.data_url = data.data_url;
        item.width = Number(((cx1 - cx0) * item.width).toFixed(1));
        item.height = Number(((cy1 - cy0) * item.height).toFixed(1));
      }
      el.cropModal.classList.add("hidden");
      pushHistorySnapshot(snap);
      renderAddedImages();
      renderPreview();
      schedulePreviewUpdate(false);
      setStatus("Cropped graphic");
    } finally {
      setLoading(false);
    }
  }
});

// Drag crop box & handles inside Crop Modal
el.cropBox.addEventListener("mousedown", (e) => {
  e.preventDefault();
  const rect = el.cropStage.getBoundingClientRect();
  const startX = e.clientX;
  const startY = e.clientY;
  const orig = [...cropState.crop];
  const corner = e.target.dataset.corner || "";

  function onMove(ev) {
    const dx = (ev.clientX - startX) / rect.width;
    const dy = (ev.clientY - startY) / rect.height;
    let [x0, y0, x1, y1] = orig;

    if (!corner) {
      const w = x1 - x0;
      const h = y1 - y0;
      x0 = Math.max(0, Math.min(1 - w, x0 + dx));
      y0 = Math.max(0, Math.min(1 - h, y0 + dy));
      x1 = x0 + w;
      y1 = y0 + h;
    } else {
      if (corner.includes("l")) x0 = Math.max(0, Math.min(x1 - 0.05, x0 + dx));
      if (corner.includes("r")) x1 = Math.min(1, Math.max(x0 + 0.05, x1 + dx));
      if (corner.includes("t")) y0 = Math.max(0, Math.min(y1 - 0.05, y0 + dy));
      if (corner.includes("b")) y1 = Math.min(1, Math.max(y0 + 0.05, y1 + dy));
    }
    cropState.crop = [x0, y0, x1, y1];
    updateCropBoxUI();
  }

  function onUp() {
    document.removeEventListener("mousemove", onMove);
    document.removeEventListener("mouseup", onUp);
  }
  document.addEventListener("mousemove", onMove);
  document.addEventListener("mouseup", onUp);
});

// ---------------- Preview Overlays & Draggable Handlers ----------------
function updateOverlayHighlight(fieldId) {
  const overlay = el.previewStage.querySelector(`[data-overlay-id="${fieldId}"]`);
  if (!overlay) return;
  const f = state.fields.find((x) => x.id === fieldId);
  const effective = getEffectiveReplacements();
  const modified =
    (f && effective[fieldId] !== undefined && effective[fieldId] !== f.text) ||
    Boolean(state.offsets[fieldId]) ||
    Boolean(state.fontOverrides[fieldId]);
  overlay.classList.toggle("modified", Boolean(modified));
}

function makeTextDraggable(overlayEl, item, pageInfo) {
  overlayEl.addEventListener("mousedown", (e) => {
    if (state.marqueeMode || e.button !== 0) return;
    e.preventDefault();
    const wrapper = overlayEl.parentElement;
    const rect = wrapper.getBoundingClientRect();
    const startX = e.clientX;
    const startY = e.clientY;
    const prevOff = state.offsets[item.id] || { dx: 0, dy: 0 };
    const preDragSnap = createSnapshot();
    const [x0, y0] = item.bbox;
    let moved = false;

    overlayEl.classList.add("dragging");

    function onMove(ev) {
      const dxPx = ev.clientX - startX;
      const dyPx = ev.clientY - startY;
      if (Math.abs(dxPx) > 3 || Math.abs(dyPx) > 3) moved = true;
      const newDx = prevOff.dx + dxPx * (pageInfo.width / rect.width);
      const newDy = prevOff.dy + dyPx * (pageInfo.height / rect.height);
      overlayEl.style.left = `${((x0 + newDx) / pageInfo.width) * 100}%`;
      overlayEl.style.top = `${((y0 + newDy) / pageInfo.height) * 100}%`;
    }

    function onUp(ev) {
      document.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseup", onUp);
      overlayEl.classList.remove("dragging");

      if (!moved) {
        focusField(item.id);
        return;
      }
      const dxPx = ev.clientX - startX;
      const dyPx = ev.clientY - startY;
      state.offsets[item.id] = {
        dx: Number((prevOff.dx + dxPx * (pageInfo.width / rect.width)).toFixed(2)),
        dy: Number((prevOff.dy + dyPx * (pageInfo.height / rect.height)).toFixed(2)),
      };
      pushHistorySnapshot(preDragSnap);
      overlayEl.classList.add("modified");
      setStatus(`Moved ${item.id} (Drag Mode active)`);
      schedulePreviewUpdate(false);
    }

    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
  });
}

function makeDetectedGraphicInteractive(overlayEl, handleEl, g, pageInfo) {
  overlayEl.addEventListener("mousedown", (e) => {
    if (state.marqueeMode || e.target === handleEl || e.button !== 0) return;
    e.preventDefault();
    state.selectedGraphic = { kind: "detected", id: g.id };
    updateGraphicActionBar();
    el.previewStage.querySelectorAll(".gfx-overlay, .sig-overlay").forEach((n) => n.classList.remove("selected"));
    overlayEl.classList.add("selected");

    const wrapper = overlayEl.parentElement;
    const rect = wrapper.getBoundingClientRect();
    const startX = e.clientX;
    const startY = e.clientY;
    const tr = state.graphicTransforms[g.id] || { dx: 0, dy: 0 };
    const preSnap = createSnapshot();
    const [x0, y0] = g.bbox;
    let moved = false;

    overlayEl.classList.add("dragging");

    function onMove(ev) {
      const dxPx = ev.clientX - startX;
      const dyPx = ev.clientY - startY;
      if (Math.abs(dxPx) > 3 || Math.abs(dyPx) > 3) moved = true;
      const newDx = (tr.dx || 0) + dxPx * (pageInfo.width / rect.width);
      const newDy = (tr.dy || 0) + dyPx * (pageInfo.height / rect.height);
      overlayEl.style.left = `${((x0 + newDx) / pageInfo.width) * 100}%`;
      overlayEl.style.top = `${((y0 + newDy) / pageInfo.height) * 100}%`;
    }

    function onUp(ev) {
      document.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseup", onUp);
      overlayEl.classList.remove("dragging");
      if (!moved) return;
      const dxPx = ev.clientX - startX;
      const dyPx = ev.clientY - startY;
      state.graphicTransforms[g.id] = {
        ...tr,
        dx: Number(((tr.dx || 0) + dxPx * (pageInfo.width / rect.width)).toFixed(2)),
        dy: Number(((tr.dy || 0) + dyPx * (pageInfo.height / rect.height)).toFixed(2)),
      };
      pushHistorySnapshot(preSnap);
      overlayEl.classList.add("modified");
      setStatus(`Moved graphic ${g.id} (Drag Mode active)`);
      schedulePreviewUpdate(false);
    }

    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
  });

  handleEl.addEventListener("mousedown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const wrapper = overlayEl.parentElement;
    const rect = wrapper.getBoundingClientRect();
    const startX = e.clientX;
    const startY = e.clientY;
    const tr = state.graphicTransforms[g.id] || { dx: 0, dy: 0 };
    const origW = tr.width || (g.bbox[2] - g.bbox[0]);
    const origH = tr.height || (g.bbox[3] - g.bbox[1]);
    const preSnap = createSnapshot();

    function onMove(ev) {
      const nw = Math.max(14, origW + (ev.clientX - startX) * (pageInfo.width / rect.width));
      const nh = Math.max(14, origH + (ev.clientY - startY) * (pageInfo.height / rect.height));
      overlayEl.style.width = `${(nw / pageInfo.width) * 100}%`;
      overlayEl.style.height = `${(nh / pageInfo.height) * 100}%`;
    }

    function onUp(ev) {
      document.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseup", onUp);
      const nw = Math.max(14, origW + (ev.clientX - startX) * (pageInfo.width / rect.width));
      const nh = Math.max(14, origH + (ev.clientY - startY) * (pageInfo.height / rect.height));
      state.graphicTransforms[g.id] = {
        ...tr,
        width: Number(nw.toFixed(2)),
        height: Number(nh.toFixed(2)),
      };
      pushHistorySnapshot(preSnap);
      overlayEl.classList.add("modified");
      schedulePreviewUpdate(false);
    }

    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
  });
}

function makeAddedTextDraggable(overlayEl, item, pageInfo) {
  overlayEl.addEventListener("mousedown", (e) => {
    if (state.marqueeMode || e.button !== 0) return;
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
      schedulePreviewUpdate(false);
    }

    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
  });
}

function makeSignatureInteractive(overlayEl, handleEl, sig, pageInfo) {
  overlayEl.addEventListener("mousedown", (e) => {
    if (state.marqueeMode || e.target === handleEl || e.button !== 0) return;
    e.preventDefault();
    state.selectedGraphic = { kind: "added", id: sig.id };
    updateGraphicActionBar();
    el.previewStage.querySelectorAll(".gfx-overlay, .sig-overlay").forEach((n) => n.classList.remove("selected"));
    overlayEl.classList.add("selected");

    const wrapper = overlayEl.parentElement;
    const rect = wrapper.getBoundingClientRect();
    const startX = e.clientX;
    const startY = e.clientY;
    const origX = sig.x;
    const origY = sig.y;
    const preSnap = createSnapshot();
    let moved = false;
    overlayEl.classList.add("dragging");

    function onMove(ev) {
      const dxPx = ev.clientX - startX;
      const dyPx = ev.clientY - startY;
      if (Math.abs(dxPx) > 2 || Math.abs(dyPx) > 2) moved = true;
      const nx = Math.max(0, origX + dxPx * (pageInfo.width / rect.width));
      const ny = Math.max(0, origY + dyPx * (pageInfo.height / rect.height));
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
      sig.x = Number(Math.max(0, origX + dxPx * (pageInfo.width / rect.width)).toFixed(1));
      sig.y = Number(Math.max(0, origY + dyPx * (pageInfo.height / rect.height)).toFixed(1));
      pushHistorySnapshot(preSnap);
      schedulePreviewUpdate(false);
    }

    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
  });

  handleEl.addEventListener("mousedown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const wrapper = overlayEl.parentElement;
    const rect = wrapper.getBoundingClientRect();
    const startX = e.clientX;
    const startY = e.clientY;
    const origW = sig.width;
    const origH = sig.height;
    const preSnap = createSnapshot();

    function onMove(ev) {
      const nw = Math.max(20, origW + (ev.clientX - startX) * (pageInfo.width / rect.width));
      const nh = Math.max(16, origH + (ev.clientY - startY) * (pageInfo.height / rect.height));
      overlayEl.style.width = `${(nw / pageInfo.width) * 100}%`;
      overlayEl.style.height = `${(nh / pageInfo.height) * 100}%`;
    }

    function onUp(ev) {
      document.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseup", onUp);
      sig.width = Number(Math.max(20, origW + (ev.clientX - startX) * (pageInfo.width / rect.width)).toFixed(1));
      sig.height = Number(Math.max(16, origH + (ev.clientY - startY) * (pageInfo.height / rect.height)).toFixed(1));
      pushHistorySnapshot(preSnap);
      renderAddedImages();
      schedulePreviewUpdate(false);
    }

    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
  });
}

function attachMarqueeHandler(wrapper, pageInfo) {
  wrapper.addEventListener("mousedown", (e) => {
    if (!state.marqueeMode || e.button !== 0) return;
    e.preventDefault();
    const rect = wrapper.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;

    const mbox = document.createElement("div");
    mbox.className = "marquee-box";
    mbox.style.left = `${sx}px`;
    mbox.style.top = `${sy}px`;
    wrapper.appendChild(mbox);

    let cx = sx;
    let cy = sy;

    function onMove(ev) {
      cx = Math.max(0, Math.min(rect.width, ev.clientX - rect.left));
      cy = Math.max(0, Math.min(rect.height, ev.clientY - rect.top));
      mbox.style.left = `${Math.min(sx, cx)}px`;
      mbox.style.top = `${Math.min(sy, cy)}px`;
      mbox.style.width = `${Math.abs(cx - sx)}px`;
      mbox.style.height = `${Math.abs(cy - sy)}px`;
    }

    async function onUp() {
      document.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseup", onUp);
      mbox.remove();

      const bx0 = (Math.min(sx, cx) / rect.width) * pageInfo.width;
      const by0 = (Math.min(sy, cy) / rect.height) * pageInfo.height;
      const bx1 = (Math.max(sx, cx) / rect.width) * pageInfo.width;
      const by1 = (Math.max(sy, cy) / rect.height) * pageInfo.height;

      state.marqueeMode = false;
      el.marqueeToolBtn.classList.remove("clay-btn-active");
      wrapper.classList.remove("marquee-active");

      if (bx1 - bx0 < 8 || by1 - by0 < 8) return;

      setLoading(true, "Capturing area...");
      try {
        const fd = new FormData();
        fd.append("session_id", state.sessionId);
        fd.append("page", String(pageInfo.page));
        fd.append("bbox_json", JSON.stringify([bx0, by0, bx1, by1]));
        fd.append("remove_bg", "false");
        const res = await fetch("/api/extract-graphic", { method: "POST", body: fd });
        const data = await res.json();
        if (!res.ok) return;

        const snap = createSnapshot();
        const newId = `cap_${Date.now()}`;
        const item = {
          id: newId,
          page: pageInfo.page,
          name: `Captured Area`,
          data_url: data.data_url,
          x: Number((bx0 + 16).toFixed(1)),
          y: Number((by0 + 16).toFixed(1)),
          width: Number((bx1 - bx0).toFixed(1)),
          height: Number((by1 - by0).toFixed(1)),
          remove_bg: false,
        };
        state.addedImages.push(item);
        state.clipboardGraphic = { ...item };
        state.selectedGraphic = { kind: "added", id: newId };
        pushHistorySnapshot(snap);
        updateGraphicActionBar();
        renderAddedImages();
        renderPreview();
        setStatus("Captured area - drag, resize, crop, or Ctrl+V to duplicate");
      } finally {
        setLoading(false);
      }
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
  updateGraphicActionBar();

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
    wrapper.className = `page-wrapper ${state.marqueeMode ? "marquee-active" : ""}`;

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

    attachMarqueeHandler(wrapper, p);

    const img = document.createElement("img");
    img.src = p.image_data_url;
    img.alt = `Page ${p.page + 1}`;
    wrapper.appendChild(img);

    if (!showCloned) {
      const pageGraphics = state.graphics.filter((g) => g.page === p.page && g.bbox);
      for (const g of pageGraphics) {
        const [x0, y0, x1, y1] = g.bbox;
        const tr = state.graphicTransforms[g.id] || {};
        const dx = tr.dx || 0;
        const dy = tr.dy || 0;
        const gw = tr.width || (x1 - x0);
        const gh = tr.height || (y1 - y0);
        const gov = document.createElement("div");
        gov.className = "gfx-overlay";
        if (tr.deleted) gov.classList.add("deleted-gfx");
        if (Math.abs(dx) >= 1 || Math.abs(dy) >= 1 || tr.width || tr.crop) gov.classList.add("modified");
        if (state.selectedGraphic?.kind === "detected" && state.selectedGraphic.id === g.id) gov.classList.add("selected");

        gov.style.left = `${((x0 + dx) / p.width) * 100}%`;
        gov.style.top = `${((y0 + dy) / p.height) * 100}%`;
        gov.style.width = `${(gw / p.width) * 100}%`;
        gov.style.height = `${(gh / p.height) * 100}%`;
        gov.title = `Graphic (${g.kind}) - click to select, drag to move, corner handle to resize`;

        const ghandle = document.createElement("div");
        ghandle.className = "sig-resize-handle";
        gov.appendChild(ghandle);

        makeDetectedGraphicInteractive(gov, ghandle, g, p);
        wrapper.appendChild(gov);
      }

      const pageFields = state.fields.filter((f) => f.page === p.page && f.bbox);
      for (const f of pageFields) {
        const [x0, y0, x1, y1] = f.bbox;
        const off = state.offsets[f.id] || { dx: 0, dy: 0 };
        const ov = document.createElement("div");
        ov.className = "bbox-overlay";
        ov.dataset.overlayId = f.id;
        if (
          (effective[f.id] !== undefined && effective[f.id] !== f.text) ||
          Math.abs(off.dx) >= 1 ||
          Math.abs(off.dy) >= 1 ||
          Boolean(state.fontOverrides[f.id])
        ) {
          ov.classList.add("modified");
        }
        ov.style.left = `${((x0 + off.dx) / p.width) * 100}%`;
        ov.style.top = `${((y0 + off.dy) / p.height) * 100}%`;
        ov.style.width = `${((x1 - x0) / p.width) * 100}%`;
        ov.style.height = `${((y1 - y0) / p.height) * 100}%`;
        ov.title = `${f.label_hint ? f.label_hint + ": " : ""}${f.text} (Click to edit / Drag to move)`;
        makeTextDraggable(ov, f, p);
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

      const pageSigs = state.addedImages.filter((s) => s.page === p.page);
      for (const sig of pageSigs) {
        const sov = document.createElement("div");
        sov.className = "sig-overlay";
        if (state.selectedGraphic?.kind === "added" && state.selectedGraphic.id === sig.id) sov.classList.add("selected");
        sov.style.left = `${(sig.x / p.width) * 100}%`;
        sov.style.top = `${(sig.y / p.height) * 100}%`;
        sov.style.width = `${(sig.width / p.width) * 100}%`;
        sov.style.height = `${(sig.height / p.height) * 100}%`;
        sov.title = `${sig.name} - click to select, drag to move, corner handle to resize`;

        const simg = document.createElement("img");
        simg.src = sig.data_url;
        simg.alt = sig.name;
        sov.appendChild(simg);

        const handle = document.createElement("div");
        handle.className = "sig-resize-handle";
        sov.appendChild(handle);

        makeSignatureInteractive(sov, handle, sig, p);
        wrapper.appendChild(sov);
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
    const inp = row.querySelector(".field-input");
    if (inp) {
      inp.focus();
      inp.select();
    }
  }
}

async function refreshClonedPreview(switchToCloned = false) {
  if (!state.sessionId || !supportsVisualPreview()) return;
  setStatus("Updating preview...");
  setLoading(true, "Rendering cloned preview...");
  try {
    const fd = new FormData();
    fd.append("session_id", state.sessionId);
    fd.append("replacements_json", JSON.stringify(getEffectiveReplacements()));
    fd.append("offsets_json", JSON.stringify(state.offsets));
    fd.append("graphic_transforms_json", JSON.stringify(state.graphicTransforms));
    fd.append("added_texts_json", JSON.stringify(state.addedTexts));
    fd.append("font_overrides_json", JSON.stringify(state.fontOverrides));
    fd.append("added_images_json", JSON.stringify(state.addedImages));

    const res = await fetch("/api/preview-cloned", { method: "POST", body: fd });
    if (!res.ok) {
      setStatus("Preview failed");
      return;
    }
    const data = await res.json();
    state.clonedPreviews = data.previews || [];
    if (switchToCloned) {
      state.activeTab = "cloned";
    }
    renderPreview();
    scheduleSaveWorkspace();
    setStatus(state.activeTab === "cloned" ? "Cloned preview updated" : "Edit & Drag Mode active");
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
    fd.append("graphic_transforms_json", JSON.stringify(state.graphicTransforms));
    fd.append("added_texts_json", JSON.stringify(state.addedTexts));
    fd.append("font_overrides_json", JSON.stringify(state.fontOverrides));
    fd.append("added_images_json", JSON.stringify(state.addedImages));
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

// Bulk resize & style handlers
function bulkDeltaSize(delta) {
  if (!state.selectedFieldIds.size) return;
  const snap = createSnapshot();
  for (const fid of state.selectedFieldIds) {
    const f = state.fields.find((x) => x.id === fid);
    if (!f) continue;
    const cur = state.fontOverrides[fid]?.font_size ?? f.font_size ?? 14;
    setFieldFontOverride(fid, { font_size: Math.max(6, Math.min(300, Math.round(cur + delta))) });
  }
  pushHistorySnapshot(snap);
  renderFields();
  schedulePreviewUpdate(false);
}

el.bulkMinusBtn.addEventListener("click", () => bulkDeltaSize(-2));
el.bulkPlusBtn.addEventListener("click", () => bulkDeltaSize(2));
el.bulkSyncSizeBtn.addEventListener("click", () => {
  if (!state.selectedFieldIds.size) return;
  const firstId = Array.from(state.selectedFieldIds)[0];
  const firstField = state.fields.find((x) => x.id === firstId);
  if (!firstField) return;
  const targetSize = Math.round(state.fontOverrides[firstId]?.font_size ?? firstField.font_size ?? 14);
  const snap = createSnapshot();
  for (const fid of state.selectedFieldIds) {
    setFieldFontOverride(fid, { font_size: targetSize });
  }
  pushHistorySnapshot(snap);
  renderFields();
  schedulePreviewUpdate(false);
});

el.bulkFontSelect.addEventListener("change", (e) => {
  const val = e.target.value;
  if (!val || !state.selectedFieldIds.size) return;
  const snap = createSnapshot();
  for (const fid of state.selectedFieldIds) {
    setFieldFontOverride(fid, { font_family: val });
  }
  e.target.value = "";
  pushHistorySnapshot(snap);
  renderFields();
  schedulePreviewUpdate(false);
});

el.bulkClearBtn.addEventListener("click", () => {
  state.selectedFieldIds.clear();
  updateBulkBar();
  renderFields();
});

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
    await runAutoMap(file, false);
  }
});

el.sigFileInput.addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (file) {
    await handleSignatureUpload(file);
    e.target.value = "";
  }
});

el.infoTextarea.addEventListener("input", () => scheduleAutoMap());

el.autoMapBtn.addEventListener("click", () => runAutoMap(null, false));
el.previewClonedBtn.addEventListener("click", async () => {
  if (el.infoTextarea.value.trim()) {
    await runAutoMap(null, true);
  } else {
    await refreshClonedPreview(true);
  }
});
el.generateBtn.addEventListener("click", () => generateAndDownload());

el.marqueeToolBtn.addEventListener("click", () => {
  state.marqueeMode = !state.marqueeMode;
  el.marqueeToolBtn.classList.toggle("clay-btn-active", state.marqueeMode);
  if (state.activeTab !== "original") state.activeTab = "original";
  renderPreview();
  setStatus(state.marqueeMode ? "Drag a rectangle over any area on the document to capture it" : "Edit & Drag Mode active");
});

el.copyGfxBtn.addEventListener("click", () => copySelectedGraphic());
el.pasteGraphicBtn.addEventListener("click", () => pasteCopiedGraphic());
el.cropGfxBtn.addEventListener("click", () => openCropModalForSelected());
el.toggleDeleteGfxBtn.addEventListener("click", () => toggleDeleteSelectedGraphic());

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
  state.fontOverrides = {};
  state.selectedFieldIds.clear();
  state.offsets = {};
  state.graphicTransforms = {};
  state.selectedGraphic = null;
  state.addedTexts = [];
  state.addedImages = [];
  state.clonedPreviews = [];
  state.activeTab = "original";
  el.infoTextarea.value = "";
  el.mapSummary.textContent = "";
  pushHistorySnapshot(prevSnap);
  updateBulkBar();
  updateGraphicActionBar();
  renderFields();
  renderAddedTexts();
  renderAddedImages();
  renderPreview();
  setStatus("Reset all fields and positions");
});

el.clearWorkspaceBtn.addEventListener("click", async () => {
  const oldId = state.sessionId;
  await clearSavedWorkspaceDB();
  if (oldId) {
    fetch(`/api/session/${encodeURIComponent(oldId)}`, { method: "DELETE" }).catch(() => {});
  }
  state.sessionId = null;
  state.filename = "";
  state.fields = [];
  state.graphics = [];
  state.autoReplacements = {};
  state.manualReplacements = {};
  state.fontOverrides = {};
  state.selectedFieldIds.clear();
  state.offsets = {};
  state.graphicTransforms = {};
  state.selectedGraphic = null;
  state.addedTexts = [];
  state.addedImages = [];
  state.originalPreviews = [];
  state.clonedPreviews = [];
  state.undoStack = [];
  state.redoStack = [];
  el.docFileLabel.textContent = "Drop PDF, DOCX, or Image here, or click to browse";
  el.infoTextarea.value = "";
  el.mapSummary.textContent = "";
  el.autoMapBtn.disabled = true;
  el.resetFieldsBtn.disabled = true;
  el.generateBtn.disabled = true;
  el.exportFormatSelect.disabled = true;
  el.addTextBtn.disabled = true;
  el.sigFileInput.disabled = true;
  el.previewClonedBtn.disabled = true;
  el.clearWorkspaceBtn.classList.add("hidden");
  updateUndoRedoButtons();
  updateBulkBar();
  updateGraphicActionBar();
  renderFields();
  renderAddedTexts();
  renderAddedImages();
  renderPreview();
  setStatus("Cleared saved workspace");
});

el.previewTabs.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const tab = btn.dataset.tab;
    state.activeTab = tab;
    scheduleSaveWorkspace();
    if (tab === "cloned" && supportsVisualPreview()) {
      await refreshClonedPreview(true);
    } else {
      renderPreview();
    }
  });
});

el.liveAutoToggle.addEventListener("change", () => scheduleSaveWorkspace());
el.exportFormatSelect.addEventListener("change", () => scheduleSaveWorkspace());

// Keyboard shortcuts: Ctrl+Z, Ctrl+Y, Ctrl+C, Ctrl+V, Delete (for selected graphic when not typing)
document.addEventListener("keydown", (e) => {
  const tag = (document.activeElement?.tagName || "").toLowerCase();
  const isTyping = tag === "input" || tag === "textarea" || tag === "select";
  const mod = e.ctrlKey || e.metaKey;

  if (mod) {
    const key = e.key.toLowerCase();
    if (key === "z" && !e.shiftKey) {
      if (state.undoStack.length > 0) {
        e.preventDefault();
        undo();
      }
      return;
    }
    if (key === "y" || (key === "z" && e.shiftKey)) {
      if (state.redoStack.length > 0) {
        e.preventDefault();
        redo();
      }
      return;
    }
    if (!isTyping && key === "c" && state.selectedGraphic) {
      e.preventDefault();
      copySelectedGraphic();
      return;
    }
    if (!isTyping && key === "v" && state.clipboardGraphic) {
      e.preventDefault();
      pasteCopiedGraphic();
      return;
    }
  } else if (!isTyping && (e.key === "Delete" || e.key === "Backspace") && state.selectedGraphic) {
    e.preventDefault();
    toggleDeleteSelectedGraphic();
  }
});

window.addEventListener("beforeunload", () => {
  if (state.sessionId) saveWorkspaceToDB();
});

restoreSavedWorkspace();
