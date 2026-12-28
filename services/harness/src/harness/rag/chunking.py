import hashlib
import re
import unicodedata


class ChunkingError(ValueError):
    """Input cannot be canonically chunked within configured bounds."""


def normalize_document_text(text: str) -> str:
    """Normalize document text without changing meaningful ordering or wording."""

    normalized = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
    normalized = re.sub(r"\n{3,}", "\n\n", normalized).strip()
    if not normalized:
        raise ChunkingError("document text is empty after normalization")
    return normalized


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _choose_window_end(text: str, start: int, hard_end: int, chunk_chars: int) -> int:
    if hard_end == len(text):
        return hard_end
    minimum_end = start + max(1, int(chunk_chars * 0.6))
    best = -1
    for separator in ("\n\n", "\n", " "):
        position = text.rfind(separator, minimum_end, hard_end)
        if position > best:
            best = position + len(separator)
    return best if best > start else hard_end


def chunk_document_text(text: str, *, chunk_chars: int, overlap_chars: int, max_chunks: int) -> list[str]:
    """Split canonical text using deterministic whitespace-aware overlapping windows."""

    if chunk_chars <= 0:
        raise ChunkingError("chunk size must be positive")
    if overlap_chars < 0 or overlap_chars >= chunk_chars:
        raise ChunkingError("chunk overlap must be non-negative and smaller than the chunk size")
    if max_chunks <= 0:
        raise ChunkingError("maximum chunk count must be positive")
    if len(text) <= chunk_chars:
        return [text]

    chunks: list[str] = []
    start = 0
    while start < len(text):
        hard_end = min(start + chunk_chars, len(text))
        end = _choose_window_end(text, start, hard_end, chunk_chars)
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if len(chunks) > max_chunks:
            raise ChunkingError("document exceeds the configured maximum chunk count")
        if end >= len(text):
            break
        start = max(start + 1, end - overlap_chars)
    return chunks
