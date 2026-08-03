from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from pathlib import Path
from typing import Annotated, Any

import uvicorn
from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from .security import issue_token, password_matches, read_token
from .store import Store
from .workflow import analyze

app = FastAPI(title="MediShield Document Intake", version="0.1.0")
store = Store(Path(".medishield/medishield.db"))
bearer = HTTPBearer(auto_error=False)

PERMISSIONS = {
    "normal_user": {"upload", "read_own", "raise_claim"},
    "claim_officer": {"read_all", "resolve"},
    "claim_supervisor": {"read_all", "resolve", "assign"},
    "system_admin": {"read_all", "resolve", "audit", "manage_users"},
}


class Login(BaseModel):
    username: str
    password: str


class Resolution(BaseModel):
    decision: str = Field(pattern="^(APPROVED|REJECTED|ESCALATED)$")
    reason: str = Field(min_length=5, max_length=500)


class Message(BaseModel):
    body: str = Field(min_length=1, max_length=1000)


class Assignment(BaseModel):
    officer_id: str | None = None


class ClaimRequest(BaseModel):
    service_start_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    service_end_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    reason: str = Field(min_length=5, max_length=500)


def user_from_token(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> dict[str, Any]:
    if not credentials:
        raise HTTPException(401, "Login is required")
    try:
        claims = read_token(credentials.credentials)
    except ValueError:
        raise HTTPException(401, "Invalid or expired login") from None
    user = store.one("SELECT * FROM users WHERE id=?", (claims["sub"],))
    if not user or user["role"] != claims["role"]:
        raise HTTPException(401, "Account unavailable")
    return user


def allowed(permission: str):
    def check(user: Annotated[dict[str, Any], Depends(user_from_token)]) -> dict[str, Any]:
        if permission not in PERMISSIONS.get(user["role"], set()):
            store.audit(user["id"], "authorization_denied", permission, {"role": user["role"]})
            raise HTTPException(403, "Your role is not allowed to perform this operation")
        return user

    return check


def names_match(expected: str, detected: str) -> bool:
    """Compare names safely across punctuation and `Last, First` formatting."""
    tokens = lambda value: sorted(re.findall(r"[a-z]+", value.casefold()))
    return bool(tokens(expected)) and tokens(expected) == tokens(detected)


def public_user(user: dict[str, Any]) -> dict[str, Any]:
    keys = ("id", "username", "display_name", "role", "member_id", "policy_number")
    return {key: user[key] for key in keys if key in user}


def present_document(document: dict[str, Any], include_trace: bool) -> dict[str, Any]:
    result = dict(document)
    trace = json.loads(result.pop("trace", "[]"))
    if include_trace:
        result["trace"] = trace
        result["router_path"] = " -> ".join(step["agent"] for step in trace)
    return result


@app.get("/", include_in_schema=False)
def home() -> HTMLResponse:
    page = (Path(__file__).parent / "web" / "index.html").read_text(encoding="utf-8")
    extension = r"""
<script>
document.head.insertAdjacentHTML('beforeend', '<style>.search{display:flex;gap:8px;margin:-16px 0 18px}.search input{max-width:360px;padding:10px 12px}.claim-meta{font-size:10px;color:#89b7da;margin-top:4px;line-height:1.35}.message-panel{border-top:1px solid #233652;margin-top:18px;padding-top:14px}.message{background:#13243a;border:1px solid #2b4361;border-radius:10px;padding:10px;margin:8px 0;font-size:11px;line-height:1.45}.message-meta{font-weight:800;color:#4fd1e5;font-size:10px;margin-bottom:3px}.reply{display:flex;gap:8px;margin-top:10px}.reply input{padding:9px 10px;font-size:11px}.reply button{white-space:nowrap;padding:9px 12px}.claim-summary{margin-bottom:12px}</style>');
document.querySelector('.topbar').insertAdjacentHTML('afterend', '<div id="searchPanel" class="search hidden"><input id="searchInput" placeholder="Search member, policy, claim, or document" onkeydown="if(event.key===\'Enter\')searchMembers()"><button class="quiet" onclick="searchMembers()">Search</button></div>');
Object.assign(demos, {abhishek:['abhishek.soni@medishield.demo','Abhishek123!'], swati:['swati.soni@medishield.demo','Swati123!'], avani:['avani.soni@medishield.demo','Avani123!'], atharv:['atharv.soni@medishield.demo','Atharv123!']});
document.getElementById('demoAccount').insertAdjacentHTML('beforeend', '<option value="abhishek">Normal User · Abhishek Soni</option><option value="swati">Normal User · Swati Soni</option><option value="avani">Normal User · Avani Soni</option><option value="atharv">Normal User · Atharv Soni</option>');

let currentView = 'queue';
const baseLoadDocuments = window.loadDocuments;
window.loadDocuments = async function(query = '') {
  try {
    const staff = user.role !== 'normal_user';
    let endpoint = '/api/documents';
    if (currentView === 'assignments') {
      endpoint = '/api/assignments';
    } else if (staff && query) {
      endpoint += '?q=' + encodeURIComponent(query);
    }
    documents = await call(endpoint);
    document.getElementById('documentCount').textContent = documents.length;
    document.getElementById('reviewCount').textContent = documents.filter(d => d.status === 'Needs review').length;
    renderCases();
  } catch (error) {
    document.getElementById('cases').innerHTML = '<div class="empty">' + error.message + '</div>';
  }
};

window.searchMembers = function() {
  currentView = 'search';
  loadDocuments(document.getElementById('searchInput').value);
};

const baseRenderCases = window.renderCases;
window.renderCases = function() {
  baseRenderCases();
  document.querySelectorAll('#cases .case').forEach((card, index) => {
    const doc = documents[index];
    if (!doc || card.querySelector('.claim-meta')) return;
    const typeCell = card.querySelector('.type');
    if (!typeCell) return;
    const meta = document.createElement('div');
    meta.className = 'claim-meta';
    meta.textContent = `Policy ${doc.policy_number || 'pending'}${doc.claim_number ? ` | Claim ${doc.claim_number}` : ''}${doc.service_start_date || doc.service_end_date ? ` | Service ${doc.service_start_date || 'n/a'} to ${doc.service_end_date || 'n/a'}` : ''}`;
    typeCell.insertAdjacentElement('afterend', meta);
  });
};

const baseRenderTrace = window.renderTrace;
window.renderTrace = async function() {
  await baseRenderTrace();
  const item = documents.find(d => d.id === activeId);
  if (!item) return;
  const area = document.getElementById('traceContent');
  if (!area || area.querySelector('.claim-summary')) return;
  const summary = document.createElement('div');
  summary.className = 'decision-box claim-summary';
  summary.innerHTML = `<div class="decision-title">Policy and claim match</div><div class="decision-value">Policy ${item.policy_number || 'pending'}${item.claim_number ? ` · Claim ${item.claim_number}` : ''}</div><div class="outcome">${item.service_start_date || item.service_end_date ? `Service window ${item.service_start_date || 'n/a'} to ${item.service_end_date || 'n/a'}` : 'No service dates were detected.'}</div>`;
  area.insertBefore(summary, area.firstChild);
  if (user.role !== 'normal_user' && item.status === 'Needs review' && item.assigned_to !== user.id && !area.querySelector('.claim-button')) {
    const button = document.createElement('button');
    button.className = 'quiet claim-button';
    button.style.marginTop = '10px';
    button.textContent = 'Claim this case';
    button.onclick = () => window.claimCase(item.id);
    area.appendChild(button);
  }
};

window.sendMessage = async function() {
  const input = document.getElementById('messageInput');
  if (!input.value.trim()) return;
  try {
    await call('/api/documents/' + activeId + '/messages', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({body: input.value}),
    });
    renderTrace();
  } catch (error) {
    alert(error.message);
  }
};

window.claimCase = async function(id) {
  try {
    await call('/api/cases/' + id + '/assign', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
    await loadDocuments();
    activeId = id;
    renderTrace();
  } catch (error) {
    alert(error.message);
  }
};

const baseLogin = window.login;
window.login = async function() {
  await baseLogin();
  if (!token) return;
  const staff = user.role !== 'normal_user';
  document.getElementById('searchPanel').classList.toggle('hidden', !staff);
  document.getElementById('traceRail').classList.remove('hidden');
  document.querySelector('#traceRail h2').textContent = staff ? 'Live agent trace' : 'Case communication';
  document.querySelector('#traceRail p').textContent = staff ? 'Automatic execution record' : 'Messages from your claims team';
  const nav = document.querySelectorAll('.nav-item');
  if (staff) {
    nav[0].onclick = () => {
      currentView = 'queue';
      document.getElementById('searchPanel').classList.add('hidden');
      document.getElementById('queueTitle').textContent = 'Authorized document queue';
      loadDocuments();
    };
    nav[1].onclick = () => {
      currentView = 'assignments';
      document.getElementById('searchPanel').classList.add('hidden');
      document.getElementById('queueTitle').textContent = 'My assignments';
      loadDocuments();
    };
    nav[2].onclick = () => {
      currentView = 'search';
      document.getElementById('searchPanel').classList.remove('hidden');
      document.getElementById('queueTitle').textContent = 'Case search';
      document.getElementById('searchInput').focus();
    };
  }
  await loadDocuments();
};
</script>
"""
    return HTMLResponse(page.replace("</body>", '<script src="/claims-ui.js"></script></body>'))


@app.get("/claims-ui.js", include_in_schema=False)
def claims_ui() -> Response:
    script = (Path(__file__).parent / "web" / "claims_ui.js").read_text(encoding="utf-8")
    return Response(script, media_type="application/javascript")


@app.post("/api/login")
def login(payload: Login) -> dict[str, Any]:
    user = store.one("SELECT * FROM users WHERE username=?", (payload.username.lower(),))
    if not user or not password_matches(payload.password, user["password_hash"]):
        raise HTTPException(401, "Incorrect email or password")
    store.audit(user["id"], "login", user["id"], {"role": user["role"]})
    return {"access_token": issue_token(user["id"], user["role"]), "user": public_user(user), "permissions": sorted(PERMISSIONS[user["role"]])}


@app.get("/api/documents")
def list_documents(user: Annotated[dict[str, Any], Depends(user_from_token)], q: str = "") -> list[dict[str, Any]]:
    staff = "read_all" in PERMISSIONS[user["role"]]
    if q and not staff:
        raise HTTPException(403, "Only staff may search policyholder records")
    if staff:
        query = "SELECT documents.*, users.display_name AS owner_name FROM documents JOIN users ON users.id=documents.owner_id"
        params: tuple[Any, ...] = ()
        if q.strip():
            term = f"%{q.strip()}%"
            query += " WHERE users.display_name LIKE ? OR users.username LIKE ? OR users.member_id LIKE ? OR users.policy_number LIKE ? OR documents.policy_number LIKE ? OR documents.claim_number LIKE ? OR documents.id LIKE ?"
            params = (term, term, term, term, term, term, term)
        query += " ORDER BY documents.created_at DESC"
    else:
        query = "SELECT documents.*, users.display_name AS owner_name FROM documents JOIN users ON users.id=documents.owner_id WHERE documents.owner_id=? ORDER BY documents.created_at DESC"
        params = (user["id"],)
    documents = store.all(query, params)
    store.audit(user["id"], "document_list", "documents", {"count": len(documents)})
    return [present_document(document, staff) for document in documents]


@app.get("/api/claims")
def list_claims(user: Annotated[dict[str, Any], Depends(user_from_token)]) -> list[dict[str, Any]]:
    staff = "read_all" in PERMISSIONS[user["role"]]
    claims = store.claims_for_user(user, include_all=staff)
    store.audit(user["id"], "claim_list", "claims", {"count": len(claims)})
    return claims


@app.post("/api/claims")
def raise_claim(payload: ClaimRequest, user: Annotated[dict[str, Any], Depends(allowed("raise_claim"))]) -> dict[str, Any]:
    try:
        start = date.fromisoformat(payload.service_start_date)
        end = date.fromisoformat(payload.service_end_date)
    except ValueError:
        raise HTTPException(422, "Service dates must use YYYY-MM-DD") from None
    if end < start:
        raise HTTPException(422, "Service end date must be on or after the service start date")
    claim = store.create_claim(user["id"], start.isoformat(), end.isoformat(), payload.reason.strip())
    store.audit(user["id"], "claim_raised", claim["claim_number"], {"policy_number": claim["policy_number"], "reason": claim["reason"]})
    return claim


@app.post("/api/documents")
async def upload_document(
    user: Annotated[dict[str, Any], Depends(allowed("upload"))],
    file: UploadFile = File(...),
    source: str = Form("mobile"),
    claim_number: str | None = Form(None),
) -> dict[str, Any]:
    extension = Path(file.filename or "").suffix.lower()
    if extension not in {".pdf", ".png", ".jpg", ".jpeg", ".txt"}:
        raise HTTPException(400, "Allowed types: PDF, PNG, JPG, JPEG, TXT")
    body = await file.read()
    if not body or len(body) > 10 * 1024 * 1024:
        raise HTTPException(400, "File must be between 1 byte and 10 MB")
    content_hash = hashlib.sha256(body).hexdigest()
    prior = store.document_by_hash(content_hash)
    if prior and prior["owner_id"] == user["id"]:
        store.audit(user["id"], "duplicate_upload_blocked", prior["id"], {"file_name": file.filename})
        raise HTTPException(409, f"This exact document was already submitted as {prior['id']}.")

    analysis = analyze(
        file.filename or "upload",
        body,
        duplicate=prior is not None,
        expected_patient_name=user["display_name"],
        manual_attachment=bool(claim_number),
    )
    analysis["policy_number"] = user.get("policy_number")
    if claim_number:
        claim = store.claim_for_owner(user["id"], claim_number.strip().upper())
        if not claim:
            raise HTTPException(422, "The entered claim number does not belong to your policy.")
        analysis["claim_number"] = claim["claim_number"]
        for step in analysis["trace"]:
            if step["agent"] == "Coverage Agent":
                step["outcome"] = f"Manual attachment approved for claim {claim['claim_number']}; patient-name and service-date checks were bypassed"
            if step["agent"] == "Guardrail Agent":
                step["outcome"] = "Claim number ownership verified before manual attachment"
    else:
        patient_name = analysis.get("patient_name")
        if not patient_name:
            raise HTTPException(422, "Patient name could not be detected. Upload a clearer document with an explicit Patient Name field.")
        if not names_match(user["display_name"], str(patient_name)):
            raise HTTPException(422, f"Uploaded document patient name '{patient_name}' does not match the claim patient '{user['display_name']}'.")
        claim = store.claim_for_service(user["id"], analysis.get("service_start_date"), analysis.get("service_end_date"))
    if claim:
        analysis["claim_number"] = claim["claim_number"]
        if not claim_number:
            if not analysis.get("service_start_date"):
                analysis["service_start_date"] = claim["service_start_date"]
            if not analysis.get("service_end_date"):
                analysis["service_end_date"] = claim["service_end_date"]
            for step in analysis["trace"]:
                if step["agent"] == "Coverage Agent":
                    step["outcome"] = f"Matched policy {user.get('policy_number')} and claim {claim['claim_number']} for service window {analysis['service_start_date']} to {analysis['service_end_date']}"
                if step["agent"] == "Guardrail Agent":
                    step["outcome"] = "Matched claim window; queued for standard processing or review based on document type"
    elif not claim_number:
        start = analysis.get("service_start_date") or "not detected"
        end = analysis.get("service_end_date") or "not detected"
        raise HTTPException(
            409,
            detail={
                "code": "claim_not_found",
                "message": f"No claim found for service dates {start} to {end}. Raise a new claim or attach this document to an existing claim.",
                "service_start_date": analysis.get("service_start_date"),
                "service_end_date": analysis.get("service_end_date"),
            },
        )

    document = store.create_document(user["id"], file.filename or "upload", analysis, content_hash)
    store.audit(user["id"], "document_uploaded", document["id"], {"source": source})
    return present_document(document, include_trace=False)


@app.post("/api/cases/{document_id}/resolve")
def resolve(document_id: str, payload: Resolution, user: Annotated[dict[str, Any], Depends(allowed("resolve"))]) -> dict[str, Any]:
    existing = store.one("SELECT * FROM documents WHERE id=?", (document_id,))
    if not existing:
        raise HTTPException(404, "Case not found")
    result = store.update_case(document_id, payload.decision, payload.reason)
    store.audit(user["id"], "case_resolved", document_id, {"decision": payload.decision, "reason": payload.reason})
    return present_document(result, include_trace=True)  # type: ignore[arg-type]


def document_for_user(document_id: str, user: dict[str, Any]) -> dict[str, Any]:
    document = store.one("SELECT * FROM documents WHERE id=?", (document_id,))
    if not document:
        raise HTTPException(404, "Document not found")
    if document["owner_id"] != user["id"] and "read_all" not in PERMISSIONS[user["role"]]:
        store.audit(user["id"], "authorization_denied", document_id, {"action": "case_message"})
        raise HTTPException(403, "You are not allowed to access this case")
    return document


@app.get("/api/assignments")
def my_assignments(user: Annotated[dict[str, Any], Depends(user_from_token)]) -> list[dict[str, Any]]:
    if "read_all" not in PERMISSIONS[user["role"]]:
        raise HTTPException(403, "Only claim staff have assignments")
    items = store.all(
        "SELECT documents.*, users.display_name AS owner_name FROM documents JOIN users ON users.id=documents.owner_id WHERE documents.assigned_to=? ORDER BY documents.updated_at DESC",
        (user["id"],),
    )
    store.audit(user["id"], "assignments_view", "assignments", {"count": len(items)})
    return [present_document(item, include_trace=True) for item in items]


@app.post("/api/cases/{document_id}/assign")
def assign_case(document_id: str, payload: Assignment, user: Annotated[dict[str, Any], Depends(user_from_token)]) -> dict[str, Any]:
    if "read_all" not in PERMISSIONS[user["role"]]:
        raise HTTPException(403, "Only claim staff may claim a case")
    document = store.one("SELECT * FROM documents WHERE id=?", (document_id,))
    if not document:
        raise HTTPException(404, "Case not found")
    officer_id = payload.officer_id or user["id"]
    officer = store.one("SELECT * FROM users WHERE id=?", (officer_id,))
    if not officer or officer["role"] not in {"claim_officer", "claim_supervisor"}:
        raise HTTPException(400, "Cases can only be assigned to a claim officer or supervisor")
    if officer_id != user["id"] and user["role"] not in {"claim_supervisor", "system_admin"}:
        raise HTTPException(403, "Only supervisors may assign work to another officer")
    assigned = store.assign_to(document_id, officer_id)
    store.audit(user["id"], "case_assigned", document_id, {"officer_id": officer_id})
    return present_document(assigned, include_trace=True)  # type: ignore[arg-type]


@app.get("/api/documents/{document_id}/messages")
def case_messages(document_id: str, user: Annotated[dict[str, Any], Depends(user_from_token)]) -> list[dict[str, Any]]:
    document_for_user(document_id, user)
    messages = store.messages(document_id)
    store.audit(user["id"], "case_messages_view", document_id, {"count": len(messages)})
    return messages


@app.post("/api/documents/{document_id}/messages")
def send_case_message(document_id: str, payload: Message, user: Annotated[dict[str, Any], Depends(user_from_token)]) -> dict[str, Any]:
    document = document_for_user(document_id, user)
    is_staff = "read_all" in PERMISSIONS[user["role"]]
    recipient = document["owner_id"] if is_staff else "officer"
    message = store.add_message(document_id, user["id"], recipient, payload.body.strip())
    store.audit(user["id"], "case_message_sent", document_id, {"recipient": recipient})
    return message


@app.get("/api/audit")
def audit(user: Annotated[dict[str, Any], Depends(allowed("audit"))]) -> list[dict[str, Any]]:
    results = store.all("SELECT * FROM audit_events ORDER BY timestamp DESC LIMIT 100")
    store.audit(user["id"], "audit_view", "audit", {"count": len(results)})
    return results


if __name__ == "__main__":
    uvicorn.run("medishield_app.main:app", host="127.0.0.1", port=8000, reload=True)
