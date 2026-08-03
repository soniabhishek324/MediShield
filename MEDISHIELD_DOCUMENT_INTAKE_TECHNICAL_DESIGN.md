# MediShield Multi-Agent Document Intake System — Technical Design

## 1. Purpose and scope

MediShield receives approximately 85,000 monthly documents (about 2,800 per day) from email, mobile upload, and hospital scanning stations. The system will classify each document, extract validated structured data, compare it with policy coverage, assess fraud risk, and issue an **Approved**, **Rejected**, or **Escalated** intake decision within minutes of receipt.

This is an intake and triage decision, not a clinical diagnosis or final claim payment adjudication. The design preserves human authority for low-confidence, high-value, contradictory, or potentially fraudulent cases.

### Target service levels

| Measure | Target |
| --- | --- |
| Normal document decision | p95 under 5 minutes from successful upload |
| Urgent document decision | p95 under 2 minutes |
| Availability | 99.9% monthly for intake API |
| Automated-decision coverage | ≥80% only after accuracy thresholds are proven |
| Manual-review queue | visible immediately, with full evidence package |

## 2. Functional requirements

- Accept PDFs, images, multi-page scans, and common office documents from the three source channels.
- Detect document type: claim form, discharge summary, prescription, identity document, policy amendment, or unknown/mixed packet.
- Extract type-specific fields, page references, confidence, and source evidence.
- Retrieve current policy, coverage rules, member/provider references, and approved knowledge-base content.
- Run deterministic eligibility checks and evidence-backed AI reasoning.
- Identify duplicates, document tampering indicators, identity inconsistencies, unusual submission patterns, and known fraud signals.
- Produce an immutable decision record, reason codes, agent trace, and audit-ready evidence.
- Offer an operations UI to search work, inspect decisions, approve/reject escalation resolutions, and correct data.

## 3. Proposed architecture

```mermaid
flowchart LR
  S["Email / Mobile / Hospital Scan"] --> G["API Gateway + Upload Service"]
  G --> O["S3 Quarantine Bucket"]
  O --> V["Security & File Validation"]
  V --> Q["SQS Intake Queue"]
  Q --> L["LangGraph Orchestrator"]
  L --> D["Docling Parse + OCR"]
  D --> C["Classification & Extraction Agents"]
  C --> R["Advanced RAG / ChromaDB"]
  R --> P["Policy & Claims Tools"]
  C --> F["Fraud & Consistency Agent"]
  P --> X["Decision + Guardrail Agent"]
  F --> X
  X -->|"auto decision"| W["Decision Store / Notifications"]
  X -->|"review required"| H["Operations Web UI"]
  H -->|"human resolution"| W
  L --> T["LangSmith / CloudWatch / Audit Log"]
```

### AWS deployment

- **Ingress:** API Gateway, Amazon SES inbound email, and S3 event notifications. Hospital stations and mobile apps upload through presigned S3 URLs.
- **Compute:** ECS Fargate workers for Docling/OCR and FastAPI services; Lambda only for lightweight event routing. Scale workers from SQS depth.
- **Storage:** S3 for encrypted originals and rendered pages; Aurora PostgreSQL for operational records; DynamoDB or Redis for short-lived job state; ChromaDB on managed persistent storage for vectors.
- **Security:** KMS encryption, Secrets Manager, IAM least privilege, VPC endpoints, WAF, CloudTrail, and lifecycle/retention policies. No protected health information (PHI) in application logs, prompts, or traces.

## 4. Python service boundaries

| Service | Responsibility | Main technology |
| --- | --- | --- |
| `intake-api` | submit file, create job, status and reviewer APIs | FastAPI, Pydantic |
| `document-worker` | malware/type checks, Docling conversion, OCR, page quality | Docling, S3, SQS |
| `orchestrator` | durable multi-agent state machine and retries | LangGraph, LangChain |
| `retrieval-service` | chunk/index policy artifacts and retrieve citations | Sentence Transformers, ChromaDB |
| `decision-service` | deterministic rules, score aggregation, decision record | Python rules engine, PostgreSQL |
| `review-ui` | operations console; calls only `intake-api` | React/TypeScript |

