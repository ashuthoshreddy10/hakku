"""Preparing evidence for the vision model (functions/pipeline/media.py and extract.content_for):
image checks and resizing, PDF page rendering in order, and the limits that send a file to
manual entry instead of truncating it. Local only: no AWS, no model."""
import base64
import io
from pathlib import Path

import media
import pytest
from PIL import Image
from test_intake import (
    aws,  # noqa: F401 - the moto fixture used by the extract-step tests
)

FX = Path(__file__).parent / "fixtures" / "pdf"
COLOURS = [(255, 0, 0), (0, 160, 0), (0, 0, 255), (255, 200, 0)]


def img_bytes(fmt, size=(120, 80), colour=(255, 255, 255)):
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, fmt)
    return out.getvalue()


def pdf_bytes(colours=COLOURS[:3], size=(200, 300)):
    """A real multi-page PDF; page n is filled with colours[n] so the order can be checked."""
    pages = [Image.new("RGB", size, c) for c in colours]
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=72)
    return out.getvalue()


def decode(block):
    return Image.open(io.BytesIO(block["image"]["source"]["bytes"]))


# -- 15: screenshots --------------------------------------------------------------------------------

@pytest.mark.parametrize("ct, fmt", [("image/png", "PNG"), ("image/jpeg", "JPEG"), ("image/webp", "WEBP")])
def test_small_images_are_sent_unchanged_in_their_own_format(ct, fmt):
    data = img_bytes(fmt)
    [block] = media.image_blocks(data, ct)
    assert block["image"]["format"] == media.FORMAT_OF[ct]
    assert block["image"]["source"]["bytes"] == data  # original bytes, nothing re-encoded


@pytest.mark.parametrize("ct, fmt", [("image/png", "PNG"), ("image/jpeg", "JPEG"), ("image/webp", "WEBP")])
def test_large_images_are_downscaled_keeping_a_correct_format(ct, fmt):
    data = img_bytes(fmt, size=(3000, 1500))
    [block] = media.image_blocks(data, ct)
    img = decode(block)
    assert max(img.size) == 1600 and img.size == (1600, 800)
    assert img.format.lower() == block["image"]["format"]  # the declared format is what the bytes are


def test_extract_content_for_images_keeps_the_rider_label():
    import extract
    content = extract.content_for({"contentType": "image/png", "type": "block_notice"}, img_bytes("PNG"))
    assert content[0]["image"]["format"] == "png"
    assert content[1] == {"text": "The worker labelled this file as: block notice. Record what it shows."}


@pytest.mark.parametrize("data, ct, why", [
    (img_bytes("PNG"), "image/jpeg", "content is image/png, not image/jpeg"),
    (b"\x89PNG\r\n\x1a\n" + b"p" * 500, "image/png", "not a valid image/png"),
    (b"\xff\xd8\xff\xe0" + b"\x00\x10JFIF" + b"x" * 2000, "image/jpeg", "not a valid image/jpeg"),
    (b"GIF89a" + b"\x00" * 100, "image/gif", "not an image the model can read"),
    (b"%PDF-1.7 ...", "image/png", "content is application/pdf"),
], ids=[
    "png-declared-as-jpeg",
    "invalid-png",
    "invalid-jpeg",
    "unsupported-gif",
    "pdf-declared-as-png",
])
def test_mismatched_or_corrupt_images_are_refused(data, ct, why):
    with pytest.raises(media.MediaError, match=why):
        media.image_blocks(data, ct)


