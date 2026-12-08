"""Image preprocessing utilities for scanned and photographed invoices.

Applies grayscale conversion, noise reduction, contrast enhancement,
rotation/deskew correction, and sharpening before OCR.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageOps


@dataclass
class PreprocessedImageResult:
    """Processed image ready for OCR along with quality diagnostics."""

    processed_pil: Image.Image
    original_pil: Image.Image
    width: int
    height: int
    blur_score: float
    deskew_angle: float
    is_low_resolution: bool
    is_blurry: bool
    preprocessing_steps: list[str]


def _estimate_skew_angle(binary_inv: np.ndarray) -> float:
    """Estimate small skew angle (-15 to +15 deg) via minAreaRect on text pixels."""
    coords = np.column_stack(np.where(binary_inv > 0))
    if len(coords) < 150:
        return 0.0
    # Sample up to 20k points for speed
    if len(coords) > 20000:
        idx = np.linspace(0, len(coords) - 1, 20000, dtype=int)
        coords = coords[idx]
    rect = cv2.minAreaRect(coords[:, ::-1].astype(np.float32))
    angle = rect[-1]
    if angle < -45:
        angle = 90 + angle
    elif angle > 45:
        angle = angle - 90
    if abs(angle) < 0.4 or abs(angle) > 15.0:
        return 0.0
    return float(angle)


def preprocess_image_for_ocr(image_bytes: bytes) -> PreprocessedImageResult:
    """Load an image, normalize EXIF orientation, enhance contrast, denoise, deskew, and sharpen."""
    steps: list[str] = []
    pil_orig = Image.open(io.BytesIO(image_bytes))
    pil_orig = ImageOps.exif_transpose(pil_orig)
    if pil_orig.mode != "RGB":
        pil_orig = pil_orig.convert("RGB")
        steps.append("converted_to_rgb")

    rgb = np.array(pil_orig)
    h, w = rgb.shape[:2]

    # 1. Upscale low-resolution images for better OCR character separation
    is_low_res = w < 1000 or h < 1000
    if w < 1200:
        scale = min(2.5, 1400.0 / max(1, w))
        rgb = cv2.resize(rgb, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        steps.append(f"upscaled_{scale:.2f}x")

    # 2. Grayscale conversion
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    steps.append("grayscale")

    # Blur assessment (Laplacian variance)
    blur_score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    is_blurry = blur_score < 60.0

    # 3. Noise reduction (bilateral / median preserving text edges)
    denoised = cv2.fastNlMeansDenoising(gray, None, h=10, templateWindowSize=7, searchWindowSize=21)
    steps.append("noise_reduction")

    # 4. Contrast enhancement via CLAHE
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    enhanced = clahe.apply(denoised)
    steps.append("contrast_clahe")

    # 5. Rotation / deskew correction
    _, thresh_inv = cv2.threshold(enhanced, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    angle = _estimate_skew_angle(thresh_inv)
    if abs(angle) >= 0.4:
        eh, ew = enhanced.shape[:2]
        center = (ew // 2, eh // 2)
        rot_mat = cv2.getRotationMatrix2D(center, angle, 1.0)
        enhanced = cv2.warpAffine(
            enhanced,
            rot_mat,
            (ew, eh),
            flags=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_REPLICATE,
        )
        steps.append(f"deskew_{angle:.2f}deg")

    # 6. Gentle unsharp masking / sharpening
    gaussian = cv2.GaussianBlur(enhanced, (0, 0), sigmaX=1.2)
    sharpened = cv2.addWeighted(enhanced, 1.45, gaussian, -0.45, 0)
    steps.append("sharpened")

    processed_pil = Image.fromarray(sharpened)
    return PreprocessedImageResult(
        processed_pil=processed_pil,
        original_pil=pil_orig,
        width=w,
        height=h,
        blur_score=round(blur_score, 2),
        deskew_angle=round(angle, 2),
        is_low_resolution=is_low_res,
        is_blurry=is_blurry,
        preprocessing_steps=steps,
    )
