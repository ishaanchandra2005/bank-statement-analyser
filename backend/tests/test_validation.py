"""Passwords of PDFs."""

from pathlib import Path

from app.pipeline.passwords import password_for


def test_password_of_an_s3_file_comes_from_the_private_store(tmp_path: Path) -> None:
    assert password_for("abc.pdf", tmp_path) == ""
    (tmp_path / "s3_passwords.json").write_text('{"abc": "stored"}')
    assert password_for("abc.pdf", tmp_path) == "stored"
    assert password_for("other.pdf", tmp_path) == ""
    assert password_for("abc_password_typed.pdf", tmp_path) == "typed"
