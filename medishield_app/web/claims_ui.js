/* Claim intake and hierarchy enhancements loaded with the secure workspace. */
var claimRecords = [];

function dateText(value) {
  if (!value) return "Date not detected";
  const dateOnly = String(value).slice(0, 10).split("-").map(Number);
  if (dateOnly.length !== 3 || dateOnly.some(Number.isNaN)) return String(value);
  return new Date(dateOnly[0], dateOnly[1] - 1, dateOnly[2]).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

document.getElementById("uploadPanel").insertAdjacentHTML("beforebegin", `
  <section id="claimPanel" class="claim-intake hidden">
    <div>
      <h2>Raise a new claim</h2>
      <p style="margin:0;font-size:12px">Documents are optional. Upload them later and the intake workflow will match their detected service dates to this claim.</p>
    </div>
    <div class="claim-fields">
      <label>SERVICE START<input id="claimStart" type="date"></label>
      <label>SERVICE END<input id="claimEnd" type="date"></label>
      <label>CLAIM REASON<input id="claimReason" class="reason-field" placeholder="e.g. Hospital treatment"></label>
      <button class="primary" type="button" onclick="raiseClaim()">Raise claim</button>
    </div>
  </section>`);

const uploadPanel = document.getElementById("uploadPanel");
document.getElementById("cases").insertAdjacentElement("beforebegin", uploadPanel);
uploadPanel.insertAdjacentElement("beforebegin", document.getElementById("claimPanel"));
document.getElementById("claimPanel").insertAdjacentHTML("beforebegin", `
  <section id="policySummary" class="policy-summary hidden">
    <div><div class="policy-label">Your active policy</div><div id="policySummaryNumber" class="policy-summary-number"></div></div>
    <div class="policy-summary-member"><span class="policy-summary-dot"></span><span id="policySummaryMember"></span></div>
  </section>`);

function claimGroups() {
  const policies = new Map();
  const ensurePolicy = (number, owner) => {
    if (!policies.has(number)) policies.set(number, { number, owner: owner || "Policyholder", claims: new Map() });
    return policies.get(number);
  };
  const ensureClaim = (policy, record) => {
    const key = record.claim_number || "UNMATCHED DOCUMENTS";
    if (!policy.claims.has(key)) policy.claims.set(key, { ...record, claim_number: key, documents: [] });
    return policy.claims.get(key);
  };

  claimRecords.forEach(claim => ensureClaim(ensurePolicy(claim.policy_number, claim.owner_name), claim));
  documents.forEach(doc => {
    const policy = ensurePolicy(doc.policy_number || "POLICY PENDING", doc.owner_name);
    const group = ensureClaim(policy, {
      claim_number: doc.claim_number,
      service_start_date: doc.service_start_date,
      service_end_date: doc.service_end_date,
      reason: doc.claim_number ? "Document-associated claim" : "Service dates or claim match pending",
    });
    group.documents.push(doc);
  });

  return [...policies.values()].sort((a, b) => a.number.localeCompare(b.number)).map(policy => ({
    ...policy,
    claims: [...policy.claims.values()].map(claim => ({
      ...claim,
      documents: claim.documents.sort((a, b) => String(b.created_at).localeCompare(String(a.created_at))),
    })).sort((a, b) => String(b.service_start_date || "").localeCompare(String(a.service_start_date || ""))),
  }));
}

function renderCases() {
  const groups = claimGroups();
  $("cases").innerHTML = groups.length ? groups.map(policy => `
    <section class="policy-card">
      <div class="policy-header">
        <div><div class="policy-label">Policy</div><div class="policy-number">${esc(policy.number)}</div></div>
        <div class="member">${esc(policy.owner)}</div>
      </div>
      <div class="claim-list">
        ${policy.claims.map(claim => `
          <section class="claim-group">
            <div class="claim-header">
              <div><div class="claim-label">Claim</div><div class="claim-number">${esc(claim.claim_number)}</div><div class="claim-reason">${esc(claim.reason || "Reason not provided")}</div></div>
              <div class="service-date">${esc(claim.service_start_date ? `${dateText(claim.service_start_date)} - ${dateText(claim.service_end_date)}` : "Service dates pending")}</div>
            </div>
            <div class="document-list">${claim.documents.length ? claim.documents.map(doc => `
              <button type="button" class="document ${activeId === doc.id ? "selected" : ""}" onclick="selectCase('${doc.id}')">
                <div><div class="document-id">${esc(doc.id)}</div><div class="document-name">${esc(doc.file_name)}</div><div class="document-meta">Uploaded ${dateText(doc.created_at)}</div></div>
                <div class="doc-type">${esc(doc.document_type)}</div>${badge(doc.decision)}<span class="chevron">›</span>
              </button>`).join("") : '<div class="empty" style="margin:12px">No documents submitted yet. Documents can be added later.</div>'}
            </div>
          </section>`).join("")}
      </div>
    </section>`).join("") : '<div class="empty">No claims or documents available yet.</div>';
}

async function loadDocuments(query = "") {
  try {
    let endpoint = currentView === "assignments" ? "/api/assignments" : "/api/documents";
    if (currentView === "search" && query) endpoint += "?q=" + encodeURIComponent(query);
    const [loadedDocuments, loadedClaims] = await Promise.all([call(endpoint), call("/api/claims")]);
    documents = loadedDocuments;
    claimRecords = currentView === "assignments"
      ? loadedClaims.filter(claim => documents.some(doc => doc.claim_number === claim.claim_number))
      : loadedClaims;
    $("documentCount").textContent = documents.length;
    $("reviewCount").textContent = documents.filter(doc => doc.status === "Needs review").length;
    if (!activeId || !documents.some(doc => doc.id === activeId)) activeId = documents[0]?.id || null;
    renderCases();
    renderTrace();
  } catch (error) {
    showErrorModal(error.message, "Unable to load documents");
    $("cases").innerHTML = '<div class="empty">' + esc(error.message) + "</div>";
  }
}

async function raiseClaim() {
  const start = $("claimStart").value;
  const end = $("claimEnd").value;
  const reason = $("claimReason").value.trim();
  if (!start || !end || reason.length < 5) {
    showErrorModal("Provide a service start date, end date, and a claim reason of at least 5 characters.", "Claim details needed");
    return;
  }
  try {
    const claim = await call("/api/claims", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ service_start_date: start, service_end_date: end, reason }),
    });
    $("result").textContent = `Claim ${claim.claim_number} was created under policy ${claim.policy_number}. Documents can be uploaded later.`;
    $("claimReason").value = "";
    await loadDocuments();
    if (pendingUploadFile) await submitDocument(pendingUploadFile, claim.claim_number);
  } catch (error) {
    showErrorModal(error.message, "Claim could not be created");
  }
}

