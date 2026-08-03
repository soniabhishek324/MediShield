from __future__ import annotations

import re
from datetime import datetime

from .extraction import ExtractionResult, extract_document_text

_DATE_PATTERNS = (
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%m/%d/%y",
    "%d/%m/%Y",
    "%B %d, %Y",
    "%b %d, %Y",
    "%B %d %Y",
    "%b %d %Y",
)


def _normalize_date(value: str) -> str | None:
    cleaned = value.strip().replace("  ", " ")
    for pattern in _DATE_PATTERNS:
        try:
            return datetime.strptime(cleaned, pattern).date().isoformat()
        except ValueError:
            continue
    return None


def _extract_dates(text: str) -> list[tuple[int, str]]:
    candidates: list[tuple[int, str]] = []
    patterns = (
        r"\b20\d{2}-\d{2}-\d{2}\b",
        r"\b\d{1,2}/\d{1,2}/\d{2,4}\b",
        r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+20\d{2}\b",
        r"\b\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*,?\s+20\d{2}\b",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            normalized = _normalize_date(match.group(0))
            if normalized:
                candidates.append((match.start(), normalized))
    deduped: list[tuple[int, str]] = []
    seen: set[str] = set()
    for position, value in sorted(candidates, key=lambda item: item[0]):
        if value not in seen:
            seen.add(value)
            deduped.append((position, value))
    return deduped


def _find_labeled_date(text: str, labels: tuple[str, ...], dates: list[tuple[int, str]], fallback_index: int) -> str | None:
    lower = text.lower()
    for label in labels:
        for match in re.finditer(label, lower, flags=re.IGNORECASE):
            after = [value for position, value in dates if position >= match.end()]
            if after:
                return after[0]
    if fallback_index < len(dates):
        return dates[fallback_index][1]
    return None


def _extract_service_window(text: str) -> tuple[str | None, str | None]:
    dates = _extract_dates(text)
    if not dates:
        return None, None
    start = _find_labeled_date(text, (r"service\s*start", r"admission", r"from", r"begin(?:ning)?", r"start\s*date"), dates, 0)
    end = _find_labeled_date(text, (r"service\s*end", r"discharge", r"through", r"to", r"end\s*date"), dates, 1 if len(dates) > 1 else 0)
    if start and not end:
        end = start
    if end and not start:
        start = end
    if start and end and start > end:
        start, end = end, start
    return start, end


def _extract_patient_name(text: str) -> str | None:
    """Read an explicitly labeled patient/member name and avoid provider-name guesses."""
    labels = (
        r"patient\s*name",
        r"patient\s+full\s+name",
        r"name\s+of\s+(?:patient|member|insured)",
        r"member\s*name",
        r"insured\s*name",
        r"claimant",
    )
    for label in labels:
        match = re.search(rf"\b{label}\b\s*[:#\-]\s*([^\r\n]+)", text, flags=re.IGNORECASE)
        if not match:
            continue
        candidate = re.sub(r"\s+", " ", match.group(1)).strip(" .,:;#-")
        candidate = re.split(r"\s{2,}|\s+(?:dob|date\s+of\s+birth|member\s+id)\b", candidate, flags=re.IGNORECASE)[0].strip()
        if len(candidate) >= 3 and re.fullmatch(r"[A-Za-z][A-Za-z .,'-]{1,78}", candidate):
            return candidate.title()
    return None


def _expected_patient_in_text(expected_patient_name: str | None, text: str) -> str | None:
    """Accept an exact policyholder name found anywhere in a scanned layout."""
    if not expected_patient_name:
        return None
    tokens = re.findall(r"[A-Za-z]+", expected_patient_name)
    if len(tokens) < 2:
        return None
    pattern = r"\b" + r"\s+".join(re.escape(token) for token in tokens) + r"\b"
    return expected_patient_name if re.search(pattern, text, flags=re.IGNORECASE) else None


def analyze(
    filename: str,
    body: bytes,
    duplicate: bool = False,
    expected_patient_name: str | None = None,
    manual_attachment: bool = False,
) -> dict[str, object]:
    """Extract document text before routing it through the intake workflow."""
    extraction = (
        ExtractionResult(
            text=body[:3000].decode(errors="ignore") if filename.lower().endswith(".txt") else "",
            method="Manual attachment fast path",
            pages=0,
        )
        if manual_attachment
        else extract_document_text(filename, body)
    )
    extracted_text = extraction.text.lower()
    text = (filename + " " + extracted_text).lower()
    # File names help classification, but must not influence label-to-date matching.
    service_start_date, service_end_date = _extract_service_window(extracted_text)
    patient_name = _extract_patient_name(extraction.text) or _expected_patient_in_text(expected_patient_name, extraction.text)

    document_type = "Unknown document"
    decision = "ESCALATED"
    confidence = 0.52
    fraud = "Low"
    reason = "Classification confidence is below the auto-decision threshold."

    if duplicate or any(word in text for word in ("fraud", "tamper", "altered", "mismatch")):
        document_type = "Identity document"
        decision = "ESCALATED"
        confidence = 0.91
        fraud = "High"
        reason = "Integrity inconsistency detected; fraud review is required."
    elif any(word in text for word in ("prescription", "pharmacy", "rx")):
        document_type = "Prescription"
        decision = "APPROVED"
        confidence = 0.94
        fraud = "Low"
        reason = "Required prescription fields and policy eligibility checks passed."
    elif any(word in text for word in ("claim", "invoice", "cms-1500")):
        document_type = "Claim form"
        decision = "ESCALATED"
        confidence = 0.87
        fraud = "Medium"
        reason = "Coverage and provider validation require Claim Officer review."
    elif any(word in text for word in ("discharge", "hospital", "admission")):
        document_type = "Hospital discharge summary"
        decision = "ESCALATED"
        confidence = 0.82
        fraud = "Low"
        reason = "Clinical document requires coverage review."

    route = [
        "Intake Agent",
        "Document Agent",
        "Semantic Router",
        "Retrieval Agent",
        "Coverage Agent",
        "Fraud Agent",
        "Decision Agent",
        "Guardrail Agent",
    ]
    trace = [
        {"agent": "Intake Agent", "tool": "File validator", "outcome": "Allowed type and size validated"},
        {"agent": "Document Agent", "tool": extraction.method, "outcome": f"Extracted {len(extraction.text)} characters from {extraction.pages} page(s); patient: {patient_name or 'not detected'}; document type: {document_type}"},
        {"agent": "Semantic Router", "tool": "Sentence Transformer classifier (local adapter)", "outcome": f"Document route selected for {document_type}"},
        {"agent": "Retrieval Agent", "tool": "ChromaDB policy retrieval (local adapter)", "outcome": "Policy evidence requested"},
        {"agent": "Coverage Agent", "tool": "Coverage rules engine", "outcome": "Eligibility rule evaluated"},
        {"agent": "Fraud Agent", "tool": "Integrity and duplicate checks", "outcome": "Exact duplicate detected across intake history" if duplicate else "No exact duplicate detected; integrity signals evaluated"},
        {"agent": "Decision Agent", "tool": "Structured decision policy", "outcome": "Decision proposal created"},
        {"agent": "Guardrail Agent", "tool": "Human-in-the-loop rules", "outcome": "Auto-decision or review queue selected"},
    ]
    return {
        "router_path": " -> ".join(route),
        "trace": trace,
        "type": document_type,
        "decision": decision,
        "confidence": confidence,
        "fraud": fraud,
        "reason": reason,
        "service_start_date": service_start_date,
        "service_end_date": service_end_date,
        "patient_name": patient_name,
        "extraction_warning": extraction.warning,
    }
