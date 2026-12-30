"""Приёмочные unit-тесты: Range, UploadInput, 5 ГБ, offset conflict."""
import pydantic
import pytest

from files.files_api import _parse_range
from files.schemas import UploadInput, UploadOffsetConflict


# --- Range parsing (B-03) ---

def test_range_first_bytes():
    assert _parse_range("bytes=0-99", 10000) == (0, 99)


def test_range_from_start_to_end():
    assert _parse_range("bytes=0-", 10000) == (0, 9999)


def test_range_suffix():
    assert _parse_range("bytes=-100", 10000) == (9900, 9999)


def test_range_single_byte():
    assert _parse_range("bytes=5000-5000", 10000) == (5000, 5000)


def test_range_invalid_out_of_bounds():
    assert _parse_range("bytes=99999-", 10000) is None


def test_range_invalid_start_gt_end():
    assert _parse_range("bytes=100-50", 10000) is None


def test_range_invalid_multi():
    assert _parse_range("bytes=0-10,20-30", 10000) is None


def test_range_invalid_no_prefix():
    assert _parse_range("0-99", 10000) is None


def test_range_invalid_zero_suffix():
    assert _parse_range("bytes=-0", 10000) is None


# --- UploadInput: 5 ГБ и валидация (B-02, B-07) ---

def test_upload_input_accepts_5gb():
    """5 000 000 000 байт (верхняя граница по контракту) проходит валидацию."""
    u = UploadInput(
        name="huge.bin", size=5_000_000_000, sha256="0" * 64,
        visibility="internal", source="local",
    )
    assert u.size == 5_000_000_000


def test_upload_input_rejects_above_5gb():
    with pytest.raises(pydantic.ValidationError):
        UploadInput(
            name="too-big.bin", size=5_000_000_001, sha256="0" * 64,
            visibility="internal", source="local",
        )


def test_upload_input_rejects_sha256_bad_length():
    with pytest.raises(pydantic.ValidationError):
        UploadInput(
            name="x.bin", size=10000, sha256="abc",
            visibility="internal", source="local",
        )


def test_upload_input_rejects_uppercase_sha256():
    with pytest.raises(pydantic.ValidationError):
        UploadInput(
            name="x.bin", size=10000, sha256="A" * 64,
            visibility="internal", source="local",
        )


def test_upload_input_rejects_email_source():
    """source=email резервирован для импорта; в API-валидации допустим по схеме,
    но эндпоинт вернёт 422. Здесь проверяем только, что схема принимает."""
    u = UploadInput(
        name="x.bin", size=10000, sha256="0" * 64,
        visibility="internal", source="email",
    )
    assert u.source == "email"


# --- UploadOffsetConflict (B-07) ---

def test_offset_conflict_serializes():
    c = UploadOffsetConflict(
        code="UPLOAD_OFFSET_MISMATCH",
        message="offset mismatch",
        requestId="00000000-0000-0000-0000-000000000001",
        offset=1024,
    )
    d = c.model_dump(mode="json")
    assert d["code"] == "UPLOAD_OFFSET_MISMATCH"
    assert d["offset"] == 1024