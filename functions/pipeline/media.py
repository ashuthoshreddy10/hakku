"""Turn one sealed evidence file into the image inputs the vision model reads.

Screenshots (JPEG, PNG, WebP) are checked against their declared type by their first bytes,
decoded with Pillow to prove they are real images, and only downscaled when they are larger
than the model needs. PDFs are rendered page by page, in order, with pypdfium2 (BSD-3-Clause /
Apache-2.0; PDFium is BSD-3-Clause), at a bounded resolution and page count. A PDF that cannot be
read safely (encrypted, damaged, too many pages, too large once rendered) raises MediaError; the
extract step then marks that file for manual entry with the reason. Nothing is ever truncated
silently: either every page is sent, or none is and the rider types the facts.

The stored evidence object is never changed; only the copy sent to the model is resized.
Limits come from the environment so they can be tuned per stage without a code change.
"""
from __future__ import annotations

import io
import os

from hakku_store.evidence import sniff

MIME = {"jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
FORMAT_OF = {v: k for k, v in MIME.items()}
MB = 1024 * 1024


def _int_env(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.environ.get(name, default))
    except ValueError:
        return default
    return min(max(value, low), high)


def limits() -> dict:
    """Current limits. Read on each call so tests and stages can change them."""
    return {
        "pdf_max_pages": _int_env("PDF_MAX_PAGES", 5, 1, 20),
        "pdf_render_dpi": _int_env("PDF_RENDER_DPI", 150, 72, 300),
        # Longest side sent to the model. Text in a phone screenshot or an A4 page stays legible,
        # and the number of image tokens per page (cost) stays bounded.
        "max_side": _int_env("IMAGE_MAX_SIDE", 1600, 512, 4096),
        # Per image, before base64. Base64 adds a third, so 3 MB of image is 4 MB in the request.
        "max_image_bytes": _int_env("IMAGE_MAX_BYTES", 3 * MB, 256 * 1024, 8 * MB),
        # All images of one file together, before base64; the model client enforces the
        # request-size limit on the final JSON body as well.
        "max_total_bytes": _int_env("IMAGES_MAX_TOTAL_BYTES", 5 * MB, 512 * 1024, 16 * MB),
    }


# Refuse images that would decode to more pixels than this (a decompression bomb); a 48 MP
# phone photo is still accepted and then downscaled.
MAX_PIXELS = 50_000_000


class MediaError(ValueError):
    """The file cannot be prepared for the model. The message is safe to store and show."""


def _image():
    from PIL import (
        Image,  # imported only by the extract step, not by every function on the layer
    )
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    return Image


def _encode(img, fmt: str) -> bytes:
    out = io.BytesIO()
    if fmt == "jpeg":
        img.convert("RGB").save(out, "JPEG", quality=85, optimize=True)
    elif fmt == "webp":
        img.save(out, "WEBP", quality=85, method=4)
    else:
        img.save(out, "PNG", optimize=True)
    return out.getvalue()


def _fit(img, fmt: str, lim: dict) -> tuple[bytes, str]:
    """Downscale to the side limit and encode; fall back to JPEG if the result is still too big."""
    Image = _image()
    from PIL import ImageOps
    img = ImageOps.exif_transpose(img)  # a resized phone photo keeps its upright orientation
    if max(img.size) > lim["max_side"]:
        img = img.copy()
        img.thumbnail((lim["max_side"], lim["max_side"]), Image.Resampling.LANCZOS)
    if img.mode not in ("RGB", "L", "RGBA", "LA"):
        img = img.convert("RGBA" if "transparency" in img.info else "RGB")
    data = _encode(img, fmt)
    if len(data) > lim["max_image_bytes"] and fmt != "jpeg":
        fmt, data = "jpeg", _encode(img, "jpeg")
    if len(data) > lim["max_image_bytes"]:
        raise MediaError(f"image is still larger than {lim['max_image_bytes'] // 1024} KB after resizing")
    return data, fmt


def image_blocks(data: bytes, content_type: str) -> list[dict]:
    """One screenshot as one image block, in the declared format (checked), resized if needed."""
    if content_type not in FORMAT_OF:
        raise MediaError(f"{content_type or 'unknown type'} is not an image the model can read")
    actual = sniff(data[:16])
    if actual != content_type:
        raise MediaError(f"file content is {actual or 'not a recognised image'}, not {content_type}")
    lim = limits()
    Image = _image()
    fmt = FORMAT_OF[content_type]
    try:
        with Image.open(io.BytesIO(data)) as img:
            if (img.format or "").lower() != fmt:
                raise MediaError(f"file is not a valid {content_type} image")
            if img.width * img.height > MAX_PIXELS:  # checked before decoding (Pillow only warns here)
                raise MediaError("image has too many pixels to read safely")
            img.load()  # decode fully: a truncated or damaged file fails here, not at the model
            if max(img.size) <= lim["max_side"] and len(data) <= lim["max_image_bytes"]:
                out, out_fmt = data, fmt  # already small enough: send the original bytes
            else:
                out, out_fmt = _fit(img, fmt, lim)
    except MediaError:
        raise
    except Image.DecompressionBombError:
        raise MediaError("image has too many pixels to read safely") from None
    except Exception:  # noqa: BLE001 - any decoder error means the image cannot be read
        raise MediaError(f"file is not a valid {content_type} image") from None
    return [{"image": {"format": out_fmt, "source": {"bytes": out}}}]


def pdf_blocks(data: bytes) -> list[dict]:
    """Every page of a PDF, in order, each preceded by its page label. All pages or MediaError."""
    if sniff(data[:16]) != "application/pdf":
        raise MediaError("file content is not a PDF")
    lim = limits()
    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c

    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as err:
        if "password" in str(err).lower():
            raise MediaError("PDF is password-protected") from None
        raise MediaError("PDF is damaged or not a supported PDF") from None
    try:
        if pdfium_c.FPDF_GetSecurityHandlerRevision(pdf.raw) != -1:
            raise MediaError("PDF is encrypted")
        pages = len(pdf)
        if pages < 1:
            raise MediaError("PDF has no pages")
        if pages > lim["pdf_max_pages"]:
            raise MediaError(f"PDF has {pages} pages; automatic reading is limited to "
                             f"{lim['pdf_max_pages']} pages, so none were read")
        blocks, total = [], 0
        for index in range(pages):
            page = pdf[index]
            try:
                width, height = page.get_size()  # points (1/72 inch)
                if not (1 <= width <= 14400 and 1 <= height <= 14400):
                    raise MediaError(f"page {index + 1} has an unsupported size")
                scale = min(lim["pdf_render_dpi"] / 72, lim["max_side"] / max(width, height))
                bitmap = page.render(scale=scale)
                try:
                    img = bitmap.to_pil()
                    out, fmt = _fit(img, "png", lim)
                finally:
                    bitmap.close()
            except MediaError:
                raise
            except Exception:  # noqa: BLE001 - a page PDFium cannot render means the file is not read
                raise MediaError(f"page {index + 1} of the PDF could not be rendered") from None
            finally:
                page.close()
            total += len(out)
            if total > lim["max_total_bytes"]:
                raise MediaError(f"PDF pages are larger than {lim['max_total_bytes'] // MB} MB together "
                                 "once rendered, so none were read")
            blocks.append({"text": f"Page {index + 1} of {pages}:"})
            blocks.append({"image": {"format": fmt, "source": {"bytes": out}}})
        return blocks
    finally:
        pdf.close()
