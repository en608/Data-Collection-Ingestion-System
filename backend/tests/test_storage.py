import asyncio
import hashlib
import io
import os
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock

import httpx
import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.providers.crawler import CrawlerProvider
from app.providers import crawler as crawler_module
from app.storage import read_source_file, resolve_source_path, save_source_file


def test_original_bytes_and_metadata_round_trip(tmp_path):
    original = b"%PDF-1.7\n\x00\xfforiginal binary bytes\r\n"
    row = save_source_file(original, "../evidence.pdf", file_mime="application/pdf", data_dir=tmp_path)
    assert row["file_name"] == "evidence.pdf"
    assert row["file_size"] == len(original)
    assert row["file_sha256"] == hashlib.sha256(original).hexdigest()
    assert not row["file_path"].startswith("/")
    assert read_source_file(row["file_path"], data_dir=tmp_path, expected_sha256=row["file_sha256"]) == original
    assert resolve_source_path(row["file_path"], data_dir=tmp_path).is_file()


@pytest.mark.parametrize("path", ["/etc/passwd", "../outside", "source_files/../../outside", "source_files/../outside",
                                  "source_files\\outside", "source_files/a.pdf", "source_files/\x00.pdf"])
def test_path_traversal_and_foreign_paths_rejected(tmp_path, path):
    with pytest.raises(ValueError):
        read_source_file(path, data_dir=tmp_path)
    with pytest.raises(ValueError):
        resolve_source_path(path, data_dir=tmp_path)


def test_symlink_directory_cannot_redirect_writes(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "data"
    root.mkdir()
    (root / "source_files").symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError):
        save_source_file(b"evidence", "source.pdf", data_dir=root)
    assert list(outside.iterdir()) == []


def test_final_symlink_cannot_redirect_reads(tmp_path):
    row = save_source_file(b"evidence", "source.pdf", data_dir=tmp_path)
    path = resolve_source_path(row["file_path"], data_dir=tmp_path)
    outside = tmp_path / "outside"
    outside.write_bytes(b"private")
    path.unlink()
    path.symlink_to(outside)
    with pytest.raises((OSError, ValueError)):
        read_source_file(row["file_path"], data_dir=tmp_path)
    with pytest.raises(ValueError):
        resolve_source_path(row["file_path"], data_dir=tmp_path)


def test_tampered_file_is_not_uploaded_as_original(tmp_path):
    row = save_source_file(b"evidence", "source.pdf", data_dir=tmp_path)
    resolve_source_path(row["file_path"], data_dir=tmp_path).write_bytes(b"modified")
    with pytest.raises(ValueError, match="校验"):
        read_source_file(row["file_path"], data_dir=tmp_path)


def test_reusing_existing_original_refreshes_mtime_and_repairs_corruption(tmp_path):
    row = save_source_file(b"evidence", "source.pdf", data_dir=tmp_path)
    path = resolve_source_path(row["file_path"], data_dir=tmp_path)
    os.utime(path, (1, 1))
    previous_inode = path.stat().st_ino
    before = time.time() - 1
    again = save_source_file(b"evidence", "renamed.pdf", data_dir=tmp_path)
    assert again["file_path"] == row["file_path"]
    assert path.stat().st_ino == previous_inode
    assert path.stat().st_mtime >= before
    path.write_bytes(b"tampered")
    save_source_file(b"evidence", "source.pdf", data_dir=tmp_path)
    assert read_source_file(row["file_path"], data_dir=tmp_path) == b"evidence"


def test_concurrent_deduplicated_writes_produce_complete_file(tmp_path):
    original = b"same content" * 10000
    def write(_):
        return save_source_file(original, "source.pdf", data_dir=tmp_path)
    with ThreadPoolExecutor(max_workers=5) as pool:
        rows = list(pool.map(write, range(15)))
    assert len({row["file_path"] for row in rows}) == 1
    assert len(list((tmp_path / "source_files").iterdir())) == 1
    assert read_source_file(rows[0]["file_path"], data_dir=tmp_path) == original


def pdf_bytes(*, encrypted=False, text=None, pages=1):
    writer = PdfWriter()
    for _ in range(pages):
        page = writer.add_blank_page(width=612, height=792)
        if text:
            font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                     NameObject("/BaseFont"): NameObject("/Helvetica")})
            page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
            stream = DecodedStreamObject()
            stream.set_data(b"BT /F1 12 Tf 72 720 Td (" + text.encode("ascii") + b") Tj ET")
            page[NameObject("/Contents")] = writer._add_object(stream)
    if encrypted:
        writer.encrypt("secret")
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@pytest.mark.parametrize("source,reason", [
    (pdf_bytes(), "OCR"), (pdf_bytes(encrypted=True), "加密"),
    (b"%PDF-1.7\nbroken", "失败"), (b"broken file header", "文件头"),
    (pdf_bytes(pages=201), "200 页"),
])
def test_unextractable_pdf_original_is_retained_pending(tmp_path, source, reason):
    row = CrawlerProvider(data_dir=tmp_path)._extract_pdf("https://example.com/document.pdf", source)
    assert row["extraction_status"] == "pending"
    assert row["content"] == ""
    assert any(reason in note for note in row["notes"])
    assert read_source_file(row["file_path"], data_dir=tmp_path) == source


def test_text_pdf_preview_and_original_remain_distinct(tmp_path):
    text = "The document contains original evidence for retrieval and generation. " * 4
    source = pdf_bytes(text=text)
    row = CrawlerProvider(data_dir=tmp_path)._extract_pdf("https://example.com/document", source)
    assert row["extraction_status"] == "available"
    assert text.strip() in row["content"]
    assert row["file_name"] == "document.pdf"
    assert read_source_file(row["file_path"], data_dir=tmp_path) == source
    oversized = CrawlerProvider(max_chars=50, data_dir=tmp_path)._extract_pdf("https://example.com/document", source)
    assert oversized["extraction_status"] == "pending"
    assert oversized["content"] == ""
    assert oversized["file_sha256"] == row["file_sha256"]


async def test_fetch_preserves_downloaded_pdf_even_when_header_is_damaged(tmp_path, monkeypatch):
    url = "https://example.com/download"
    source = b"damaged PDF bytes"
    monkeypatch.setattr(crawler_module, "validate_public_url", AsyncMock(side_effect=lambda value: value))
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(
            200, headers={"content-type": "application/pdf"}, content=source))) as client:
        row = await CrawlerProvider(client=client, data_dir=tmp_path).fetch(url)
    assert row["extraction_status"] == "pending"
    assert row["content"] == ""
    assert read_source_file(row["file_path"], data_dir=tmp_path) == source


async def test_preview_timeout_does_not_lose_the_original_file(tmp_path, monkeypatch):
    url = "https://example.com/scan.pdf"
    source = pdf_bytes()
    monkeypatch.setattr(crawler_module, "validate_public_url", AsyncMock(return_value=url))
    provider = CrawlerProvider(data_dir=tmp_path)
    monkeypatch.setattr(provider, "_probe_and_download", AsyncMock(return_value=(url, source)))
    original_wait = asyncio.wait_for

    async def expire_preview(awaitable, timeout):
        return await original_wait(awaitable, timeout=0 if timeout == 30 else timeout)

    monkeypatch.setattr(crawler_module.asyncio, "wait_for", expire_preview)
    row = await provider.fetch(url)
    assert row["extraction_status"] == "pending"
    assert row["content"] == ""
    assert any("超时" in note for note in row["notes"])
    assert read_source_file(row["file_path"], data_dir=tmp_path) == source
