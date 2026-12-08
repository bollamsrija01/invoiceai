"""AI-powered structured invoice extraction using Google Gemini with strict Pydantic validation.

Never invents missing fields, retries safely on malformed JSON, and clearly labels
fallback to deterministic local extraction when no API key is available or AI fails.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from pydantic import ValidationError

from src.config import AppConfig
from src.extraction.deterministic_extractor import extract_invoice_deterministic
from src.extraction.pdf_processor import DocumentProcessingResult
from src.extraction.schemas import StructuredInvoicePayload

try:
    from google import genai
    from google.genai import types as genai_types
except Exception:  # pragma: no cover
    genai = None  # type: ignore[assignment]
    genai_types = None  # type: ignore[assignment]


EXTRACTION_SYSTEM_PROMPT = """You are an expert financial document extraction assistant for a City Council Accounts Department.

STRICT RULES:
1. Extract ONLY information explicitly supported by the provided invoice text.
2. Preserve original numeric values accurately (do not recalculate totals to "fix" discrepancies).
3. If any field is missing or not present in the document, return null for its value and evidence.
4. NEVER invent, guess, or fabricate invoice numbers, dates, vendor names, amounts, or line items.
5. For every non-null field, provide a verbatim `evidence` snippet copied from the document text and the 1-based `page` number.
6. Set `ambiguous: true` and note details in `ambiguities` if text is distorted, conflicting, or uncertain.
7. Format `invoice_date` and `due_date` as ISO YYYY-MM-DD only when unambiguous; otherwise preserve the raw string and mark `ambiguous: true`.
8. Return valid JSON matching the exact requested schema.
"""


@dataclass
class ExtractionExecutionResult:
    """Result of running structured extraction (AI or local deterministic)."""

    payload: StructuredInvoicePayload
    mode_used: str  # "ai_gemini" | "local_deterministic"
    schema_valid: bool
    retries_used: int = 0
    warnings: list[str] = field(default_factory=list)


def safe_parse_invoice_json(raw_text: str) -> StructuredInvoicePayload:
    """Safely parse and validate raw LLM JSON text against StructuredInvoicePayload."""
    cleaned = raw_text.strip()
    # Strip markdown code fences if present
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    cleaned = cleaned.strip()

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        # Attempt to locate the outermost JSON object
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            data = json.loads(cleaned[start : end + 1])
        else:
            raise

    return StructuredInvoicePayload.model_validate(data)


def extract_invoice_structured(
    doc_result: DocumentProcessingResult,
    processing_mode: str = "local",
    gemini_model: str = "gemini-2.5-flash",
    max_retries: int = 2,
) -> ExtractionExecutionResult:
    """Run structured extraction in either local deterministic mode or AI-assisted Gemini mode."""
    warnings: list[str] = []

    if doc_result.extraction_status == "unreadable" or not doc_result.combined_text.strip():
        return ExtractionExecutionResult(
            payload=StructuredInvoicePayload(
                ambiguities=["Document text is unreadable or empty; no fields extracted."]
            ),
            mode_used="local_deterministic",
            schema_valid=True,
            warnings=["Document is unreadable; extraction skipped to prevent fabricated values."],
        )

    want_ai = processing_mode == "ai"
    api_key = AppConfig.get_gemini_api_key()

    if want_ai and not api_key:
        warnings.append(
            "External AI mode was selected, but GEMINI_API_KEY is not configured. "
            "Executed clearly labelled Local Deterministic extraction instead."
        )
        want_ai = False

    if want_ai and genai is None:
        warnings.append(
            "google-genai package is unavailable. Executed Local Deterministic extraction instead."
        )
        want_ai = False

    if not want_ai:
        payload = extract_invoice_deterministic(doc_result)
        return ExtractionExecutionResult(
            payload=payload,
            mode_used="local_deterministic",
            schema_valid=True,
            warnings=warnings,
        )

    # External AI-assisted extraction with controlled retry loop
    client = genai.Client(api_key=api_key)
    prompt = (
        f"{EXTRACTION_SYSTEM_PROMPT}\n\n"
        "INVOICE DOCUMENT TEXT:\n"
        f"{doc_result.combined_text[:30000]}"
    )

    last_error: str = ""
    for attempt in range(max_retries + 1):
        try:
            call_prompt = prompt
            if attempt > 0 and last_error:
                call_prompt += (
                    f"\n\nPREVIOUS RESPONSE FAILED VALIDATION ({last_error}). "
                    "Return ONLY strictly valid JSON conforming to the schema."
                )

            response = client.models.generate_content(
                model=gemini_model,
                contents=call_prompt,
                config=genai_types.GenerateContentConfig(
                    temperature=0.0,
                    response_mime_type="application/json",
                    response_schema=StructuredInvoicePayload,
                ),
            )
            raw_out = getattr(response, "text", "") or ""
            payload = safe_parse_invoice_json(raw_out)
            return ExtractionExecutionResult(
                payload=payload,
                mode_used="ai_gemini",
                schema_valid=True,
                retries_used=attempt,
                warnings=warnings,
            )
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            continue
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            break

    # Safe fallback to deterministic extraction (never pretend LLM succeeded)
    warnings.append(
        f"External AI extraction failed after retries ({last_error}). "
        "Fell back to Local Deterministic extraction."
    )
    fallback_payload = extract_invoice_deterministic(doc_result)
    return ExtractionExecutionResult(
        payload=fallback_payload,
        mode_used="local_deterministic",
        schema_valid=False,
        retries_used=max_retries,
        warnings=warnings,
    )