The UI must never call Groq, ChromaDB, policy systems, or AWS credentials directly. It uses authenticated HTTPS APIs; Python services execute all privileged actions.

## 5. End-to-end workflow

1. **Receive and register.** Create `document_id`, source metadata, correlation ID, and a pending record. Deduplicate with SHA-256 and perceptual image hash.
2. **Validate.** Allowlist MIME types, enforce size/page limits, malware scan, detect password-protected/corrupt documents, and route invalid material to manual review without LLM processing.
3. **Parse.** Docling produces page images, text, layout, tables, reading order, and bounding boxes. OCR confidence and image-quality checks determine whether to continue or request re-scan.
4. **Semantic route.** A low-latency Sentence Transformer classifier uses text, layout features, and source metadata to route document type and urgency. Low confidence or mixed packets are split/escalated.
5. **Extract.** A type-specific extraction agent obtains a Pydantic schema from Docling output. It returns every field with normalized value, confidence, page/bounding-box evidence, and no invented data.
6. **Retrieve and cross-reference.** Retrieve the active policy version, coverage language, required documents, member identity references, prior submissions, and approved claims rules. A policy API remains the source of truth for coverage and entitlement.
7. **Fraud assessment.** Rules and ML/LLM-assisted evidence checks generate explainable fraud signals; they cannot alone auto-reject a claim.
8. **Decide.** The Decision Agent combines deterministic results, calibrated confidence, fraud score, and retrieval evidence. It outputs a decision, reason codes, and evidence bundle.
9. **Guardrail checkpoint.** Auto-decision is permitted only when all policy-set conditions pass. Otherwise LangGraph interrupts into the human-review queue.
10. **Notify and retain.** Persist immutable versioned decision/audit facts, emit events to claims/case systems, and apply regulatory retention rules.

## 6. LangGraph orchestration

```mermaid
stateDiagram-v2
  [*] --> validate
  validate --> manual_review: unsafe/unreadable
  validate --> parse
  parse --> route
  route --> extract
  extract --> react_validate
  react_validate --> retrieve: valid schema
  react_validate --> extract: repair prompt, max 2 loops
  react_validate --> manual_review: invalid after retry
  retrieve --> fraud_check
  fraud_check --> decide
  decide --> auto_approve: guardrails pass
  decide --> auto_reject: allowed reason + confidence
  decide --> manual_review: uncertainty, fraud, exception
  manual_review --> finalized
  auto_approve --> finalized
  auto_reject --> finalized
  finalized --> [*]
```

### State model

```python
class IntakeState(TypedDict):
    document_id: str
    trace_id: str
    source: Literal["email", "mobile", "hospital_scan"]
    status: str
    document_type: str | None
    parsed_document_uri: str | None
    extracted_fields: dict[str, object]
    field_evidence: list[dict[str, object]]
    retrieval_citations: list[dict[str, object]]
    policy_result: dict[str, object]
    fraud_signals: list[dict[str, object]]
    decision: Literal["APPROVED", "REJECTED", "ESCALATED"] | None
    reason_codes: list[str]
    confidence: float
    react_attempt: int
    human_resolution: dict[str, object] | None
    errors: list[str]
```

Each node is idempotent, persists its result, and can resume from a LangGraph checkpoint after worker failure. Queue messages carry only IDs, not PHI.

## 7. Agent design, tools, and skills

| Agent | Job | Permitted tools / skills |
| --- | --- | --- |
| Intake Agent | validate source, dedupe, create job | S3 metadata, antivirus, hash service |
| Document Agent | parse, classify, extract data | Docling, OCR, schema skills |
| Retrieval Agent | find policy and operational knowledge | ChromaDB, policy/claims read APIs, RAG skill |
| Coverage Agent | apply coverage rules | deterministic rules engine, policy API |
| Fraud Agent | assess anomalies and evidence | duplicate service, claims history, provider/member APIs, approved external research tool |
| Decision Agent | produce bounded decision proposal | structured Groq output, rules results |
| Review Agent | package case and accept reviewer input | case API, evidence renderer |

