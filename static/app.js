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
  originalPreviews: [],
  clonedPreviews: [],
  activeTab: "original",
  infoDebounceTimer: null,
  previewDebounceTimer: null,
};

const el = {
  statusBadge: document.getElementById("statusBadge"),
  demoGrid: document.getElementById("demoGrid"),
  docDropzone: document.getElementById("docDropzone"),
  docFileInput: document.getElementById("docFileInput"),
  docFileLabel: document.getElementById("docFileLabel"),
  infoFileInput: document.getElementById("infoFileInput"),
  infoTextarea: document.getElementById("infoTextarea"),
  autoMapBtn: document.getElementById("autoMapBtn"),
  mapSummary: document.getElementById("mapSummary"),
  fieldCount: document.getElementById("fieldCount"),
  fieldsList: document.getElementById("fieldsList"),
  resetFieldsBtn: document.getElementById("resetFieldsBtn"),
  liveAutoToggle: document.getElementById("liveAutoToggle"),
  previewClonedBtn: document.getElementById("previewClonedBtn"),
  generateBtn: document.getElementById("generateBtn"),
  previewTabs: document.getElementById("previewTabs"),
  previewStage: document.getElementById("previewStage"),
};

function setStatus(msg) {
  el.statusBadge.textContent = msg;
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

async function loadDemos() {
  const res = await fetch("/api/demos");
  const data = await res.json();
  el.demoGrid.innerHTML = "";
  for (const d of data.demos) {
    const card = document.createElement("div");
    card.className = "demo-item";
    card.innerHTML = `
      <div>
        <h3>${d.title}</h3>
        <p>${d.description}</p>
      </div>
      <div class="demo-actions">
        <button class="btn btn-primary btn-sm" data-demo-id="${d.id}">Load Demo</button>
        <a class="btn btn-ghost btn-sm" href="/api/demos/download/${encodeURIComponent(d.doc_file)}" download>Doc</a>
        <a class="btn btn-ghost btn-sm" href="/api/demos/download/${encodeURIComponent(d.info_file)}" download>Info</a>
      </div>
    `;
    card.querySelector("[data-demo-id]").addEventListener("click", () => activateDemo(d.id));
    el.demoGrid.appendChild(card);
  }
}

async function activateDemo(demoId) {
  setStatus("Loading demo...");
  const res = await fetch(`/api/demos/load/${demoId}`, { method: "POST" });
  if (!res.ok) {
    setStatus("Failed to load demo");
    return;
  }
  const data = await res.json();
  applyLoadedDocument(data);
  if (data.sample_info_text) {
    el.infoTextarea.value = data.sample_info_text;
    await runAutoMap();
  }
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
  state.originalPreviews = data.previews || [];
  state.clonedPreviews = [];
  state.activeTab = "original";

  el.docFileLabel.textContent = `Loaded: ${data.filename} (${state.ext.toUpperCase()})`;
  el.autoMapBtn.disabled = false;
  el.resetFieldsBtn.disabled = false;
  el.generateBtn.disabled = false;
  el.previewClonedBtn.disabled = !supportsVisualPreview();
  el.mapSummary.textContent = "";

  renderFields();
  renderPreview();
  setStatus(`Ready — ${state.fields.length} fields, ${state.graphics.length} graphics`);
}

async function uploadDocFile(file) {
  setStatus(`Parsing ${file.name}...`);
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
}

async function runAutoMap(infoFile = null, forcePreview = false) {
  if (!state.sessionId) return;

  const rawText = el.infoTextarea.value.trim();
  if (!rawText && !infoFile) {
    state.autoReplacements = {};
    el.mapSummary.textContent = "";
    renderFields();
    if (forcePreview || isLiveAutoEnabled()) schedulePreviewUpdate();
    return;
  }

  setStatus("Auto-mapping (Zero-AI)...");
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
    renderFields();
    if (forcePreview || isLiveAutoEnabled()) schedulePreviewUpdate();
    setStatus("Waiting for valid info");
    return;
  }

  state.autoReplacements = {};
  for (const prop of data.proposals) {
    state.autoReplacements[prop.field_id] = prop.new_text;
  }

  el.mapSummary.textContent = `Mapped ${data.mapped_count} of ${data.parsed_count} info entries automatically.`;
  renderFields();
  setStatus(`Mapped ${data.mapped_count} fields`);

  if (supportsVisualPreview() && (forcePreview || isLiveAutoEnabled())) {
    await refreshClonedPreview();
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
    const metaTag = f.entity_type !== "text" ? f.entity_type : (f.font_size ? `${f.font_size}pt` : "text");

    row.innerHTML = `
      <div class="field-meta">
        <span class="field-label">${escapeHtml(labelText)}</span>
        <span class="field-tag">${escapeHtml(metaTag)}</span>
      </div>
      <input class="field-input" type="text" value="${escapeAttr(currentVal)}" />
    `;

    const input = row.querySelector("input");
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

    el.fieldsList.appendChild(row);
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
      overlayEl.classList.add("modified");
      setStatus(`Moved ${item.id} — ${isLiveAutoEnabled() ? "updating preview..." : "click Update Preview"}`);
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
      el.previewStage.innerHTML = `<div class="empty-state">DOCX loaded (${escapeHtml(state.filename)}).<br/>Edit fields on the left and click <strong>Generate &amp; Download</strong> to get your exact cloned .docx with all logos &amp; styles preserved.</div>`;
    } else {
      el.previewStage.innerHTML = `<div class="empty-state">Document preview will appear here.</div>`;
    }
    return;
  }

  const effective = getEffectiveReplacements();
  el.previewStage.innerHTML = "";
  for (const p of previews) {
    const wrapper = document.createElement("div");
    wrapper.className = "page-wrapper";

    const img = document.createElement("img");
    img.src = p.image_data_url;
    img.alt = `Page ${p.page + 1}`;
    wrapper.appendChild(img);

    if (!showCloned) {
      // Draggable graphic overlays (logos, seals, signatures)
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
        gov.title = `Graphic (${g.kind}) — drag to move`;
        makeDraggable(gov, g, p, state.graphicOffsets, null);
        wrapper.appendChild(gov);
      }

      // Click-to-edit & draggable text overlays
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
  const fd = new FormData();
  fd.append("session_id", state.sessionId);
  fd.append("replacements_json", JSON.stringify(getEffectiveReplacements()));
  fd.append("offsets_json", JSON.stringify(state.offsets));
  fd.append("graphic_offsets_json", JSON.stringify(state.graphicOffsets));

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
}

async function generateAndDownload() {
  if (!state.sessionId) return;
  setStatus("Generating cloned document...");
  const fd = new FormData();
  fd.append("session_id", state.sessionId);
  fd.append("replacements_json", JSON.stringify(getEffectiveReplacements()));
  fd.append("offsets_json", JSON.stringify(state.offsets));
  fd.append("graphic_offsets_json", JSON.stringify(state.graphicOffsets));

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
  a.href = url;
  a.download = `${stem}_cloned.${state.ext}`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
  setStatus("Downloaded cloned document!");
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

el.resetFieldsBtn.addEventListener("click", () => {
  state.autoReplacements = {};
  state.manualReplacements = {};
  state.offsets = {};
  state.graphicOffsets = {};
  state.clonedPreviews = [];
  state.activeTab = "original";
  el.infoTextarea.value = "";
  el.mapSummary.textContent = "";
  renderFields();
  renderPreview();
  setStatus("Reset all fields & positions");
});

el.previewTabs.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.activeTab = btn.dataset.tab;
    renderPreview();
  });
});

loadDemos();