const loginWithClaimIntake = window.login;
window.login = async function () {
  await loginWithClaimIntake();
  if (!token && $("error").textContent) {
    showErrorModal($("error").textContent, "Sign-in failed");
    $("error").textContent = "";
    return;
  }
  document.body.classList.toggle("staff-workspace", token && user.role !== "normal_user");
  document.body.classList.toggle("normal-user-workspace", token && user.role === "normal_user");
  if (token && user.role === "normal_user") {
    $("policySummary").classList.remove("hidden");
    $("policySummaryNumber").textContent = user.policy_number || "Policy pending";
    $("policySummaryMember").textContent = user.display_name;
    $("claimPanel").classList.remove("hidden");
    uploadPanel.classList.add("primary-upload");
  }
};

var pendingUploadFile = null;

function setUploadBusy(isBusy, title = "Analyzing your document", detail = "Reading patient name, service dates, and matching the correct claim. This can take a moment for scanned files.") {
  const submit = uploadPanel.querySelector("button.primary");
  document.body.classList.toggle("is-analyzing", isBusy);
  if (submit) {
    submit.disabled = isBusy;
    submit.textContent = isBusy ? title : "Submit";
  }
  document.getElementById("uploadLoading")?.remove();
  if (isBusy) {
    document.body.insertAdjacentHTML("beforeend", `
      <div id="uploadLoading" class="upload-loading" role="status" aria-live="polite">
        <section class="upload-loading-card"><div class="upload-spinner"></div><div><strong>${esc(title)}</strong><span>${esc(detail)}</span></div></section>
      </div>`);
    const overlay = document.getElementById("uploadLoading");
    Object.assign(overlay.style, {
      position: "fixed", inset: "0", width: "100vw", height: "100vh", display: "grid",
      placeItems: "center", padding: "24px", zIndex: "2000",
    });
  }
}