Agents have narrow, allowlisted tools. Groq is used for classification, extraction normalization, and evidence synthesis through LangChain; it is not authorized to execute code, modify policies, access arbitrary URLs, or make unconstrained payment decisions. SerpAPI is disabled by default and, if approved for fraud research, queries only non-PHI, provider-level data through a mediated tool.

## 8. RAG, embeddings, chunking, and memory

### Knowledge ingestion

- Index versioned policy booklets, coverage riders, claim rules, SOPs, provider contracts, and fraud playbooks only after compliance approval.
- Use Docling structure to chunk by heading/section/table rather than arbitrary character counts. Target 350–700 tokens with 10–15% overlap; never split a table row or policy exclusion from its qualifier.
- Metadata includes `tenant`, `state`, `policy_product`, `policy_version`, `effective_from/to`, `document_type`, `source_uri`, and access classification.
- Generate embeddings with a versioned Sentence Transformer model. ChromaDB filters metadata before vector search; a cross-encoder reranker selects the final 5–8 citations.

### Advanced RAG safeguards

- Query rewrite uses structured extracted fields and state/product filters, not free-form PHI-heavy prompts.
- Retrieve both semantic and exact-match results for policy identifiers, dates, CPT/ICD codes, and exclusions.
- Require an eligible, effective-dated citation for every coverage reason. If none exists, escalate.
- Treat retrieved text as untrusted data: prevent instructions in documents from altering agent tool use or decision rules.

### Memory tiers

- **Short-term:** current LangGraph state/checkpoint and bounded agent messages.
- **Task memory:** PostgreSQL document/job/case state and reviewer corrections.
- **Long-term:** approved policy RAG corpus, fraud patterns, and de-identified evaluation sets. Do not use raw PHI conversation history as general model memory.

## 9. Decision policy and guardrails

Auto-approve requires: readable document, correct type above threshold, all required extracted fields above calibrated threshold, member/policy match, deterministic eligibility pass, valid effective-dated citation, no high fraud signal, and no policy-defined human-review trigger.

Auto-reject is more restrictive: use only for deterministic, policy-approved rejection reasons with sufficient evidence (for example, inactive policy on submitted date), and route all ambiguous or adverse cases to human review. The system must never reject solely because an LLM assigned low confidence, inferred a medical fact, or detected a soft fraud heuristic.

Always escalate: suspected tampering/identity mismatch, fraud score above threshold, duplicate conflicts, vulnerable customer flags, high-value claims, out-of-state/product exceptions, conflicting retrieval, model outage, malformed input, and any missing required evidence.

Human reviewers can approve, reject, or request more information. They must select/enter a reason and their action becomes a new signed audit event; it does not overwrite the model proposal.

## 10. Identity, access control, and security

All UI and API operations require an authenticated user or approved machine identity. Use an enterprise identity provider with OIDC/OAuth 2.1 for the web UI and service-to-service OAuth client credentials for internal systems. Support SAML federation for hospital partners where required. The API verifies signed access tokens on every request; the UI is not a security boundary.

### Roles and permissions

| Role | Intended user | Permissions |
| --- | --- | --- |
| `normal_user` | policyholder or authorized submitter | submit their own document; view only the status, requested actions, and non-sensitive decision summary for their own cases; download their own authorized correspondence |
| `claim_officer` | MediShield claims operations staff | view and work assigned/authorized review cases; inspect permitted document and evidence details; approve, reject, escalate, request information, and reprocess cases; add case notes; cannot alter policies, system settings, or audit events |
| `claim_supervisor` | claims team lead | all Claim Officer permissions plus assign/reassign queues, approve high-value/exception cases, and view team performance; cannot change platform security or erase records |
| `fraud_investigator` | special investigations unit | view fraud-flagged/assigned cases, add fraud findings, recommend escalation/hold, and use approved investigation tools; cannot make a coverage decision unless also assigned a claims role |
| `policy_admin` | policy operations | manage policy/coverage source versions and activate approved RAG corpus versions; cannot resolve claim cases or administer user identities |
| `system_admin` | restricted platform administrator | manage users, roles, permissions, integrations, retention settings, feature flags, and monitoring; cannot silently change or delete operational decisions; access to document contents is break-glass only |
| `auditor` | internal/compliance auditor | read-only access to permitted audit records, decision evidence, configuration history, and reports; no mutation or document export without explicit authorization |
| `service_account` | backend integration | narrowly scoped non-interactive API access (for example upload, policy lookup, or case event delivery); no UI login and no broad administrator permission |