def test_truncated_image_is_refused():
    data = img_bytes("PNG", size=(400, 400), colour=(10, 20, 30))
    with pytest.raises(media.MediaError, match="not a valid image/png"):
        media.image_blocks(data[: len(data) // 2], "image/png")


def test_decompression_bomb_is_refused():
    out = io.BytesIO()
    Image.new("1", (9000, 9000)).save(out, "PNG")  # 81 MP of blank pixels in a few KB
    with pytest.raises(media.MediaError, match="too many pixels"):
        media.image_blocks(out.getvalue(), "image/png")


def test_image_still_too_large_after_resizing_is_refused(monkeypatch):
    import os
    noise = Image.frombytes("RGB", (1600, 1600), os.urandom(1600 * 1600 * 3))  # does not compress
    out = io.BytesIO()
    noise.save(out, "PNG")
    monkeypatch.setenv("IMAGE_MAX_BYTES", str(256 * 1024))
    with pytest.raises(media.MediaError, match="still larger"):
        media.image_blocks(out.getvalue(), "image/png")


# -- 16: PDF rendering in page order -----------------------------------------------------------------------

def test_pdf_pages_are_rendered_in_order_with_page_labels():
    blocks = media.pdf_blocks(pdf_bytes(COLOURS[:3]))
    assert [b["text"] for b in blocks[0::2]] == ["Page 1 of 3:", "Page 2 of 3:", "Page 3 of 3:"]
    for colour, block in zip(COLOURS[:3], blocks[1::2]):
        img = decode(block).convert("RGB")
        r, g, b = img.getpixel((img.width // 2, img.height // 2))
        assert max(abs(r - colour[0]), abs(g - colour[1]), abs(b - colour[2])) < 40


def test_pdf_render_resolution_and_side_are_bounded(monkeypatch):
    [_, block] = media.pdf_blocks(pdf_bytes(COLOURS[:1], size=(612, 792)))  # US Letter in points
    assert decode(block).size == (1237, 1600)  # 150 dpi would be 1275 x 1650; the 1600 px side limit wins
    big = pdf_bytes(COLOURS[:1], size=(2000, 3000))  # a poster-sized page
    [_, block] = media.pdf_blocks(big)
    assert max(decode(block).size) <= 1600
    monkeypatch.setenv("PDF_RENDER_DPI", "72")
    [_, block] = media.pdf_blocks(pdf_bytes(COLOURS[:1], size=(200, 300)))
    assert decode(block).size == (200, 300)


def test_extract_content_for_a_pdf_sends_every_page_then_the_label():
    import extract
    content = extract.content_for({"contentType": "application/pdf", "type": "reasons"}, pdf_bytes(COLOURS[:2]))
    assert [next(iter(b)) for b in content] == ["text", "image", "text", "image", "text"]
    assert content[0]["text"] == "Page 1 of 2:" and content[2]["text"] == "Page 2 of 2:"
    assert "message giving reasons" not in content[-1]["text"]  # the label is the rider's type
    assert content[-1]["text"].startswith("The worker labelled this file as: reasons. It is a PDF of 2 pages")


# -- 17, 18, 19: refusing what cannot be read safely --------------------------------------------------------

@pytest.mark.parametrize("data, why", [
    (b"%PDF-1.7\n" + b"\x00" * 300, "damaged"),
    (b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF", "damaged|no pages"),
    (b"not a pdf at all", "not a PDF"),
], ids=[
    "damaged-pdf-header",
    "invalid-pdf-pages",
    "not-a-pdf",
])
def test_corrupt_pdfs_are_refused(data, why):
    with pytest.raises(media.MediaError, match=why):
        media.pdf_blocks(data)


def test_truncated_pdf_is_refused():
    data = pdf_bytes(COLOURS[:3])
    with pytest.raises(media.MediaError):
        media.pdf_blocks(data[: len(data) // 3])


@pytest.mark.parametrize("name, why", [
    ("encrypted_user_password.pdf", "password-protected"),
    ("encrypted_owner_only.pdf", "encrypted"),  # opens without a password, still refused
])
def test_encrypted_pdfs_are_refused(name, why):
    with pytest.raises(media.MediaError, match=why):
        media.pdf_blocks((FX / name).read_bytes())


def test_too_many_pages_is_refused_not_truncated(monkeypatch):
    data = pdf_bytes(COLOURS * 2)  # 8 pages
    with pytest.raises(media.MediaError, match="PDF has 8 pages; automatic reading is limited to 5 pages, so none"):
        media.pdf_blocks(data)
    monkeypatch.setenv("PDF_MAX_PAGES", "8")
    assert len(media.pdf_blocks(data)) == 16


def test_total_rendered_size_limit_refuses_the_whole_pdf(monkeypatch):
    monkeypatch.setenv("IMAGES_MAX_TOTAL_BYTES", str(512 * 1024))
    monkeypatch.setenv("IMAGE_MAX_BYTES", str(8 * 1024 * 1024))
    import os
    pages = [Image.frombytes("RGB", (700, 700), os.urandom(700 * 700 * 3)) for _ in range(3)]
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=72)
    with pytest.raises(media.MediaError, match="together once rendered, so none were read"):
        media.pdf_blocks(out.getvalue())


def test_limits_from_the_environment_are_clamped(monkeypatch):
    monkeypatch.setenv("PDF_MAX_PAGES", "1000")
    monkeypatch.setenv("PDF_RENDER_DPI", "nonsense")
    monkeypatch.setenv("IMAGE_MAX_SIDE", "10")
    lim = media.limits()
    assert lim["pdf_max_pages"] == 20 and lim["pdf_render_dpi"] == 150 and lim["max_side"] == 512


# -- the extract step: a file that cannot be prepared goes to manual entry with its reason --------------------

@pytest.fixture
def pdf_case(aws, monkeypatch):  # noqa: F811
    import extract
    from test_intake import consented_case, upload
    monkeypatch.setattr(extract, "_store", None)
    monkeypatch.setattr(extract, "_s3", None)
    monkeypatch.setenv("EXTRACT_MODEL_ID", "primary")
    monkeypatch.setenv("FALLBACK_MODEL_ID", "")
    cid, tok = consented_case(aws)

    def add(data, etype="block_notice", ct="application/pdf"):
        _, key = upload(aws, cid, tok, data, etype=etype, ct=ct)
        aws["seal"].seal("hakku-evidence-test", key)
    return {"cid": cid, "add": add, "extract": extract, **aws}


def test_extract_sends_pdf_pages_to_the_model_in_order(pdf_case, mantle):
    from test_extraction import raw
    fake = mantle([raw()])
    pdf_case["add"](pdf_bytes(COLOURS[:2]))
    out = pdf_case["extract"].handler({"case_id": pdf_case["cid"]}, None)
    assert out["read"] == 1 and out["manual_entry"] == []
    parts = fake.calls[0]["body"]["messages"][1]["content"]
    assert [p["type"] for p in parts] == ["text", "image_url", "text", "image_url", "text"]
    assert parts[0]["text"] == "Page 1 of 2:" and parts[2]["text"] == "Page 2 of 2:"
    first = parts[1]["image_url"]["url"]
    assert first.startswith("data:image/png;base64,")
    page1 = Image.open(io.BytesIO(base64.b64decode(first.split(",", 1)[1]))).convert("RGB")
    assert page1.getpixel((10, 10))[0] > 200  # red first page first


@pytest.mark.parametrize("data, reason", [
    (pdf_bytes(COLOURS * 2), "not read automatically: PDF has 8 pages"),
    ((FX / "encrypted_user_password.pdf").read_bytes(), "not read automatically: PDF is password-protected"),
    (b"%PDF-1.7\n" + b"\x00" * 300, "not read automatically: PDF is damaged"),
], ids=[
    "too-many-pages",
    "password-protected",
    "damaged-pdf",
])
def test_extract_marks_unreadable_pdfs_for_manual_entry_without_a_model_call(pdf_case, mantle, data, reason):
    fake = mantle([])
    pdf_case["add"](data)
    out = pdf_case["extract"].handler({"case_id": pdf_case["cid"]}, None)
    assert out["read"] == 0 and len(out["manual_entry"]) == 1 and fake.calls == []
    [ex] = pdf_case["store"].items(pdf_case["cid"], "EXTRACTION#")
    assert ex["status"] == "manual_entry" and ex["error"].startswith(reason)


def test_extract_request_over_the_size_limit_goes_to_manual_entry(pdf_case, mantle, monkeypatch):
    fake = mantle([])
    monkeypatch.setenv("MODEL_MAX_REQUEST_BYTES", str(64 * 1024))
    import os
    noise = Image.frombytes("RGB", (300, 300), os.urandom(300 * 300 * 3))
    out = io.BytesIO()
    noise.save(out, "PNG")
    pdf_case["add"](out.getvalue(), ct="image/png")
    res = pdf_case["extract"].handler({"case_id": pdf_case["cid"]}, None)
    assert res["read"] == 0 and fake.calls == []
    [ex] = pdf_case["store"].items(pdf_case["cid"], "EXTRACTION#")
    assert ex["status"] == "manual_entry" and "the limit is" in ex["error"]
