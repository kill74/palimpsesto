"""Tests for content hashing."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from palimpsesto.ingest.hash import (
    compute_bytes_hash,
    compute_file_hash,
    compute_text_hash,
)


class TestComputeFileHash:
    """Tests for compute_file_hash function."""

    def test_compute_file_hash(self, tmp_path: Path) -> None:
        """Test computing hash of a file."""
        test_file = tmp_path / "test.txt"
        test_file.write_text("Hello, World!")

        hash_result = compute_file_hash(test_file)

        # Compute expected hash
        expected = hashlib.sha256(b"Hello, World!").hexdigest()

        assert hash_result == expected
        assert len(hash_result) == 64  # SHA-256 hex digest length

    def test_compute_file_hash_empty_file(self, tmp_path: Path) -> None:
        """Test computing hash of an empty file."""
        test_file = tmp_path / "empty.txt"
        test_file.write_text("")

        hash_result = compute_file_hash(test_file)

        # SHA-256 of empty content
        expected = hashlib.sha256(b"").hexdigest()

        assert hash_result == expected

    def test_compute_file_hash_binary_file(self, tmp_path: Path) -> None:
        """Test computing hash of a binary file."""
        test_file = tmp_path / "test.bin"
        test_file.write_bytes(b"\x00\x01\x02\x03\x04")

        hash_result = compute_file_hash(test_file)

        assert len(hash_result) == 64

    def test_compute_file_hash_different_files(self, tmp_path: Path) -> None:
        """Test that different files produce different hashes."""
        file1 = tmp_path / "file1.txt"
        file1.write_text("Content 1")

        file2 = tmp_path / "file2.txt"
        file2.write_text("Content 2")

        hash1 = compute_file_hash(file1)
        hash2 = compute_file_hash(file2)

        assert hash1 != hash2

    def test_compute_file_hash_same_content(self, tmp_path: Path) -> None:
        """Test that files with same content produce same hash."""
        file1 = tmp_path / "file1.txt"
        file1.write_text("Same content")

        file2 = tmp_path / "file2.txt"
        file2.write_text("Same content")

        hash1 = compute_file_hash(file1)
        hash2 = compute_file_hash(file2)

        assert hash1 == hash2

    def test_compute_file_hash_nonexistent_file(self) -> None:
        """Test computing hash of a nonexistent file raises FileNotFoundError."""
        with pytest.raises(FileNotFoundError):
            compute_file_hash(Path("/nonexistent/file.txt"))


class TestComputeTextHash:
    """Tests for compute_text_hash function."""

    def test_compute_text_hash(self) -> None:
        """Test computing hash of text."""
        text = "Hello, World!"

        hash_result = compute_text_hash(text)

        expected = hashlib.sha256(text.encode("utf-8")).hexdigest()

        assert hash_result == expected
        assert len(hash_result) == 64

    def test_compute_text_hash_empty_string(self) -> None:
        """Test computing hash of empty string."""
        hash_result = compute_text_hash("")

        expected = hashlib.sha256(b"").hexdigest()

        assert hash_result == expected

    def test_compute_text_hash_unicode(self) -> None:
        """Test computing hash of Unicode text."""
        text = "Olá, Mundo! 🌍"

        hash_result = compute_text_hash(text)

        expected = hashlib.sha256(text.encode("utf-8")).hexdigest()

        assert hash_result == expected

    def test_compute_text_hash_different_texts(self) -> None:
        """Test that different texts produce different hashes."""
        text1 = "Hello"
        text2 = "World"

        hash1 = compute_text_hash(text1)
        hash2 = compute_text_hash(text2)

        assert hash1 != hash2


class TestComputeBytesHash:
    """Tests for compute_bytes_hash function."""

    def test_compute_bytes_hash(self) -> None:
        """Test computing hash of bytes."""
        data = b"Hello, World!"

        hash_result = compute_bytes_hash(data)

        expected = hashlib.sha256(data).hexdigest()

        assert hash_result == expected
        assert len(hash_result) == 64

    def test_compute_bytes_hash_empty_bytes(self) -> None:
        """Test computing hash of empty bytes."""
        hash_result = compute_bytes_hash(b"")

        expected = hashlib.sha256(b"").hexdigest()

        assert hash_result == expected

    def test_compute_bytes_hash_different_data(self) -> None:
        """Test that different data produces different hashes."""
        data1 = b"Data 1"
        data2 = b"Data 2"

        hash1 = compute_bytes_hash(data1)
        hash2 = compute_bytes_hash(data2)

        assert hash1 != hash2

    def test_compute_bytes_hash_same_data(self) -> None:
        """Test that same data produces same hash."""
        data = b"Same data"

        hash1 = compute_bytes_hash(data)
        hash2 = compute_bytes_hash(data)

        assert hash1 == hash2