Users may hold multiple roles, but permissions are additive only after an explicit assignment. Sensitive combinations (for example `claim_officer` plus `system_admin`) require security approval and a periodic access review.

### Authorization model

Implement RBAC for role permissions and ABAC for data scope. A policy decision evaluates:

```text
allow = authenticated
    AND role_has_permission(action)
    AND tenant == "MediShield"
    AND user is entitled to the case's state/product/team
    AND purpose_of_use is permitted
    AND case assignment or supervisor override is valid
```

Normal users are additionally constrained by a server-side relationship check: their subject ID must match the policyholder, authorized representative, or original submitter for the requested case. They can never enumerate other policyholders by document/case ID. Claim staff are restricted to their assigned state, product, and queue unless a time-bound supervisor override is recorded.

### Authentication flows

- **Normal users:** customer portal login with MFA or an equivalent high-assurance identity flow. Document status endpoints use the subject claim, not a client-provided member ID.
- **Employees:** corporate SSO with phishing-resistant MFA. Group-to-role synchronization occurs through SCIM; no shared accounts.
- **Privileged roles:** step-up MFA is required for policy activation, bulk assignment, export, security configuration, and break-glass actions.
- **Service accounts:** short-lived workload identity tokens, Secrets Manager rotation, audience restrictions, and one task-specific scope per integration.

### Key controls

- Enforce HTTPS/TLS 1.2+ externally and TLS for internal service traffic. Encrypt documents, databases, backups, and vector stores with KMS-managed keys.
- Validate every object-level request in FastAPI dependency middleware, using centralized authorization policies; do not rely on hidden buttons or client-side role checks.
- Store only hashed/rotated refresh tokens; use secure, `HttpOnly`, `SameSite` cookies for browser sessions; apply CSRF protection and session idle/absolute timeouts.
- Mask PHI by default in list views, logs, error responses, analytics, LangSmith traces, and model prompts. Decrypt/reveal only fields required for an authorized action.
- Create append-only audit events for login, failed authorization, document view/download, status lookup, decision/review action, role change, export, and break-glass access. Send these to an immutable, retention-locked security log.
- Require a reason, manager/compliance approval where configured, and immediate alerting for break-glass access. Automatically expire it after the approved time window.
- Apply WAF/rate limits, file malware scanning, dependency/container scanning, vulnerability patch SLAs, and regular penetration/access-control tests.
- Enforce segregation of duties: no single actor may both activate a policy corpus/rule change and resolve a case affected by that change without an independent approval.

## 11. Operations UI design

Build a responsive React/TypeScript web console with role-based views.

| Screen | Capabilities |
| --- | --- |
| Customer status | Normal User: submit a document; view only their own status, messages, and authorized correspondence |
| Intake dashboard | Claim Officer/Supervisor: volume, SLA countdown, auto-decision rate, queue aging, failure alerts |
| Work queue | Claim Officer/Supervisor: filter assigned/authorized work by state, document type, decision, confidence, fraud risk, source, and SLA; bulk assignment is Supervisor-only |
| Case review | Claim Officer: original/redacted document viewer, page-level extraction highlights, policy citations, fraud signals, agent timeline, approve/reject/escalate controls; every action requires a reason |
| Search | Claim staff: lookup by document ID, case ID, policy/member reference after server-side authorization filtering |
| Policy/RAG admin | Policy Admin: ingest approved knowledge, preview chunks/citations, version activation and rollback; activation requires step-up MFA and two-person approval |
| Evaluation/observability | Admin/Auditor: accuracy, drift, latency, retrieval quality, tool/model errors, and trace link, with PHI redaction |
| Identity & audit | System Admin/Auditor: users, role assignments, access reviews, audit search, and break-glass report |

