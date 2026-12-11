"""Reading a screenshot or photo that someone uploads.

Two things can hide a scam link in an image: a QR code (parking-meter
stickers, fake delivery notes) and text (a screenshot of a WhatsApp or SMS
message). Both are read in memory; the image itself is never stored.

OCR_PROVIDER picks the text reader:
  tesseract  local, open source (docker compose and CI)
  textract   Amazon Textract DetectDocumentText (in AWS)
  none       QR codes only
"""
from __future__ import annotations

import io
import os

import zxingcpp
from PIL import Image, ImageOps

from scamshield_common import aws, obs

OCR_PROVIDER = os.environ.get("OCR_PROVIDER", "tesseract")
MAX_SIDE = 2400  # px; bigger phone photos are scaled down before reading
MAX_PIXELS = 40_000_000

Image.MAX_IMAGE_PIXELS = MAX_PIXELS  # refuse decompression bombs

_textract = None


class BadImage(ValueError):
    pass


def load(data: bytes) -> Image.Image:
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as e:  # Pillow raises many types for broken files
        raise BadImage("That file isn't an image we can read.") from e
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    return img


def qr_texts(img: Image.Image) -> list[str]:
    with obs.subsegment("qr_decode"):
        found = zxingcpp.read_barcodes(img, formats=zxingcpp.BarcodeFormat.QRCode)
    return [r.text for r in found if r.text]


def ocr_text(img: Image.Image, data: bytes) -> str:
    if OCR_PROVIDER == "none":
        return ""
    with obs.subsegment("ocr"):
        if OCR_PROVIDER == "textract":
            return _textract_text(img)
        import pytesseract  # local only; the AWS image doesn't need it
        return pytesseract.image_to_string(img, timeout=20)


def _textract_text(img: Image.Image) -> str:
    global _textract
    if _textract is None:
        _textract = aws.client("textract")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)  # Textract's sync API takes up to 10 MB
    resp = _textract.detect_document_text(Document={"Bytes": buf.getvalue()})
    return "\n".join(b["Text"] for b in resp.get("Blocks", []) if b.get("BlockType") == "LINE")


def read(data: bytes) -> dict:
    """Returns {"qr": [...], "text": "..."} for an uploaded image."""
    img = load(data)
    qrs = qr_texts(img)
    text = ocr_text(img, data)
    obs.metric("ImagesRead", 1, Found="qr" if qrs else ("text" if text.strip() else "nothing"))
    return {"qr": qrs, "text": text.strip()}
