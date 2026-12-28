"""Text format: endings, byte order marks, binary detection, lines."""

import pytest
from mddb.text import SNIFF, Style, decode, encode, lines_of, version_of


@pytest.mark.parametrize("data, text, style", [
    (b"", "", Style()),
    (b"a\nb", "a\nb", Style()),
    (b"a\r\nb\r\n", "a\nb\n", Style("\r\n")),
    (b"a\r\nb\nc", "a\nb\nc", Style("\r\n")),
    (b"a\nb\r\nc", "a\nb\nc", Style("\n")),
    (b"\xef\xbb\xbfa\r\n", "a\n", Style("\r\n", bom=True)),
])
def test_decode(data, text, style):
    assert decode(data) == (text, style)


def test_binary_is_an_early_zero_byte_or_invalid_utf8():
    assert decode(b"a\0b") is None
    assert decode(b"caf\xe9") is None
    assert decode(b"a" * SNIFF + b"\0") is not None


def test_encode_keeps_the_style_and_takes_either_ending():
    assert encode("a\nb\r\n", Style("\r\n")) == b"a\r\nb\r\n"
    assert encode("a\r\nb\n", Style()) == b"a\nb\n"
    assert encode("a\n", Style(bom=True)) == b"\xef\xbb\xbfa\n"
    assert encode("\ufeffa\n", Style(bom=True)) == b"\xef\xbb\xbfa\n"


def test_only_a_newline_ends_a_line():
    assert lines_of("a\x0cb\u2028c\rd\ne") == ["a\x0cb\u2028c\rd\n", "e"]
    assert lines_of("a\n") == ["a\n"]
    assert lines_of("") == []


def test_version_covers_the_actual_bytes():
    assert version_of(b"a\n") != version_of(b"a\r\n")


@pytest.mark.parametrize("data, text, newline", [
    (b"a\r\r\nb\r\n", "a\nb\n", "\r\n"),
    (b"a\nb\r\r\r\n", "a\nb\n", "\n"),
    (b"a\rb\r\r\n\rc\r", "a\rb\n\rc\r", "\r\n"),
])
def test_every_carriage_return_before_an_ending_is_part_of_it(data, text, newline):
    assert decode(data) == (text, Style(newline))
    assert encode(text.replace("\n", "\r\r\n"), Style(newline)) == encode(text, Style(newline))


def test_a_document_with_one_ending_style_round_trips():
    for data in [b"a\nb\n", b"a\r\nb\r\n", b"\xef\xbb\xbfa\r\nb\r\n"]:
        decoded = decode(data)
        assert decoded is not None
        assert encode(*decoded) == data
