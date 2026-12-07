from core.rules.gst import gstin_is_valid


def test_known_valid() -> None:
    assert gstin_is_valid("27AAACZ1234F1ZL")


def test_corrupted_checksum() -> None:
    assert not gstin_is_valid("27AAACZ1234F1ZM")
    assert not gstin_is_valid("27AAACZ1234F1")
