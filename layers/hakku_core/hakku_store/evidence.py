"""What a rider may upload, and how a file is checked before it is sealed."""
from __future__ import annotations

MB = 1024 * 1024
MAX_FILES_PER_CASE = 12

EVIDENCE_TYPES = {
    "block_notice": "Block or suspension message",
    "earlier_notice": "Earlier warning or notice",
    "reasons": "Message giving reasons",
    "final_decision": "Final decision after enquiry",
    "earnings": "Earnings or payout statement",
    "rating": "Rating screen",
    "chat": "Support or customer chat",
    "voice_note": "Voice note from the rider",
    "other": "Other",
}

IMAGE_OR_PDF = {
    "image/jpeg": (".jpg", 8 * MB),
    "image/png": (".png", 8 * MB),
    "image/webp": (".webp", 8 * MB),
    "application/pdf": (".pdf", 8 * MB),
}
AUDIO = {
    "audio/webm": (".webm", 10 * MB),
    "audio/ogg": (".ogg", 10 * MB),
    "audio/mp4": (".m4a", 10 * MB),
    "audio/mpeg": (".mp3", 10 * MB),
    "audio/wav": (".wav", 10 * MB),
}


class EvidenceError(ValueError):
    pass


def allowed(evidence_type: str) -> dict:
    return AUDIO if evidence_type == "voice_note" else IMAGE_OR_PDF


def validate_request(evidence_type: str, content_type: str, size_bytes) -> tuple[str, int]:
    """Return (extension, max_bytes) or raise EvidenceError."""
    if evidence_type not in EVIDENCE_TYPES:
        raise EvidenceError(f"unknown evidence type '{evidence_type}'")
    table = allowed(evidence_type)
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct not in table:
        raise EvidenceError(f"{ct or 'missing content type'} not accepted for {evidence_type}")
    ext, max_bytes = table[ct]
    if not isinstance(size_bytes, int) or isinstance(size_bytes, bool) or size_bytes < 1:
        raise EvidenceError("size_bytes must be a positive integer")
    if size_bytes > max_bytes:
        raise EvidenceError(f"file is larger than {max_bytes // MB} MB")
    return ext, max_bytes


def sniff(head: bytes) -> str | None:
    """Content type from a file's first bytes. None if unrecognised."""
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio/wav"
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "audio/webm"
    if head.startswith(b"OggS"):
        return "audio/ogg"
    if head[4:8] == b"ftyp":
        return "audio/mp4"
    if head.startswith(b"ID3") or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "audio/mpeg"
    return None


def object_key(case_id: str, evidence_id: str, ext: str) -> str:
    return f"cases/{case_id}/evidence/{evidence_id}{ext}"


def parse_key(key: str) -> tuple[str, str] | None:
    parts = key.split("/")
    if len(parts) != 4 or parts[0] != "cases" or parts[2] != "evidence":
        return None
    return parts[1], parts[3].rsplit(".", 1)[0]