function showErrorModal(message, title = "We couldn't complete that request") {
  document.getElementById("errorModal")?.remove();
  document.body.insertAdjacentHTML("beforeend", `
    <div id="errorModal" class="upload-error-backdrop" role="dialog" aria-modal="true" aria-labelledby="errorModalTitle">
      <section class="upload-error-modal">
        <div class="upload-error-icon">!</div>
        <div><div class="policy-label">Action needed</div><h2 id="errorModalTitle">${esc(title)}</h2><p>${esc(message)}</p></div>
        <button class="primary" type="button" onclick="closeErrorModal()">Understood</button>
      </section>
    </div>`);
}

window.closeErrorModal = function () {
  document.getElementById("errorModal")?.remove();
};

window.alert = function (message) { showErrorModal(String(message)); };

function showClaimResolution(detail) {
  pendingUploadFile = $("file").files[0] || pendingUploadFile;
  const existing = document.getElementById("attachmentResolution");
  if (existing) existing.remove();
  uploadPanel.insertAdjacentHTML("afterend", `
    <section id="attachmentResolution" class="attachment-resolution">
      <div><div class="policy-label">Claim match needed</div><h2>No matching claim found</h2><p>${esc(detail.message)}</p></div>
      <div class="attachment-actions">
        <button class="quiet" type="button" onclick="raiseClaimForPendingUpload()">Raise a new claim</button>
        <label>EXISTING CLAIM NUMBER<input id="existingClaimNumber" placeholder="e.g. CLM-100045-01"></label>
        <button class="primary" type="button" onclick="attachPendingDocument()">Attach document</button>
      </div>
    </section>`);
}

function raiseClaimForPendingUpload() {
  const detailText = document.querySelector("#attachmentResolution p")?.textContent || "";
  const dates = detailText.match(/(\d{4}-\d{2}-\d{2})/g) || [];
  if (dates[0]) $("claimStart").value = dates[0];
  if (dates[1]) $("claimEnd").value = dates[1];
  $("claimPanel").scrollIntoView({ behavior: "smooth", block: "center" });
  $("claimReason").focus();
}

async function submitDocument(file, claimNumber = "") {
  const form = new FormData();
  form.append("file", file);
  form.append("source", $("source").value);
  if (claimNumber) form.append("claim_number", claimNumber);
  const response = await fetch("/api/documents", { method: "POST", headers: { Authorization: "Bearer " + token }, body: form });
  const payload = await response.json();
  if (!response.ok) {
    if (response.status === 409 && payload.detail?.code === "claim_not_found") {
      showClaimResolution(payload.detail);
      return null;
    }
    throw new Error(typeof payload.detail === "string" ? payload.detail : payload.detail?.message || "Upload failed");
  }
  pendingUploadFile = null;
  document.getElementById("attachmentResolution")?.remove();
  $("result").textContent = `Securely received ${payload.id}. ${payload.reason}`;
  activeId = payload.id;
  await loadDocuments();
  return payload;
}

window.upload = async function () {
  const file = $("file").files[0];
  if (!file) {
    showErrorModal("Choose a document before submitting.", "Document required");
    return;
  }
  try {
    setUploadBusy(true);
    await submitDocument(file);
  } catch (error) {
    showErrorModal(error.message, error.message.startsWith("This exact document was already submitted") ? "This document was already submitted" : "Upload could not be completed");
  } finally {
    setUploadBusy(false);
  }
};

window.attachPendingDocument = async function () {
  const claimNumber = $("existingClaimNumber").value.trim();
  if (!pendingUploadFile || !claimNumber) {
    showErrorModal("Enter the existing claim number to attach this document.", "Claim number required");
    return;
  }
  try {
    setUploadBusy(true, "Attaching document to claim", "Verifying the claim number and attaching your document. OCR and date checks are skipped.");
    await submitDocument(pendingUploadFile, claimNumber);
  } catch (error) {
    showErrorModal(error.message, error.message.startsWith("This exact document was already submitted") ? "This document was already submitted" : "Attachment could not be completed");
  } finally {
    setUploadBusy(false);
  }
};
