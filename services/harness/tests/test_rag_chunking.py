import pytest

from harness.rag.chunking import ChunkingError, chunk_document_text, normalize_document_text, sha256_text


def test_normalization_is_deterministic_and_canonicalizes_line_endings():
    assert normalize_document_text("hello\r\nworld\r\n\r\n\r\nnext\r") == "hello\nworld\n\nnext"


def test_content_hash_is_sha256_of_canonical_text():
    assert sha256_text("hello") == "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"


def test_chunking_is_deterministic_bounded_and_overlapping():
    text = " ".join(f"word{index}" for index in range(300))
    first = chunk_document_text(text, chunk_chars=240, overlap_chars=40, max_chunks=20)
    second = chunk_document_text(text, chunk_chars=240, overlap_chars=40, max_chunks=20)
    assert first == second
    assert len(first) > 1
    assert all(len(chunk) <= 240 for chunk in first)
    assert "word299" in first[-1]


def test_short_document_is_one_chunk():
    assert chunk_document_text("short", chunk_chars=200, overlap_chars=20, max_chunks=4) == ["short"]


def test_max_chunks_is_rejected_instead_of_silently_truncating():
    text = "x" * 1000
    with pytest.raises(ChunkingError, match="maximum chunk count"):
        chunk_document_text(text, chunk_chars=200, overlap_chars=0, max_chunks=2)


def test_empty_normalized_document_is_rejected():
    with pytest.raises(ChunkingError, match="empty"):
        normalize_document_text(" \r\n\t ")
