"""OCR engine supporting Tesseract OCR with automatic local RapidOCR fallback.

Distinguishes clearly between OCR success, partial OCR, and unreadable documents.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from PIL import Image

try:
    import pytesseract
    from pytesseract import Output as TesseractOutput
except Exception:  # pragma: no cover
    pytesseract = None
    TesseractOutput = None

try:
    from rapidocr_onnxruntime import RapidOCR
except Exception:  # pragma: no cover
    RapidOCR = None  # type: ignore[misc, assignment]


_RAPID_OCR_INSTANCE: Any = None


def _get_rapid_ocr() -> Any:
    global _RAPID_OCR_INSTANCE
    if _RAPID_OCR_INSTANCE is None and RapidOCR is not None:
        _RAPID_OCR_INSTANCE = RapidOCR()
    return _RAPID_OCR_INSTANCE


def is_tesseract_available() -> bool:
    """Return True if the tesseract binary is installed and callable."""
    if pytesseract is None:
        return False
    return shutil.which("tesseract") is not None


@dataclass
class OCRPageResult:
    """Structured OCR output and quality diagnostics for a single page/image."""

    text: str
    mean_confidence: float
    word_count: int
    engine_used: str
    status: str  # "ocr_success" | "ocr_partial" | "unreadable"
    warnings: list[str] = field(default_factory=list)


def _classify_ocr_status(text: str, mean_conf: float, word_count: int) -> str:
    alnum_chars = sum(1 for c in text if c.isalnum())
    if alnum_chars < 15 or word_count < 3:
        return "unreadable"
    if mean_conf < 55.0 or word_count < 12 or alnum_chars < 60:
        return "ocr_partial"
    return "ocr_success"


def run_ocr_on_image(
    processed_pil: Image.Image,
    original_pil: Image.Image | None = None,
) -> OCRPageResult:
    """Run OCR using Tesseract if available, else RapidOCR ONNX fallback."""
    warnings: list[str] = []

    if is_tesseract_available() and pytesseract is not None and TesseractOutput is not None:
        try:
            data = pytesseract.image_to_data(
                processed_pil,
                output_type=TesseractOutput.DICT,
                config="--oem 3 --psm 6",
            )
            words: list[str] = []
            confs: list[float] = []
            lines: dict[tuple[int, int, int], list[str]] = {}
            n = len(data.get("text", []))
            for i in range(n):
                txt = (data["text"][i] or "").strip()
                conf_raw = data["conf"][i]
                try:
                    conf = float(conf_raw)
                except (TypeError, ValueError):
                    conf = -1.0
                if txt:
                    words.append(txt)
                    if conf >= 0:
                        confs.append(conf)
                    key = (
                        int(data.get("block_num", [0])[i]),
                        int(data.get("par_num", [0])[i]),
                        int(data.get("line_num", [0])[i]),
                    )
                    lines.setdefault(key, []).append(txt)

            assembled = "\n".join(" ".join(tokens) for _, tokens in sorted(lines.items()))
            if not assembled.strip():
                assembled = pytesseract.image_to_string(processed_pil, config="--oem 3 --psm 6")
            mean_conf = float(sum(confs) / len(confs)) if confs else 0.0
            status = _classify_ocr_status(assembled, mean_conf, len(words))
            if status != "ocr_success":
                warnings.append(
                    f"Tesseract OCR returned {status} (mean confidence {mean_conf:.1f}%, {len(words)} tokens)."
                )
            return OCRPageResult(
                text=assembled.strip(),
                mean_confidence=round(mean_conf, 2),
                word_count=len(words),
                engine_used="tesseract",
                status=status,
                warnings=warnings,
            )
        except Exception as exc:
            warnings.append(f"Tesseract failed ({exc}); attempting fallback OCR engine.")

    # Fallback: RapidOCR (pure Python ONNX runtime, works offline without Tesseract binary)
    engine = _get_rapid_ocr()
    if engine is not None:
        target_img = original_pil if original_pil is not None else processed_pil
        arr = np.array(target_img.convert("RGB"))
        result, _ = engine(arr)
        # If very few detections on original, retry on preprocessed grayscale image
        if not result or len(result) < 3:
            arr_proc = np.array(processed_pil.convert("RGB"))
            result_proc, _ = engine(arr_proc)
            if result_proc and len(result_proc) > len(result or []):
                result = result_proc

        if result:
            # Sort detections top-to-bottom, left-to-right and group into visual lines
            boxes_items = []
            for item in result:
                box, txt, score = item[0], str(item[1]).strip(), float(item[2])
                y_center = sum(pt[1] for pt in box) / 4.0
                x_left = min(pt[0] for pt in box)
                boxes_items.append((y_center, x_left, txt, score))

            boxes_items.sort(key=lambda r: (round(r[0] / 14.0), r[1]))
            line_groups: list[list[tuple[float, str]]] = []
            last_y: float | None = None
            for y_c, x_l, txt, _ in boxes_items:
                if last_y is None or abs(y_c - last_y) > 14.0:
                    line_groups.append([(x_l, txt)])
                    last_y = y_c
                else:
                    line_groups[-1].append((x_l, txt))

            lines_out = []
            for grp in line_groups:
                grp.sort(key=lambda g: g[0])
                lines_out.append(" ".join(t for _, t in grp))

            assembled = "\n".join(lines_out)
            confs = [s * 100.0 for _, _, _, s in boxes_items]
            words = assembled.split()
            mean_conf = float(sum(confs) / len(confs)) if confs else 0.0
            status = _classify_ocr_status(assembled, mean_conf, len(words))
            if not is_tesseract_available():
                warnings.append(
                    "Tesseract binary not detected on system PATH; used local RapidOCR engine."
                )
            if status != "ocr_success":
                warnings.append(
                    f"OCR quality was limited ({status}: mean confidence {mean_conf:.1f}%, {len(words)} words)."
                )
            return OCRPageResult(
                text=assembled.strip(),
                mean_confidence=round(mean_conf, 2),
                word_count=len(words),
                engine_used="rapidocr_fallback",
                status=status,
                warnings=warnings,
            )

    return OCRPageResult(
        text="",
        mean_confidence=0.0,
        word_count=0,
        engine_used="none",
        status="unreadable",
        warnings=["No OCR engine (Tesseract or RapidOCR) is available in this environment."],
    )
