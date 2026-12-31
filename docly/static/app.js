const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const content = $("#content");
const modalIds = ["loginModal", "uploadModal", "resourceModal", "documentModal"];
let authToken = localStorage.getItem("docly_token") || "";
let currentUser = null;
let mailboxesCache = [];
let documentsCache = [];
let resourceType = "";
let editingResource = null;
let otpStage = false;
let otpEmail = "";
let resendCountdownTimer = null;
let currentDocument = null;
let currentDocumentTab = "data";
let currentOutputView = "object";
let toastTimer = null;

const DEFAULT_INVOICE_FIELD_DEFINITIONS = [
  ["invoice_number", "The invoice number or identifier", "text"],
  ["invoice_date", "The date when the invoice was issued", "date"],
  ["due_date", "The payment due date", "date"],
  ["purchase_order_number", "Purchase order or PO number", "text"],
  ["place_of_supply", "Place or state of supply", "text"],
  ["supplier_name", "Legal or trading name of the supplier", "text"],
  ["supplier_proprietor", "Proprietor, owner or authorised person", "text"],
  ["supplier_gstin", "Supplier GSTIN or tax registration number", "text"],
  ["supplier_pan", "Supplier PAN or tax identification number", "text"],
  ["supplier_address", "Full supplier billing or registered address", "text"],
  ["supplier_state_code", "Supplier state code", "text"],
  ["supplier_state", "Supplier state or province", "text"],
  ["supplier_email", "Supplier contact email address", "email"],
  ["supplier_phone", "Supplier contact telephone number", "phone"],
  ["bill_to_name", "Customer or recipient name", "text"],
  ["bill_to_gstin", "Customer GSTIN or tax registration number", "text"],
  ["bill_to_address", "Customer billing address", "text"],
  ["ship_to_address", "Delivery or Ship To address", "text"],
  ["currency", "Currency code or symbol, such as INR or USD", "text"],
  ["subtotal", "Total before taxes and final charges", "number"],
  ["discount_amount", "Total discount shown on the invoice", "number"],
  ["taxable_amount", "Amount on which tax is calculated", "number"],
  ["cgst_amount", "Central GST amount", "number"],
  ["sgst_amount", "State GST amount", "number"],
  ["igst_amount", "Integrated GST amount", "number"],
  ["cess_amount", "Cess amount, if present", "number"],
  ["tax_amount", "Total tax amount when components are not separated", "number"],
  ["shipping_amount", "Shipping, freight or delivery charges", "number"],
  ["round_off", "Rounding adjustment", "number"],
  ["total_amount", "Final invoice total including taxes", "number"],
  ["amount_paid", "Amount already paid, if shown", "number"],
  ["amount_due", "Outstanding balance or amount due", "number"],
  ["payment_terms", "Payment terms or credit period", "text"],
  ["bank_account", "Supplier bank account number", "text"],
  ["bank_ifsc", "Supplier bank IFSC or routing code", "text"],
].map(([name, description, type]) => ({name, description, type}));