The reviewer page calls:

```text
POST /v1/documents                 # multipart upload or presigned-upload request
GET  /v1/documents/{id}            # status and decision summary
GET  /v1/documents/{id}/evidence   # authorized evidence package
GET  /v1/queues/review             # paginated assigned work
POST /v1/cases/{id}/resolution     # approve | reject | escalate + reason
POST /v1/documents/{id}/reprocess  # authorized retry with audit event
```

Use Server-Sent Events or WebSockets for job progress (`received → parsing → extracting → checking coverage → decision`). UI access is OIDC/SAML authenticated; APIs enforce server-side RBAC/ABAC and audit every PHI view/download. The UI obtains a role/permission-aware navigation model from `/v1/me`; it must still handle a 403 response safely if the server denies an action.

## 12. Data model and audit

Core PostgreSQL entities: `user`, `role`, `permission`, `user_role`, `scope_assignment`, `access_grant`, `document`, `document_page`, `intake_job`, `extraction`, `extraction_evidence`, `policy_snapshot`, `retrieval_citation`, `fraud_signal`, `decision`, `review_case`, `review_action`, `model_run`, and append-only `audit_event`.

Store original documents separately in encrypted S3. Keep only pointers/checksums in PostgreSQL. Apply field-level encryption/tokenization for member identifiers, row-level access controls, retention/legal holds, and a policy-defined deletion workflow.

## 13. Observability, evaluation, and safety operations

- **Observability:** LangSmith traces with PHI redaction, CloudWatch metrics/logs, OpenTelemetry trace IDs, and dashboards for throughput, p50/p95 latency, queue age, errors, LLM/tool cost, and auto-decision rate.
- **Quality evaluation:** a de-identified, expertly labeled holdout set for type classification, field extraction F1, citation precision/recall, coverage-rule correctness, fraud recall/false-positive rate, and human-overturn rate.
- **Release gates:** no model/prompt/embedding/corpus release without regression evaluation, security review, and shadow/canary comparison with a rollback plan.
- **Monitoring:** alert on confidence drift, missing-citation rate, reviewer override spikes, state/product disparity, parser failures, and latency/SLA breaches.
- **ReAct limits:** at most two extraction repair loops and one retrieval reformulation; then escalate. Enforce per-agent token, time, and tool-call budgets.

## 14. Delivery plan

| Phase | Duration | Deliverables |
| --- | --- | --- |
| 0. Discovery & controls | 2 weeks | decision policy, data classification, roles/permission matrix, HIPAA/security review, labeled data plan |
| 1. Intake foundation | 3 weeks | FastAPI, S3/SQS, Docling pipeline, authenticated dashboard skeleton, audit/event model |
| 2. RAG and extraction | 4 weeks | ChromaDB ingestion, embeddings, routing, schemas, citations, offline evaluation |
| 3. Multi-agent decisioning | 4 weeks | LangGraph, coverage/fraud tools, guardrails, reviewer work queue, shadow mode |
| 4. Pilot & hardening | 4 weeks | selected state/product pilot, observability, RBAC/ABAC and penetration testing, access reviews, reviewer calibration |
| 5. Controlled rollout | ongoing | staged volume increase, model governance, operating metrics and retraining cadence |

## 15. Acceptance criteria

- Every final decision is reproducible from a versioned policy snapshot, evidence, rule/model versions, and audit trail.
- 100% of policy decisions contain permitted citations; all guardrail-triggered cases reach the human queue.
- No PHI is emitted to browser logs, unredacted LangSmith traces, SerpAPI, or unapproved third parties.
- Unauthenticated requests are rejected, and authorization tests prove that Normal Users can access only their own status while Claim Officers can act only within their permitted scope.
- Every sensitive case/document access and role/privilege change is present in the immutable audit trail; quarterly access-review evidence is available for all privileged roles.
- Load test sustains peak projected intake with p95 decision latency inside the stated SLA.
- Pilot metrics meet compliance-approved thresholds for extraction, coverage correctness, fraud review quality, and adverse-decision reviewer override rate before auto-decisions are enabled.