const escapeHtml = value => String(value ?? "").replace(/[&<>"']/g, char => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[char]));
const initials = value => (String(value || "U").trim().split(/\s+/).slice(0, 2).map(part => part[0]).join("").toUpperCase() || "U");
const humanSize = bytes => bytes < 1024 ? `${bytes} B` : bytes < 1024 * 1024 ? `${(bytes / 1024).toFixed(1)} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
const shortDate = value => { if (!value) return "—"; const date = new Date(value); return Number.isNaN(date.getTime()) ? "—" : date.toLocaleDateString(undefined, {month:"short", day:"numeric", year: date.getFullYear() !== new Date().getFullYear() ? "numeric" : undefined}); };
const longDate = value => { if (!value) return "—"; const date = new Date(value); return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString(); };
const statusClass = status => String(status || "Review").toLowerCase();
const fileKind = name => {
  const ext = String(name || "").split(".").pop().toLowerCase();
  if (["xlsx", "xls", "csv"].includes(ext)) return ["sheet", ext.toUpperCase()];
  if (["docx", "doc", "pptx", "ppt"].includes(ext)) return ["word", ext.toUpperCase()];
  if (["png", "jpg", "jpeg", "webp", "tif", "tiff", "bmp"].includes(ext)) return ["image", "IMG"];
  if (ext === "eml") return ["word", "EML"];
  return ["pdf", ext.toUpperCase() === "PDF" ? "PDF" : ext.slice(0, 4).toUpperCase()];
};

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (authToken) headers.set("Authorization", `Bearer ${authToken}`);
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  const response = await fetch(path, {...options, headers});
  if (response.status === 204) return null;
  const contentType = response.headers.get("content-type") || "";
  const body = contentType.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) {
    const detail = body && typeof body === "object" ? body.detail || body.message : body;
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return body;
}

async function downloadBlob(path, filename) {
  const headers = authToken ? {Authorization: `Bearer ${authToken}`} : {};
  const response = await fetch(path, {headers});
  if (!response.ok) {
    let detail = "Download failed";
    try { detail = (await response.json()).detail || detail; } catch {}
    throw new Error(detail);
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function showToast(message) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("show"), 3200);
}

function openModal(id) { $(`#${id}`).classList.add("open"); }
function closeModal(id) { $(`#${id}`).classList.remove("open"); }
function closeAllModals() { modalIds.forEach(closeModal); }

function setUserChrome() {
  if (!currentUser) return;
  const displayName = currentUser.name || currentUser.email || "Docly user";
  const email = currentUser.email || "";
  const userInitials = initials(displayName);
  $("#workspaceName").textContent = currentUser.workspace || "My workspace";
  $("#userName").textContent = displayName;
  $("#userEmail").textContent = email;
  $("#userAvatar").textContent = userInitials;
  $("#menuUserName").textContent = displayName;
  $("#menuUserEmail").textContent = email;
  $("#menuUserAvatar").textContent = userInitials;
  const isAdmin = Boolean(currentUser.is_admin);
  const adminNav = $("#adminUsersNav");
  const adminMenuItem = $("#adminUsersMenuItem");
  if (adminNav) adminNav.hidden = !isAdmin;
  if (adminMenuItem) adminMenuItem.hidden = !isAdmin;
}

function setSignedOutChrome() {
  $("#workspaceName").textContent = "My workspace";
  $("#userName").textContent = "Signed out";
  $("#userEmail").textContent = "Sign in to continue";
  $("#userAvatar").textContent = "U";
  $("#menuUserName").textContent = "Signed out";
  $("#menuUserEmail").textContent = "Sign in to continue";
  $("#menuUserAvatar").textContent = "U";
  if ($("#adminUsersNav")) $("#adminUsersNav").hidden = true;
  if ($("#adminUsersMenuItem")) $("#adminUsersMenuItem").hidden = true;
}

function closeUserMenu() {
  const panel = $("#userMenuPanel");
  const button = $("#userMenuButton");
  if (!panel || !button) return;
  panel.hidden = true;
  button.setAttribute("aria-expanded", "false");
}

function toggleUserMenu() {
  const panel = $("#userMenuPanel");
  const button = $("#userMenuButton");
  if (!panel || !button || !authToken || !currentUser) {
    openModal("loginModal");
    return;
  }
  const willOpen = panel.hidden;
  panel.hidden = !willOpen;
  button.setAttribute("aria-expanded", String(willOpen));
}

function logout() {
  // The session is a signed 24-hour JWT kept in this browser. Removing it
  // signs this browser out; user/workspace data remains in the project database file (data/docly.db).
  authToken = "";
  currentUser = null;
  localStorage.removeItem("docly_token");
  closeUserMenu();
  clearResendCountdown();
  resetOtpLogin(false);
  setSignedOutChrome();
  content.innerHTML = '<div class="loading-state">You are signed out. Sign in with your email to continue.</div>';
  openModal("loginModal");
  showToast("You have been signed out");
}

async function restoreSession() {
  if (!authToken) {
    resetOtpLogin(true);
    openModal("loginModal");
    return false;
  }
  try {
    currentUser = await api("/api/me");
    setUserChrome();
    closeModal("loginModal");
    return true;
  } catch {
    authToken = "";
    localStorage.removeItem("docly_token");
    currentUser = null;
    resetOtpLogin(true);
    openModal("loginModal");
    return false;
  }
}

function clearResendCountdown() {
  if (resendCountdownTimer) {
    clearInterval(resendCountdownTimer);
    resendCountdownTimer = null;
  }
}

function startResendCountdown(seconds = 60) {
  clearResendCountdown();
  const button = $("#resendOtp");
  let remaining = Math.max(1, Number(seconds) || 60);
  button.hidden = false;
  button.disabled = true;
  button.textContent = `Resend in ${remaining}s`;
  resendCountdownTimer = setInterval(() => {
    remaining -= 1;
    if (remaining <= 0) {
      clearResendCountdown();
      button.disabled = false;
      button.textContent = "Resend code";
      return;
    }
    button.textContent = `Resend in ${remaining}s`;
  }, 1000);
}

function resetOtpLogin(keepEmail = true) {
  otpStage = false;
  otpEmail = "";
  clearResendCountdown();
  $("#loginEmail").disabled = false;
  $("#otpField").hidden = true;
  $("#otpCode").required = false;
  $("#otpCode").value = "";
  $("#authSubmit").textContent = "Send verification code";
  $("#changeEmail").hidden = true;
  $("#resendOtp").hidden = true;
  $("#resendOtp").disabled = true;
  $("#authError").textContent = "";
  $("#loginTitle").textContent = "Sign in with email";
  $("#loginSubtitle").textContent = "Enter your email address and we’ll send you a one-time verification code.";
  if (!keepEmail) $("#loginEmail").value = "";
}

$("#loginForm").addEventListener("submit", async event => {
  event.preventDefault();
  const submit = $("#authSubmit");
  submit.disabled = true;
  $("#authError").textContent = "";
  try {
    if (!otpStage) {
      const email = $("#loginEmail").value.trim();
      const result = await api("/api/auth/otp/request", {
        method: "POST",
        body: JSON.stringify({email}),
      });
      otpEmail = email;
      otpStage = true;
      $("#loginEmail").disabled = true;
      $("#otpField").hidden = false;
      $("#otpCode").required = true;
      $("#otpCode").focus();
      $("#loginTitle").textContent = "Check your email";
      $("#loginSubtitle").textContent = "Enter the verification code to continue to Docly.";
      $("#otpInfo").textContent = `We sent a 6-digit code to ${otpEmail}. It expires in 10 minutes.`;
      submit.textContent = "Verify & sign in";
      $("#changeEmail").hidden = false;
      startResendCountdown(result.resend_after_seconds || 60);
      showToast("Verification code sent");
    } else {
      const result = await api("/api/auth/otp/verify", {
        method: "POST",
        body: JSON.stringify({email: otpEmail, code: $("#otpCode").value.trim()}),
      });
      authToken = result.token;
      currentUser = result.user;
      localStorage.setItem("docly_token", authToken);
      closeModal("loginModal");
      setUserChrome();
      clearResendCountdown();
      showToast(result.is_new_user ? "Your Docly workspace is ready" : "Signed in successfully");
      await render("dashboard");
    }
  } catch (error) {
    $("#authError").textContent = error.message;
  } finally {
    submit.disabled = false;
    submit.textContent = otpStage ? "Verify & sign in" : "Send verification code";
  }
});

$("#changeEmail").addEventListener("click", () => resetOtpLogin(true));

$("#resendOtp").addEventListener("click", async () => {
  const button = $("#resendOtp");
  button.disabled = true;
  $("#authError").textContent = "";
  try {
    const result = await api("/api/auth/otp/request", {
      method: "POST",
      body: JSON.stringify({email: otpEmail}),
    });
    $("#otpCode").value = "";
    $("#otpInfo").textContent = `A new code was sent to ${otpEmail}. The previous code is no longer valid.`;
    startResendCountdown(result.resend_after_seconds || 60);
    showToast("A new verification code was sent");
  } catch (error) {
    $("#authError").textContent = error.message;
    button.disabled = false;
    button.textContent = "Resend code";
  }
});

function documentRows(items) {
  if (!items.length) return `<tr><td colspan="7"><div class="empty-state"><div class="empty-icon">▤</div><h3>No documents yet</h3><p>Upload a PDF, image, spreadsheet or email to see extracted fields here.</p><button class="button button-primary" data-open-upload>Upload your first document</button></div></td></tr>`;
  return items.map(doc => {
    const [kind, label] = fileKind(doc.name);
    const confidence = Math.max(0, Math.min(100, Number(doc.confidence || 0)));
    return `<tr data-document-id="${escapeHtml(doc.id)}"><td><div class="file-icon ${kind}">${escapeHtml(label)}</div></td><td><div class="doc-name">${escapeHtml(doc.name)}</div><div class="muted" style="font-size:9px;margin-top:4px">${humanSize(doc.size_bytes || 0)}</div></td><td>${escapeHtml(doc.mailbox || "Unsorted")}</td><td><span class="status ${statusClass(doc.status)}">${escapeHtml(doc.status)}</span></td><td><div class="confidence"><div class="confidence-bar"><i style="width:${confidence}%"></i></div>${confidence.toFixed(0)}%</div></td><td class="muted">${shortDate(doc.uploaded)}</td><td><button class="more-button" data-open-document="${escapeHtml(doc.id)}" aria-label="Open document">•••</button></td></tr>`;
  }).join("");
}

function emptyPanel(title, description, actionLabel, actionAttr = "data-open-upload") {
  return `<div class="empty-state"><div class="empty-icon">✦</div><h3>${escapeHtml(title)}</h3><p>${escapeHtml(description)}</p><button class="button button-primary" ${actionAttr}>${escapeHtml(actionLabel)}</button></div>`;
}

async function refreshCounts() {
  try {
    const data = await api("/api/dashboard");
    $("#documentCount").textContent = data.stats.total;
  } catch {}
}

async function renderDashboard() {
  $("#pageTitle").textContent = "Overview";
  const [dashboard, docs, mailboxes] = await Promise.all([
    api("/api/dashboard"), api("/api/documents"), api("/api/mailboxes")
  ]);
  documentsCache = docs;
  mailboxesCache = mailboxes;
  $("#documentCount").textContent = dashboard.stats.total;
  const stats = dashboard.stats;
  const recent = dashboard.recent || [];
  const volume = dashboard.volume || [];
  const maxVolume = Math.max(1, ...volume.map(item => item.count));
  const bars = volume.length ? volume.map((item, index) => `<div class="volume-bar ${index === volume.length - 1 ? "today" : ""}" style="height:${Math.max(3, item.count / maxVolume * 100)}%" title="${escapeHtml(item.label)}: ${item.count}"></div>`).join("") : `<div class="subtle" style="font-size:10px;align-self:center">No uploads in this period</div>`;
  const labels = volume.map(item => `<span>${escapeHtml(item.label)}</span>`).join("");
  content.innerHTML = `
    <div class="page-head"><div><div class="eyebrow">YOUR DOCUMENT OPERATIONS</div><h1>Workspace overview</h1><p>Track incoming documents, extraction quality and items that need a human check.</p></div><div class="page-actions"><button class="button button-ghost" data-export="csv">↓ Export CSV</button><button class="button button-primary" data-open-upload>＋ Upload documents</button></div></div>
    <div class="stats-grid">
      <div class="stat-card"><div class="stat-top">Documents received<span class="stat-icon">▤</span></div><div class="stat-value">${stats.total}</div><div class="stat-foot">Across ${dashboard.mailboxes} mailbox${dashboard.mailboxes === 1 ? "" : "es"}</div></div>
      <div class="stat-card"><div class="stat-top">Successfully processed<span class="stat-icon" style="background:#eaf7f0;color:#19845d">✓</span></div><div class="stat-value">${stats.processed}</div><div class="stat-foot"><span class="up">${dashboard.success_rate}%</span> of all documents</div></div>
      <div class="stat-card"><div class="stat-top">Needs review<span class="stat-icon" style="background:#fff5e6;color:#aa741e">!</span></div><div class="stat-value">${stats.review}</div><div class="stat-foot"><span class="warn">Human check</span> recommended</div></div>
      <div class="stat-card"><div class="stat-top">Failed documents<span class="stat-icon" style="background:#fff0f1;color:#c94f57">×</span></div><div class="stat-value">${stats.failed}</div><div class="stat-foot">Average processing ${stats.processing_time ? `${stats.processing_time}s` : "—"}</div></div>
    </div>
    <div class="dashboard-grid">
      <div class="panel"><div class="panel-head"><div><h2>Recently received</h2><p>Your latest uploaded and parsed files</p></div><button class="text-link" data-go="documents">View all →</button></div><div class="table-wrap"><table class="table"><thead><tr><th>File</th><th>Mailbox</th><th>Status</th><th>Confidence</th><th>Uploaded</th></tr></thead><tbody>${recent.length ? recent.map(doc => {
        const [kind,label] = fileKind(doc.name); const confidence = Number(doc.confidence || 0);
        return `<tr data-document-id="${escapeHtml(doc.id)}"><td><div class="doc-name"><span class="file-icon ${kind}">${escapeHtml(label)}</span>${escapeHtml(doc.name)}</div></td><td>${escapeHtml(doc.mailbox)}</td><td><span class="status ${statusClass(doc.status)}">${escapeHtml(doc.status)}</span></td><td><div class="confidence"><div class="confidence-bar"><i style="width:${confidence}%"></i></div>${confidence.toFixed(0)}%</div></td><td class="muted">${shortDate(doc.uploaded)}</td></tr>`;
      }).join("") : `<tr><td colspan="5">${emptyPanel("Your inbox is empty", "Upload your first document to start extracting structured data.", "Upload a document")}</td></tr>`}</tbody></table></div></div>
      <div class="panel"><div class="panel-head"><div><h2>Document activity</h2><p>Uploads over the last seven days</p></div><span class="muted-badge">7 days</span></div><div class="volume-box"><div class="volume-bars">${bars}</div><div class="volume-labels">${labels || ""}</div></div><div class="activity-panel"><div class="activity-item"><i class="activity-dot"></i><div><strong>${stats.review} item${stats.review === 1 ? "" : "s"} in review</strong><span>Check values with low extraction confidence</span></div></div><div class="activity-item"><i class="activity-dot" style="background:#1fa576"></i><div><strong>${mailboxes.length} active mailbox${mailboxes.length === 1 ? "" : "es"}</strong><span>Each mailbox can use its own field schema</span></div></div></div></div>
    </div>
    <div class="panel" style="margin-top:15px"><div class="panel-head"><div><h2>Quick start</h2><p>Set up your document parsing pipeline</p></div></div><div style="padding:17px;display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:15px"><div><div class="eyebrow">01 · INTAKE</div><strong style="font-size:11px">Create a mailbox</strong><p class="section-caption">Define a field schema for invoices, orders, forms or any recurring document.</p><button class="text-link" data-create="Mailbox">Create mailbox →</button></div><div><div class="eyebrow">02 · EXTRACTION</div><strong style="font-size:11px">Connect an AI model</strong><p class="section-caption">Use a local Ollama model or connect a Gemini API key in settings.</p><button class="text-link" data-go="settings">Configure provider →</button></div><div><div class="eyebrow">03 · EXPORT</div><strong style="font-size:11px">Review and export data</strong><p class="section-caption">Correct extracted fields, then download CSV, JSON or Excel workbooks.</p><button class="text-link" data-go="documents">Open documents →</button></div></div></div>
  `;
}

async function loadDocuments() {
  const docs = await api("/api/documents");
  documentsCache = docs;
  return docs;
}

async function renderDocuments() {
  $("#pageTitle").textContent = "Documents";
  const [docs, mailboxes] = await Promise.all([loadDocuments(), api("/api/mailboxes")]);
  mailboxesCache = mailboxes;
  content.innerHTML = `
    <div class="page-head"><div><div class="eyebrow">DOCUMENT LIBRARY</div><h1>All documents</h1><p>Inspect extracted fields, resolve low-confidence values and export clean records.</p></div><div class="page-actions"><button class="button button-ghost" data-export="xlsx">↓ Excel</button><button class="button button-primary" data-open-upload>＋ Upload documents</button></div></div>
    <div class="toolbar"><div class="toolbar-left"><div class="search-box"><svg viewBox="0 0 24 24"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m15.5 15.5 5 5"/></svg><input id="documentSearch" placeholder="Search by file name…" autocomplete="off"></div><select class="select-control" id="statusFilter"><option value="">All statuses</option><option>Processed</option><option>Review</option><option>Failed</option></select><select class="select-control" id="mailboxFilter"><option value="">All mailboxes</option>${mailboxes.map(m => `<option value="${escapeHtml(m.id)}">${escapeHtml(m.name)}</option>`).join("")}</select></div><div class="toolbar-right"><button class="button button-ghost" data-export="csv">Export CSV</button><span class="muted-badge">${docs.length} documents</span></div></div>
    <div class="panel"><div class="table-wrap"><table class="table"><thead><tr><th>File</th><th>Mailbox</th><th>Status</th><th>Confidence</th><th>Uploaded</th><th>Engine</th></tr></thead><tbody id="documentRows">${documentRows(docs)}</tbody></table></div></div>
  `;
  const applyFilters = () => {
    const q = $("#documentSearch").value.trim().toLowerCase();
    const status = $("#statusFilter").value;
    const mailboxId = $("#mailboxFilter").value;
    const filtered = documentsCache.filter(doc => (!q || doc.name.toLowerCase().includes(q)) && (!status || doc.status === status) && (!mailboxId || doc.mailbox_id === mailboxId));
    $("#documentRows").innerHTML = documentRows(filtered);
  };
  $("#documentSearch").addEventListener("input", applyFilters);
  $("#statusFilter").addEventListener("change", applyFilters);
  $("#mailboxFilter").addEventListener("change", applyFilters);
}

async function renderMailboxes() {
  $("#pageTitle").textContent = "Mailboxes";
  mailboxesCache = await api("/api/mailboxes");
  content.innerHTML = `
    <div class="page-head"><div><div class="eyebrow">DOCUMENT INTAKE</div><h1>Mailboxes</h1><p>A mailbox is a dedicated parsing workflow with its own fields, instructions and extraction mode.</p></div><button class="button button-primary" data-create="Mailbox">＋ Create mailbox</button></div>
    ${mailboxesCache.length ? `<div class="mailbox-grid">${mailboxesCache.map(m => `<article class="mailbox-card"><div class="card-top"><div class="card-icon">${escapeHtml(initials(m.name))}</div><button class="more-button" data-edit-mailbox="${escapeHtml(m.id)}" aria-label="Edit mailbox">•••</button></div><h3>${escapeHtml(m.name)}</h3><p>${escapeHtml(m.description || "No description added.")}</p><div class="mailbox-fields">${(m.fields || []).slice(0,6).map(f => `<span class="field-chip">${escapeHtml(f)}</span>`).join("")}${(m.fields || []).length > 6 ? `<span class="field-chip">+${m.fields.length - 6}</span>` : ""}</div><div class="card-bottom"><span>${escapeHtml(m.engine_mode)} extraction</span><strong>${m.documents} docs</strong></div><div class="card-bottom" style="border:0;padding-top:8px"><span>${m.fields.length} output fields</span><button class="text-link" data-delete-mailbox="${escapeHtml(m.id)}">Delete</button></div></article>`).join("")}</div>` : emptyPanel("No mailboxes created", "Create a mailbox to define the fields and instructions for a document type.", "Create mailbox", 'data-create="Mailbox"')}
  `;
}

async function renderTemplates() {
  $("#pageTitle").textContent = "Templates";
  const templates = await api("/api/templates");
  content.innerHTML = `
    <div class="page-head"><div><div class="eyebrow">REUSABLE EXTRACTION SCHEMAS</div><h1>Templates</h1><p>Save field lists and extraction instructions to reuse across mailbox configurations.</p></div><button class="button button-primary" data-create="Template">＋ Create template</button></div>
    ${templates.length ? `<div class="template-grid">${templates.map(t => `<article class="template-card"><div class="card-top"><div class="card-icon">▤</div><button class="more-button" data-delete-template="${escapeHtml(t.id)}" title="Delete template">•••</button></div><h3>${escapeHtml(t.name)}</h3><p>${escapeHtml(t.description || "Reusable extraction schema")}</p><div class="mailbox-fields">${(t.fields || []).slice(0,7).map(field => `<span class="field-chip">${escapeHtml(field)}</span>`).join("")}</div><div class="template-preview"><div class="preview-line"></div><div class="preview-line short"></div><div class="preview-fields"><i></i><i></i><i></i><i></i></div></div><div class="card-bottom"><span>${t.fields.length} fields</span><span>Reusable schema</span></div></article>`).join("")}</div>` : emptyPanel("No templates yet", "Create a reusable field schema and attach it to a mailbox by copying its fields and instructions.", "Create template", 'data-create="Template"')}
  `;
}

async function renderWorkflows() {
  $("#pageTitle").textContent = "Workflows";
  const workflows = await api("/api/workflows");
  content.innerHTML = `
    <div class="page-head"><div><div class="eyebrow">AUTOMATION RULES</div><h1>Workflows</h1><p>Organise operational rules for your parsing process. Workflow execution hooks are an extension point for custom integrations.</p></div><button class="button button-primary" data-create="Workflow">＋ Create workflow</button></div>
    ${workflows.length ? `<div class="workflow-grid">${workflows.map(w => `<article class="workflow-card"><div class="card-top"><div class="card-icon">⌘</div><button class="toggle-switch ${w.enabled ? "on" : ""}" data-toggle-workflow="${escapeHtml(w.id)}" data-enabled="${w.enabled}" aria-label="Toggle workflow"><i></i></button></div><h3>${escapeHtml(w.name)}</h3><p>${escapeHtml(w.description || "No workflow description.")}</p><div class="workflow-flow"><div class="flow-node">DOCUMENT</div><div class="flow-line"></div><div class="flow-node">RULE</div></div><div class="card-bottom"><span class="workflow-state ${w.enabled ? "enabled" : ""}"><i></i>${w.enabled ? "Enabled" : "Paused"}</span><span>Created rule</span></div></article>`).join("")}</div>` : emptyPanel("No workflows yet", "Create a named workflow rule for the document processes your team wants to standardise.", "Create workflow", 'data-create="Workflow"')}
    <div class="callout" style="margin-top:16px">Workflows currently store and manage enabled/paused rules. Custom rule execution, webhook delivery retries and third-party destinations are not yet implemented in this project.</div>
  `;
}

async function renderSettings() {
  $("#pageTitle").textContent = "Settings";
  const setting = await api("/api/settings/ai");
  content.innerHTML = `
    <div class="page-head"><div><div class="eyebrow">MODEL CONNECTION</div><h1>Settings</h1><p>Choose how Docly reads documents. Model credentials are stored encrypted in your workspace database.</p></div></div>
    <div class="settings-layout">
      <section class="settings-card"><h2>AI extraction provider</h2><p>Use a local model for local processing, or connect Gemini through its API.</p>
        <div class="provider-options">
          <label class="provider-option ${setting.provider === "ollama" ? "active" : ""}"><input type="radio" name="provider" value="ollama" ${setting.provider === "ollama" ? "checked" : ""}><div><strong>Ollama · Local</strong><small>Runs on your computer or local server. No per-token API bill from Ollama.</small></div></label>
          <label class="provider-option ${setting.provider === "gemini" ? "active" : ""}"><input type="radio" name="provider" value="gemini" ${setting.provider === "gemini" ? "checked" : ""}><div><strong>Google Gemini API</strong><small>Hosted multimodal models. Requires an API key and is subject to Google's quotas and pricing.</small></div></label>
          <label class="provider-option ${setting.provider === "none" ? "active" : ""}"><input type="radio" name="provider" value="none" ${setting.provider === "none" ? "checked" : ""}><div><strong>Text extraction only</strong><small>Use local file text extraction and basic patterns; output will be marked for review.</small></div></label>
        </div>
        <div class="connection-card"><strong>Privacy and runtime</strong><p>With Ollama, document text and page images are sent to the Ollama endpoint you configure. Gemini sends document content to Google's API. Check your organisation's privacy and data-retention requirements before using hosted services.</p></div>
      </section>
      <section class="settings-card"><h2>Provider configuration</h2><p>Configure your selected model and test connectivity before uploading documents.</p>
        <form id="aiSettingsForm" class="form-stack">
          <div class="inline-field"><label class="field-label">Model name<input id="aiModel" value="${escapeHtml(setting.model)}" required></label><label class="field-label" id="baseUrlField">Ollama base URL<input id="aiBaseUrl" value="${escapeHtml(setting.base_url)}" placeholder="http://localhost:11434"></label></div>
          <label class="field-label" id="apiKeyField">Gemini API key<input type="password" id="aiApiKey" autocomplete="new-password" placeholder="${setting.key_configured ? "Saved key — leave blank to keep it" : "Paste your Gemini API key"}"></label>
          <div class="form-hint" id="providerHint">For local Ollama, install Ollama, pull a model and ensure the API is reachable from the Docly backend.</div>
          <div class="modal-actions" style="justify-content:flex-start;margin-top:2px"><button type="submit" class="button button-primary" id="saveAI">Save settings</button><button type="button" class="button button-ghost" id="testAI">Test connection</button><button type="button" class="button button-ghost" id="loadModels">List local models</button></div>
        </form>
        <div class="connection-status" id="aiStatus">${setting.provider === "gemini" ? (setting.key_configured ? "Gemini API key is saved." : "No Gemini API key saved yet.") : setting.provider === "ollama" ? "Ollama provider selected. Test the connection to verify the server and model." : "AI extraction is disabled."}</div>
        <div class="callout" id="modelHelp"><strong>Recommended for CPU-only PCs (16 GB RAM)</strong><br>Text extraction: <code>ollama pull qwen2.5:1.5b</code><br>Use <strong>Auto</strong> or <strong>Text</strong> mailbox mode. Scanned PDFs and images use local Tesseract OCR before text extraction. Vision models are significantly slower on CPU.<br><button type="button" class="button button-ghost" id="useCpuModel" style="margin-top:10px">Use recommended qwen2.5:1.5b</button></div>
      </section>
    </div>
    <div class="settings-card" style="margin-top:15px"><h2>Supported input formats</h2><p>PDF, PNG/JPEG/WEBP/TIFF/BMP, DOCX, XLSX, CSV, TXT, Markdown, EML, HTML, XML, PPTX and RTF. Each file is limited to 20 MB. Email attachments are not automatically unpacked from EML files.</p><p class="section-caption">Scanned PDFs and image files need Tesseract OCR for text extraction. Vision mode can send page images to a vision-capable Ollama or Gemini model. The app stores its normal database in the project folder at data/docly.db (SQLite). PostgreSQL is only used for an optional one-time import from older Docly versions.</p></div>
  `;
  const syncProviderFields = () => {
    const provider = $("input[name='provider']:checked").value;
    const modelInput = $("#aiModel");
    if (provider === "gemini" && ["qwen3:8b", "qwen3:4b", "qwen2.5:1.5b"].includes(modelInput.value.trim())) modelInput.value = "gemini-3.8-flash";
    if (provider === "ollama" && modelInput.value.trim() === "gemini-3.8-flash") modelInput.value = "qwen2.5:1.5b";
    $$(".provider-option").forEach(label => label.classList.toggle("active", label.querySelector("input").checked));
    $("#baseUrlField").hidden = provider !== "ollama";
    $("#apiKeyField").hidden = provider !== "gemini";
    $("#loadModels").hidden = provider !== "ollama";
    $("#providerHint").textContent = provider === "ollama" ? "For Docker, use http://host.docker.internal:11434 (the Compose file adds the host gateway). For local Python, use http://localhost:11434." : provider === "gemini" ? "Create an API key in Google AI Studio. Model availability, free quotas and billing depend on your Google account and region." : "Only native file text extraction and simple field patterns will run. Parsed documents will be marked for human review.";
    $("#modelHelp").hidden = provider !== "ollama";
  };
  $$('input[name="provider"]').forEach(input => input.addEventListener("change", syncProviderFields));
  syncProviderFields();
  $("#useCpuModel").addEventListener("click", () => {
    $("#aiModel").value = "qwen2.5:1.5b";
    $("#aiStatus").className = "connection-status";
    $("#aiStatus").textContent = "qwen2.5:1.5b selected. Click Save settings, then Test connection.";
  });
  $("#aiSettingsForm").addEventListener("submit", async event => {
    event.preventDefault();
    const provider = $("input[name='provider']:checked").value;
    const saveButton = $("#saveAI");
    saveButton.disabled = true;
    try {
      const saved = await api("/api/settings/ai", {method:"PUT", body:JSON.stringify({provider, model:$("#aiModel").value.trim(), base_url:$("#aiBaseUrl").value.trim() || "http://localhost:11434", api_key:$("#aiApiKey").value || null})});
      $("#aiApiKey").value = "";
      $("#aiApiKey").placeholder = saved.key_configured ? "Saved key — leave blank to keep it" : "Paste your Gemini API key";
      $("#aiStatus").className = "connection-status success";
      $("#aiStatus").textContent = "Settings saved. Test the connection to verify the provider.";
      showToast("AI settings saved");
    } catch (error) {
      $("#aiStatus").className = "connection-status error";
      $("#aiStatus").textContent = error.message;
    } finally { saveButton.disabled = false; }
  });
  $("#testAI").addEventListener("click", async () => {
    const status = $("#aiStatus");
    status.className = "connection-status";
    status.textContent = "Testing connection…";
    try {
      const result = await api("/api/settings/ai/test", {method:"POST"});
      status.className = result.model_available === false ? "connection-status" : "connection-status success";
      status.textContent = result.message + (result.available_models?.length ? ` Installed models: ${result.available_models.join(", ")}` : "");
    } catch (error) {
      status.className = "connection-status error";
      status.textContent = error.message;
    }
  });
  $("#loadModels").addEventListener("click", async () => {
    const status = $("#aiStatus");
    status.className = "connection-status";
    status.textContent = "Checking installed models…";
    try {
      const result = await api("/api/settings/ai/models");
      status.className = "connection-status";
      status.textContent = result.models.length ? `Installed models: ${result.models.join(", ")}` : "Ollama responded, but no models are installed. Run ollama pull qwen2.5:1.5b.";
    } catch (error) {
      status.className = "connection-status error";
      status.textContent = error.message;
    }
  });
}

async function renderUsers() {
  $("#pageTitle").textContent = "Users";
  if (!currentUser?.is_admin) {
    content.innerHTML = `<div class="panel">${emptyPanel("Administrator access required", "Only email addresses configured in ADMIN_EMAILS can view registered accounts.", "Return to overview", 'data-go="dashboard"')}</div>`;
    return;
  }
  const payload = await api("/api/admin/users");
  const users = payload.users || [];
  const totalDocuments = users.reduce((sum, user) => sum + Number(user.documents || 0), 0);
  const rows = users.map(user => `
    <tr data-admin-user-row>
      <td><div class="user-list-name"><span class="avatar">${escapeHtml(initials(user.name || user.email))}</span><div><strong>${escapeHtml(user.name || "Docly user")}</strong><small>${escapeHtml(user.workspace || "My workspace")}</small></div></div></td>
      <td>${escapeHtml(user.email)}</td>
      <td><span class="role-pill ${user.is_admin ? "admin" : "member"}">${user.is_admin ? "Admin" : "User"}</span></td>
      <td>${escapeHtml(longDate(user.created_at))}</td>
      <td>${user.last_login_at ? escapeHtml(longDate(user.last_login_at)) : '<span class="muted">Not recorded</span>'}</td>
      <td>${Number(user.documents || 0)}</td>
    </tr>`).join("");
  content.innerHTML = `
    <div class="page-head"><div><div class="eyebrow">ADMINISTRATION</div><h1>Users &amp; access</h1><p>See who has registered, when they joined and their most recent verified email sign-in.</p></div><div class="page-actions"><button class="button button-ghost" type="button" data-user-refresh>↻ Refresh</button></div></div>
    <div class="stats-grid users-stats">
      <div class="stat-card"><div class="stat-top">Registered users<span class="stat-icon">♙</span></div><div class="stat-value">${payload.total || 0}</div><div class="stat-foot">Verified email accounts</div></div>
      <div class="stat-card"><div class="stat-top">Documents uploaded<span class="stat-icon">▤</span></div><div class="stat-value">${totalDocuments}</div><div class="stat-foot">Across all accounts</div></div>
    </div>
    <div class="toolbar"><div class="toolbar-left"><div class="search-box"><svg viewBox="0 0 24 24"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m15.5 15.5 5 5"/></svg><input id="adminUserSearch" placeholder="Search name or email…" autocomplete="off"></div></div><div class="toolbar-right"><span class="muted-badge">${payload.total || 0} accounts</span></div></div>
    <div class="panel"><div class="table-wrap"><table class="table admin-users-table"><thead><tr><th>User</th><th>Email</th><th>Access</th><th>Registered</th><th>Last sign-in</th><th>Documents</th></tr></thead><tbody id="adminUsersRows">${rows || '<tr><td colspan="6"><div class="empty-state"><div class="empty-icon">♙</div><h3>No accounts yet</h3><p>Users appear here after they verify their email address.</p></div></td></tr>'}</tbody></table></div></div>
    <div class="storage-note"><span>Local database</span><code>data/docly.db</code><span>stored in your Docly project folder</span></div>`;
  $("#adminUserCount").textContent = String(payload.total || 0);
  $("#adminUserSearch").addEventListener("input", event => {
    const q = event.target.value.trim().toLowerCase();
    $$('[data-admin-user-row]').forEach(row => { row.hidden = !row.textContent.toLowerCase().includes(q); });
  });
}

async function render(view) {
  const route = view || "dashboard";
  $$(".nav-item[data-view]").forEach(item => item.classList.toggle("active", item.dataset.view === route));
  $("#sidebar").classList.remove("open");
  content.innerHTML = `<div class="loading-state">Loading ${escapeHtml(route)}…</div>`;
  try {
    const routes = {dashboard:renderDashboard, documents:renderDocuments, mailboxes:renderMailboxes, templates:renderTemplates, workflows:renderWorkflows, settings:renderSettings, users:renderUsers};
    await (routes[route] || renderDashboard)();
  } catch (error) {
    content.innerHTML = `<div class="panel">${emptyPanel("Could not load this page", error.message, "Reload page", 'data-reload')}</div>`;
  }
}

$$(".nav-item[data-view]").forEach(item => item.addEventListener("click", () => render(item.dataset.view)));
$("#mobileMenu").addEventListener("click", () => $("#sidebar").classList.toggle("open"));
$("#uploadButton").addEventListener("click", openUploadModal);

async function openUploadModal() {
  try {
    mailboxesCache = await api("/api/mailboxes");
    $("#uploadMailbox").innerHTML = `<option value="">Unsorted documents</option>${mailboxesCache.map(m => `<option value="${escapeHtml(m.id)}">${escapeHtml(m.name)}</option>`).join("")}`;
  } catch (error) { showToast(error.message); return; }
  $("#fileInput").value = "";
  $("#selectedFiles").textContent = "No files selected";
  $("#confirmUpload").disabled = true;
  openModal("uploadModal");
}

$("#fileInput").addEventListener("change", () => {
  const files = [...$("#fileInput").files];
  $("#selectedFiles").textContent = files.length ? files.map(file => `${file.name} (${humanSize(file.size)})`).join(" · ") : "No files selected";
  $("#confirmUpload").disabled = !files.length;
});
const dropzone = $("#dropzone");
["dragenter", "dragover"].forEach(name => dropzone.addEventListener(name, event => {event.preventDefault(); dropzone.classList.add("dragover");}));
["dragleave", "drop"].forEach(name => dropzone.addEventListener(name, event => {event.preventDefault(); dropzone.classList.remove("dragover");}));
dropzone.addEventListener("drop", event => {
  const files = event.dataTransfer?.files;
  if (!files?.length) return;
  const input = $("#fileInput");
  try { input.files = files; } catch {}
  $("#selectedFiles").textContent = [...files].map(file => `${file.name} (${humanSize(file.size)})`).join(" · ");
  $("#confirmUpload").disabled = false;
});

$("#confirmUpload").addEventListener("click", async () => {
  const files = [...$("#fileInput").files];
  if (!files.length) return;
  const button = $("#confirmUpload");
  button.disabled = true;
  button.textContent = "Uploading and extracting…";
  const form = new FormData();
  files.forEach(file => form.append("files", file));
  form.append("mailbox_id", $("#uploadMailbox").value);
  try {
    const result = await api("/api/documents/upload", {method:"POST", body:form});
    closeModal("uploadModal");
    const processed = result.filter(item => item.status === "Processed").length;
    const review = result.filter(item => item.status === "Review").length;
    showToast(`${result.length} uploaded · ${processed} processed · ${review} to review`);
    await refreshCounts();
    await render("documents");
  } catch (error) {
    showToast(error.message);
  } finally {
    button.disabled = false;
    button.textContent = "Upload and extract";
  }
});

function openResourceModal(type, existing = null) {
  resourceType = type;
  editingResource = existing;
  const edit = Boolean(existing);
  const config = {
    Mailbox: {kicker:"DOCUMENT INTAKE", title:edit ? "Edit mailbox" : "Create mailbox", desc:"Choose the fields and instructions every document in this mailbox should use.", submit:edit ? "Save changes" : "Create mailbox"},
    Template: {kicker:"REUSABLE SCHEMA", title:"Create template", desc:"Define a reusable field schema and extraction guidance.", submit:"Create template"},
    Workflow: {kicker:"AUTOMATION", title:"Create workflow", desc:"Create a named workflow rule for your operational process.", submit:"Create workflow"},
  }[type];
  $("#resourceKicker").textContent = config.kicker;
  $("#resourceTitle").textContent = config.title;
  $("#resourceDescription").textContent = config.desc;
  $("#resourceSubmit").textContent = config.submit;
  const data = existing || {};
  let fields = `<label class="field-label">Name<input name="name" required minlength="2" maxlength="120" value="${escapeHtml(data.name || "")}" placeholder="${type === "Mailbox" ? "Supplier invoices" : type === "Template" ? "Invoice schema" : "Invoice approval"}"></label>`;
  fields += `<label class="field-label">Description<textarea name="description" maxlength="1000" placeholder="What is this for?">${escapeHtml(data.description || "")}</textarea></label>`;
  if (type === "Mailbox" || type === "Template") {
    let definitions = data.field_definitions?.length ? data.field_definitions : (data.fields || []).map(name => ({name:String(name), description:"", type:"text"}));
    if (!edit && !definitions.length) definitions = structuredClone(DEFAULT_INVOICE_FIELD_DEFINITIONS);
    fields += `<section class="schema-builder"><div class="schema-builder-head"><div><strong>Fields to extract</strong><small>Define the output keys, descriptions and data types.</small></div><span class="muted-badge" id="schemaFieldCount">${definitions.length} fields</span></div><div id="schemaFieldRows">${renderSchemaFieldRows(definitions)}</div><div class="schema-builder-actions"><button type="button" class="button button-ghost button-small" data-add-schema-field>＋ Add field</button><button type="button" class="text-link" data-reset-schema-fields>Load invoice fields</button></div></section>`;
    fields += `<label class="field-label">Extraction instructions<textarea name="instructions" placeholder="Find the invoice number near the heading. Do not infer missing tax values.">${escapeHtml(data.instructions || "")}</textarea></label>`;
  }
  if (type === "Mailbox") {
    fields += `<label class="field-label">Extraction mode<select name="engine_mode"><option value="auto" ${(!data.engine_mode || data.engine_mode === "auto") ? "selected" : ""}>Automatic — choose based on the document</option><option value="text" ${data.engine_mode === "text" ? "selected" : ""}>Text — use extracted text/OCR</option><option value="vision" ${data.engine_mode === "vision" ? "selected" : ""}>Vision — send page images to a vision model</option></select></label>`;
  }
  $("#resourceFields").innerHTML = fields;
  openModal("resourceModal");
}

function parseFields(value) { return String(value || "").split(/[\n,;]+/).map(field => field.trim()).filter(Boolean).slice(0, 50); }

function renderSchemaFieldRows(definitions) {
  const rows = (definitions || []).slice(0, 50);
  return rows.map((field, index) => `
    <div class="schema-field-row" data-schema-row>
      <div class="schema-field-order"><span aria-hidden="true">⠿</span><div><button type="button" title="Move up" data-schema-up="${index}">↑</button><button type="button" title="Move down" data-schema-down="${index}">↓</button></div></div>
      <div class="schema-field-main">
        <div class="schema-field-top"><input data-schema-name maxlength="100" value="${escapeHtml(field.name || "")}" placeholder="field_name"><select data-schema-type aria-label="Field type">${["text","date","number","currency","email","phone","boolean"].map(type => `<option value="${type}" ${field.type === type ? "selected" : ""}>${type}</option>`).join("")}</select></div>
        <input data-schema-description maxlength="240" value="${escapeHtml(field.description || "")}" placeholder="Describe what this field contains">
      </div>
      <button type="button" class="schema-delete" data-schema-delete="${index}" title="Remove field" aria-label="Remove field">×</button>
    </div>`).join("");
}

function collectSchemaFields(validate = true) {
  const rows = $$('[data-schema-row]', $("#schemaFieldRows"));
  const result = [];
  const seen = new Set();
  for (const row of rows) {
    const name = row.querySelector("[data-schema-name]")?.value.trim();
    if (!name) continue;
    const key = name.toLowerCase();
    if (seen.has(key) && validate) throw new Error(`Duplicate field name: ${name}`);
    seen.add(key);
    result.push({
      name,
      description: row.querySelector("[data-schema-description]")?.value.trim() || "",
      type: row.querySelector("[data-schema-type]")?.value || "text",
    });
  }
  return result.slice(0, 50);
}

function updateSchemaFieldCount() {
  const count = $("#schemaFieldRows")?.querySelectorAll("[data-schema-row]").length || 0;
  if ($("#schemaFieldCount")) $("#schemaFieldCount").textContent = `${count} fields`;
}

function moveSchemaField(index, direction) {
  const rows = $$('[data-schema-row]', $("#schemaFieldRows"));
  const row = rows[index];
  const target = rows[index + direction];
  if (!row || !target) return;
  if (direction < 0) target.before(row); else target.after(row);
  refreshSchemaFieldOrder();
}

function refreshSchemaFieldOrder() {
  $$('[data-schema-row]', $("#schemaFieldRows")).forEach((row, index) => {
    row.querySelector("[data-schema-up]").dataset.schemaUp = index;
    row.querySelector("[data-schema-down]").dataset.schemaDown = index;
    row.querySelector("[data-schema-delete]").dataset.schemaDelete = index;
  });
  updateSchemaFieldCount();
}

$("#resourceForm").addEventListener("submit", async event => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const payload = {name:String(form.get("name") || "").trim(), description:String(form.get("description") || "").trim()};
  if (["Mailbox", "Template"].includes(resourceType)) {
    try { payload.fields = collectSchemaFields(); }
    catch (error) { showToast(error.message); return; }
    payload.instructions = String(form.get("instructions") || "").trim();
  }
  if (resourceType === "Mailbox") payload.engine_mode = String(form.get("engine_mode") || "auto");
  if (resourceType === "Workflow") payload.enabled = true;
  const submit = $("#resourceSubmit");
  submit.disabled = true;
  try {
    if (resourceType === "Mailbox") {
      await api(editingResource ? `/api/mailboxes/${editingResource.id}` : "/api/mailboxes", {method:editingResource ? "PATCH" : "POST", body:JSON.stringify(payload)});
    } else if (resourceType === "Template") {
      await api("/api/templates", {method:"POST", body:JSON.stringify(payload)});
    } else if (resourceType === "Workflow") {
      await api("/api/workflows", {method:"POST", body:JSON.stringify(payload)});
    }
    closeModal("resourceModal");
    showToast(`${resourceType} ${editingResource ? "updated" : "created"}`);
    await render(resourceType === "Mailbox" ? "mailboxes" : resourceType === "Template" ? "templates" : "workflows");
  } catch (error) { showToast(error.message); }
  finally { submit.disabled = false; }
});

async function openDocument(id) {
  try {
    const doc = await api(`/api/documents/${id}`);
    currentDocument = doc;
    currentDocumentTab = "data";
    currentOutputView = "object";
    renderDocumentDetail(doc);
    openModal("documentModal");
  } catch (error) { showToast(error.message); }
}

function makeOutputData(extracted, view = "object") {
  const fields = extracted?.fields && typeof extracted.fields === "object" ? extracted.fields : {};
  const tables = Array.isArray(extracted?.tables) ? extracted.tables : [];
  if (view === "list") {
    const items = Object.entries(fields).map(([field, value]) => ({field, value}));
    tables.forEach(table => items.push({field:table.name || "line_items", value:table.rows || []}));
    return items;
  }
  const result = {document_type: extracted?.document_type || "Unknown document", ...fields};
  tables.forEach((table, index) => {
    const key = String(table.name || (index === 0 ? "line_items" : `table_${index + 1}`)).toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");
    result[key || `table_${index + 1}`] = table.rows || [];
  });
  return result;
}

function renderDocumentDetail(doc) {
  const extracted = doc.extracted || {};
  const fields = extracted.fields || {};
  const tables = Array.isArray(extracted.tables) ? extracted.tables : [];
  const notes = Array.isArray(extracted.notes) ? extracted.notes : [];
  const definitions = Array.isArray(doc.field_definitions) ? doc.field_definitions : [];
  const [kind,label] = fileKind(doc.name);
  const allKeys = [...definitions.map(item => item.name), ...Object.keys(fields).filter(key => !definitions.some(item => item.name === key))];
  const rows = allKeys.map(key => {
    const definition = definitions.find(item => item.name === key) || {name:key, description:"Custom extracted field", type:"text"};
    return `<div class="detail-field-row"><div class="detail-field-info"><strong>${escapeHtml(definition.name)}</strong><span>${escapeHtml(definition.description || definition.type || "Extracted value")}</span></div><input data-detail-field="${escapeHtml(definition.name)}" value="${escapeHtml(fields[definition.name] ?? "")}" placeholder="Not found"><button type="button" class="schema-delete" data-detail-field-remove="${escapeHtml(definition.name)}" title="Remove from this document">×</button></div>`;
  }).join("");
  const output = makeOutputData(extracted, currentOutputView);
  const outputJson = JSON.stringify(output, null, 2);
  const outputCount = Object.values(fields).filter(value => String(value ?? "").trim()).length;
  const menu = `
    <div class="output-menu-wrap">
      <button type="button" class="button button-ghost output-menu-trigger" data-toggle-document-menu>Options &amp; Download <span>⌄</span></button>
      <div class="output-menu" id="documentOutputMenu" hidden>
        <div class="output-menu-label">VIEW DATA AS</div>
        <button type="button" data-output-view="object" class="${currentOutputView === "object" ? "selected" : ""}">✓ <span>Object</span></button>
        <button type="button" data-output-view="list" class="${currentOutputView === "list" ? "selected" : ""}">　 <span>List</span></button>
        <div class="output-menu-divider"></div>
        <div class="output-menu-label">DOWNLOAD DATA AS</div>
        <button type="button" data-document-export="xlsx">▧ <span>Excel File</span></button>
        <button type="button" data-document-export="csv">▤ <span>CSV File</span></button>
        <button type="button" data-document-export="json">{ } <span>JSON File</span></button>
        <div class="output-menu-divider"></div>
        <div class="output-menu-label">OTHER OPTIONS</div>
        <button type="button" data-document-edit-data>✎ <span>Edit data</span></button>
        <button type="button" data-copy-document-json>▢ <span>Copy data as JSON</span></button>
        <button type="button" data-document-automate>⇪ <span>Export &amp; Automate</span></button>
      </div>
    </div>`;
  const tablesHtml = tables.map((table,index) => `<section class="detail-section"><div class="detail-section-head"><h3>${escapeHtml(table.name || `Table ${index + 1}`)}</h3><span class="muted-badge">${(table.rows || []).length} rows</span></div><div class="table-wrap"><table class="detail-table"><thead><tr>${(table.columns || []).map(col => `<th>${escapeHtml(col)}</th>`).join("")}</tr></thead><tbody>${(table.rows || []).map(row => `<tr>${(table.columns || []).map(col => `<td>${escapeHtml(row[col] ?? "")}</td>`).join("")}</tr>`).join("")}</tbody></table></div></section>`).join("");
  const dataPanel = `
    <div class="output-view-switch"><button type="button" class="${currentOutputView === "object" ? "active" : ""}" data-output-view="object">Object</button><button type="button" class="${currentOutputView === "list" ? "active" : ""}" data-output-view="list">List</button></div>
    <pre class="output-json">${escapeHtml(outputJson)}</pre>${tablesHtml}`;
  const fieldsPanel = `
    <div class="field-editor-intro"><strong>Extraction fields</strong><span>${allKeys.length} configured fields · edit values or add fields to this document.</span></div>
    ${rows || `<div class="warning-box">No field definitions are configured for this document yet. Add a field below.</div>`}
    <div class="add-document-field"><input id="newExtractedFieldName" placeholder="new_field_name" maxlength="100"><input id="newExtractedFieldValue" placeholder="Value (optional)"><button type="button" class="button button-ghost" data-add-extracted-field>＋ Add field</button></div>
    <p class="form-hint">To change the reusable field schema for future uploads, open Mailboxes and edit the mailbox fields.</p>`;
  const notesHtml = notes.length ? `<section class="detail-section"><h3>Processing notes</h3>${notes.map(note => `<div class="detail-note">${escapeHtml(note)}</div>`).join("")}</section>` : "";
  const processingError = doc.processing_error && !notes.includes(doc.processing_error) ? `<div class="warning-box">${escapeHtml(doc.processing_error)}</div>` : "";
  $("#documentDetail").innerHTML = `
    <div class="detail-head"><div class="detail-title-wrap"><span class="detail-file-icon">${escapeHtml(label)}</span><div><h2 id="documentTitle">${escapeHtml(doc.name)}</h2><p>${escapeHtml(doc.mailbox)} · ${humanSize(doc.size_bytes)} · ${doc.pages || "?"} page(s)</p></div></div><span class="status ${statusClass(doc.status)}">${escapeHtml(doc.status)}</span></div>
    <div class="detail-meta"><span>Uploaded <strong>${longDate(doc.uploaded)}</strong></span><span>Confidence <strong>${Number(doc.confidence || 0).toFixed(0)}%</strong></span><span>Engine <strong>${escapeHtml(doc.engine || "—")}</strong></span><span>Time <strong>${doc.duration_ms ? `${(doc.duration_ms / 1000).toFixed(1)}s` : "—"}</strong></span></div>
    <section class="detail-section"><div class="detail-section-head output-heading"><div><h3>Extracted data</h3><span class="muted-badge">${outputCount} populated values</span></div>${menu}</div>
      <div class="detail-tabs"><button type="button" data-document-tab="data" class="${currentDocumentTab === "data" ? "active" : ""}">Data</button><button type="button" data-document-tab="fields" class="${currentDocumentTab === "fields" ? "active" : ""}">Fields</button></div>
      <div class="output-panel">${currentDocumentTab === "data" ? dataPanel : fieldsPanel}</div>
    </section>
    ${notesHtml}${processingError}
    <div class="detail-footer"><div class="detail-footer-left"><button class="button button-ghost" data-document-download="${escapeHtml(doc.id)}">↓ Download original</button><button class="button button-danger" data-document-delete="${escapeHtml(doc.id)}">Delete</button></div><div class="detail-footer-right"><button class="button button-ghost" data-document-reprocess="${escapeHtml(doc.id)}">↻ Reprocess</button><button class="button button-primary" data-document-save="${escapeHtml(doc.id)}">Save reviewed data</button></div></div>
  `;
}

async function saveDocument(docId) {
  if (!currentDocument || currentDocument.id !== docId) return;
  const next = structuredClone(currentDocument.extracted || {});
  if (currentDocumentTab === "fields") {
    next.fields = {};
    $$('[data-detail-field]').forEach(input => { next.fields[input.dataset.detailField] = input.value; });
  }
  try {
    const saved = await api(`/api/documents/${docId}`, {method:"PATCH", body:JSON.stringify({extracted:next, status:"Processed"})});
    currentDocument = saved;
    renderDocumentDetail(saved);
    showToast("Reviewed fields saved");
    await refreshCounts();
    if ($("#pageTitle").textContent === "Documents") await loadDocuments().then(docs => { if ($("#documentRows")) $("#documentRows").innerHTML = documentRows(docs); });
  } catch (error) { showToast(error.message); }
}

async function exportOneDocument(format) {
  if (!currentDocument) return;
  const view = currentOutputView || "object";
  const extension = format === "xlsx" ? "xlsx" : format;
  const stem = (currentDocument.name || "document").replace(/\.[^.]+$/, "").replace(/[^a-z0-9._-]+/gi, "_");
  await downloadBlob(`/api/documents/${currentDocument.id}/export?format=${format}&view=${view}`, `${stem}.${extension}`);
  showToast(`${format.toUpperCase()} export ready`);
}

async function copyDocumentJson() {
  if (!currentDocument) return;
  const data = makeOutputData(currentDocument.extracted || {}, currentOutputView);
  const text = JSON.stringify(data, null, 2);
  try {
    await navigator.clipboard.writeText(text);
    showToast("JSON copied to clipboard");
  } catch {
    const helper = document.createElement("textarea");
    helper.value = text;
    document.body.appendChild(helper);
    helper.select();
    const copied = document.execCommand("copy");
    helper.remove();
    showToast(copied ? "JSON copied to clipboard" : "Clipboard access was blocked by the browser");
  }
}

async function reprocessDocument(docId) {
  const button = $(`[data-document-reprocess="${docId}"]`);
  if (button) { button.disabled = true; button.textContent = "Processing…"; }
  try {
    const updated = await api(`/api/documents/${docId}/reprocess`, {method:"POST"});
    currentDocument = updated;
    renderDocumentDetail(updated);
    showToast(updated.status === "Processed" ? "Document reprocessed" : "Reprocessing completed — review the output");
    await refreshCounts();
  } catch (error) { showToast(error.message); }
}

async function exportData(format) {
  try {
    if (format === "xlsx") await downloadBlob("/api/export?format=xlsx", "docly-export.xlsx");
    else if (format === "json") await downloadBlob("/api/export?format=json", "docly-export.json");
    else {
      const result = await api("/api/export?format=csv");
      const blob = new Blob([result.content], {type:"text/csv;charset=utf-8"});
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a"); link.href = url; link.download = result.filename || "docly-export.csv"; link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
    showToast(`${format.toUpperCase()} export ready`);
  } catch (error) { showToast(error.message); }
}

// Global actions for cards, tables, modal controls and exports.
document.addEventListener("click", async event => {
  const target = event.target.closest("button, a, tr, [data-open-upload]");
  if (!target) {
    if (!event.target.closest("#userArea")) closeUserMenu();
    return;
  }
  if (target.matches("#userMenuButton")) { toggleUserMenu(); return; }
  if (target.matches("#logoutButton")) { logout(); return; }
  if (target.matches('[data-user-action="settings"]')) { closeUserMenu(); await render("settings"); return; }
  if (target.matches('[data-user-action="users"]')) { closeUserMenu(); await render("users"); return; }
  if (target.matches("[data-user-refresh]")) { await render("users"); showToast("User list refreshed"); return; }
  if (!target.closest("#userArea")) closeUserMenu();
  if (target.matches("[data-go]")) { event.preventDefault(); render(target.dataset.go); return; }
  if (target.matches("[data-open-upload]")) { openUploadModal(); return; }
  if (target.matches("[data-close-modal]")) { closeModal(target.dataset.closeModal); return; }
  if (target.matches("[data-create]")) { openResourceModal(target.dataset.create); return; }
  if (target.matches("[data-reload]")) { render("dashboard"); return; }
  if (target.matches("[data-export]")) { exportData(target.dataset.export); return; }
  if (target.matches("[data-add-schema-field]")) {
    const current = collectSchemaFields(false);
    current.push({name:"new_field", description:"Describe the value to extract", type:"text"});
    $("#schemaFieldRows").innerHTML = renderSchemaFieldRows(current);
    refreshSchemaFieldOrder();
    return;
  }
  if (target.matches("[data-reset-schema-fields]")) {
    if (!confirm("Replace the current field list with the standard invoice fields?")) return;
    $("#schemaFieldRows").innerHTML = renderSchemaFieldRows(DEFAULT_INVOICE_FIELD_DEFINITIONS);
    refreshSchemaFieldOrder();
    return;
  }
  if (target.matches("[data-schema-delete]")) {
    const current = collectSchemaFields(false);
    current.splice(Number(target.dataset.schemaDelete), 1);
    $("#schemaFieldRows").innerHTML = renderSchemaFieldRows(current);
    refreshSchemaFieldOrder();
    return;
  }
  if (target.matches("[data-schema-up]")) { moveSchemaField(Number(target.dataset.schemaUp), -1); return; }
  if (target.matches("[data-schema-down]")) { moveSchemaField(Number(target.dataset.schemaDown), 1); return; }
  if (target.matches("[data-open-document]")) { openDocument(target.dataset.openDocument); return; }
  if (target.matches("tr[data-document-id]")) { openDocument(target.dataset.documentId); return; }
  if (target.matches("[data-edit-mailbox]")) {
    const mailbox = mailboxesCache.find(item => item.id === target.dataset.editMailbox);
    if (mailbox) openResourceModal("Mailbox", mailbox);
    return;
  }
  if (target.matches("[data-delete-mailbox]")) {
    const id = target.dataset.deleteMailbox;
    if (!confirm("Delete this mailbox? Its documents will remain in the Unsorted mailbox.")) return;
    try { await api(`/api/mailboxes/${id}`, {method:"DELETE"}); showToast("Mailbox deleted"); await render("mailboxes"); } catch (error) { showToast(error.message); }
    return;
  }
  if (target.matches("[data-delete-template]")) {
    const id = target.dataset.deleteTemplate;
    if (!confirm("Delete this template?")) return;
    try { await api(`/api/templates/${id}`, {method:"DELETE"}); showToast("Template deleted"); await render("templates"); } catch (error) { showToast(error.message); }
    return;
  }
  if (target.matches("[data-toggle-workflow]")) {
    const enabled = target.dataset.enabled !== "true";
    try { await api(`/api/workflows/${target.dataset.toggleWorkflow}`, {method:"PATCH", body:JSON.stringify({enabled})}); await render("workflows"); } catch (error) { showToast(error.message); }
    return;
  }
  if (target.matches("[data-document-save]")) { saveDocument(target.dataset.documentSave); return; }
  if (target.matches("[data-document-reprocess]")) { reprocessDocument(target.dataset.documentReprocess); return; }
  if (target.matches("[data-document-tab]")) { currentDocumentTab = target.dataset.documentTab; renderDocumentDetail(currentDocument); return; }
  if (target.matches("[data-output-view]")) { currentOutputView = target.dataset.outputView; renderDocumentDetail(currentDocument); return; }
  if (target.matches("[data-toggle-document-menu]")) {
    const menu = $("#documentOutputMenu");
    if (menu) menu.hidden = !menu.hidden;
    return;
  }
  if (target.matches("[data-document-edit-data]")) { currentDocumentTab = "fields"; renderDocumentDetail(currentDocument); return; }
  if (target.matches("[data-document-export]")) { try { await exportOneDocument(target.dataset.documentExport); } catch (error) { showToast(error.message); } return; }
  if (target.matches("[data-copy-document-json]")) { await copyDocumentJson(); return; }
  if (target.matches("[data-add-extracted-field]")) {
    const nameInput = $("#newExtractedFieldName");
    const valueInput = $("#newExtractedFieldValue");
    const name = nameInput?.value.trim();
    if (!name) { showToast("Enter a field name first"); return; }
    currentDocument.extracted = currentDocument.extracted || {};
    currentDocument.extracted.fields = currentDocument.extracted.fields || {};
    if (Object.prototype.hasOwnProperty.call(currentDocument.extracted.fields, name)) { showToast("That field already exists"); return; }
    currentDocument.extracted.fields[name] = valueInput?.value || "";
    currentDocument.field_definitions = [...(currentDocument.field_definitions || []), {name, description:"Custom field added during review", type:"text"}];
    renderDocumentDetail(currentDocument);
    showToast("Field added to this document. Save reviewed data to keep it.");
    return;
  }
  if (target.matches("[data-detail-field-remove]")) {
    const key = target.dataset.detailFieldRemove;
    if (currentDocument?.extracted?.fields) delete currentDocument.extracted.fields[key];
    currentDocument.field_definitions = (currentDocument.field_definitions || []).filter(field => field.name !== key);
    renderDocumentDetail(currentDocument);
    showToast("Field removed from this document. Save reviewed data to keep the change.");
    return;
  }
  if (target.matches("[data-document-automate]")) {
    closeModal("documentModal");
    await render("workflows");
    showToast("Open Workflows to configure the next processing step. Workflow execution is not enabled yet.");
    return;
  }
  if (target.matches("[data-document-download]")) { try { await downloadBlob(`/api/documents/${target.dataset.documentDownload}/download`, currentDocument?.name || "document"); } catch (error) { showToast(error.message); } return; }
  if (target.matches("[data-document-delete]")) {
    const id = target.dataset.documentDelete;
    if (!confirm("Permanently delete this document and its uploaded file?")) return;
    try { await api(`/api/documents/${id}`, {method:"DELETE"}); closeModal("documentModal"); showToast("Document deleted"); await refreshCounts(); await render("documents"); } catch (error) { showToast(error.message); }
    return;
  }
});

modalIds.forEach(id => $(`#${id}`).addEventListener("click", event => { if (event.target.id === id && id !== "loginModal") closeModal(id); }));
document.addEventListener("keydown", event => {
  if (event.key === "Escape") {
    closeUserMenu();
    modalIds.filter(id => id !== "loginModal").forEach(closeModal);
  }
});

(async function boot() {
  const authenticated = await restoreSession();
  if (authenticated) {
    await render("dashboard");
  } else {
    // Keep the app's navigation visible behind the sign-in dialog.
    content.innerHTML = `<div class="loading-state">Sign in or create an account to open your document workspace.</div>`;
  }
})();