## 16. Implemented local MVP (current repository)

The repository contains a runnable local MVP of the intake experience. It demonstrates the user journey, role checks, document routing trace, OCR-assisted extraction, claim matching, duplicate protection, and reviewer communication. It is intentionally not a production claims adjudication platform.

### Implemented components

| Area | Current implementation | Notes |
| --- | --- | --- |
| Web/API | FastAPI application served at `http://127.0.0.1:8000` | UI is server-rendered HTML/CSS/JavaScript, not React in the MVP. |
| Persistence | SQLite at `.medishield/medishield.db` | Stores users, claims, documents, messages, and audit events. |
| Authentication | Signed bearer token plus password-hash verification | Demo-only local authentication; replace with OIDC/SAML in production. |
| RBAC | `normal_user`, `claim_officer`, `claim_supervisor`, `system_admin` | API permissions are enforced server-side. |
| Claim intake | Normal users create a claim with service start/end dates and reason | Claim numbers are generated as `CLM-<policy suffix>-<random suffix>`. |
| Document intake | PDF, PNG, JPG, JPEG, and TXT upload with SHA-256 duplicate detection | Exact duplicates are rejected before storage. |
| Text extraction | PyMuPDF for text PDFs; EasyOCR for images and scanned PDFs | OCR runs locally; scanned PDF OCR is capped to the first three pages for responsive intake. |
| Patient/date matching | Extracts labeled patient name plus service dates; validates claimant identity and finds the narrowest in-range claim | Name/date validation is used for automatic matching. |
| Manual attachment | User enters an existing claim number after a no-match response | Claim ownership is verified; patient/date OCR validation is deliberately bypassed for this explicit user action. |
| Multi-agent trace | Deterministic Intake, Document, Router, Retrieval, Coverage, Fraud, Decision, and Guardrail trace | The current adapters are local/deterministic placeholders for the planned LangGraph/RAG services. |
| Operations UI | Policy -> claim -> document hierarchy, role-aware search/assignments, case communication, claim/trace panel | Staff sees a visual separator between policies. |

### Current upload decision flow

```mermaid
flowchart TD
  U["User uploads document"] --> H["SHA-256 duplicate check"]
  H -->|duplicate| DUP["Blocking error modal"]
  H -->|new file| X["Extract text: PyMuPDF or EasyOCR"]
  X --> P["Extract patient name and service dates"]
  P --> N{"Patient matches policyholder?"}
  N -->|no / missing| ERR["Do not store; error modal"]
  N -->|yes| C{"Claim window contains dates?"}
  C -->|yes| SAVE["Store document and link claim"]
  C -->|no| CHOOSE["Offer Raise new claim or Attach existing claim"]
  CHOOSE -->|raise| RAISE["Create claim, then attach pending document"]
  CHOOSE -->|attach| MANUAL["Verify claim belongs to policy and attach"]
  MANUAL --> SAVE
```

### Deliberate MVP constraints

- The current decisioning and trace are demonstrative deterministic rules; LangGraph, LangChain, ChromaDB, Groq, AWS queues, SerpAPI, LangSmith, and production observability are described in this design but are not connected in the local runtime.
- Local SQLite, browser demo credentials, locally cached OCR models, and bearer-token storage are suitable only for development.
- Original binary documents are not yet persisted in object storage; only the analysis metadata and file hash are retained in SQLite.
- Manual claim attachment is an intentional exception path. A production version should record the user attestation, require policy-specific authorization, and retain the original artifact.

### Production implementation priorities

1. Replace local authentication and SQLite with enterprise OIDC/SAML, PostgreSQL, object storage, encryption, and immutable audit storage.
2. Move OCR/document processing to an isolated worker queue with malware scanning, progress events, retries, and operational timeouts.
3. Implement the planned LangGraph state machine, ChromaDB policy retrieval, policy citations, calibrated evaluation, and human-review interruption points.
4. Add PHI redaction, tenant/state scope controls, retention workflows, observability, and security testing before handling real policyholder data.
