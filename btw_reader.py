"""Read saved named data sources in the observed BTW archive 112007 layout."""

import re
import struct
import zlib
from pathlib import Path

from label_records import LabelFields


class UnsupportedBtw(ValueError):
    """The offline reader cannot reliably interpret this document."""


_FILE_MAGIC = b"\r\nBar Tender Format File\r\n"
_HEADER_END = re.compile(rb"\r\n-{46}\r\n\x1a")
_ARCHIVE_VERSION = re.compile(rb"(?m)^Document: [^\r\n]*\bArchiveVersion=(\d+)\b")
_PNG = b"\x89PNG\r\n\x1a\n"
_STRING = b"\xff\xfe\xff"
_MAX_FILE = 64 * 1024 * 1024
_MAX_ARCHIVE = 64 * 1024 * 1024
_MAX_FIELD_SETTINGS = 64 * 1024


def _short_string(value: str) -> bytes:
    return _STRING + bytes([len(value)]) + value.encode("utf-16le")


_ARCHIVE_MAGIC = _short_string("BarTender") + _short_string("idbtlf")
# The table follows the document-level script settings. The marker includes
# the settings suffix right before the uint16 record count.
_TABLE = _short_string("Functions and Subs") + bytes.fromhex(
    "0580 fffeff00 ffffffff fffeff00 00000000 ffffffff 0000ffff"
)
_FIELD_SETTINGS = bytes.fromhex("00000000 fffeff00 01000000")
_VALUE = _short_string("(???) ???-????") + bytes.fromhex("fffeff00 ffffffff")
_TABLE_END = bytes.fromhex("ffff050000000000010000020000")


def _expect(condition: bool, message: str) -> None:
    if not condition:
        raise UnsupportedBtw(message)


def _png_end(data: bytes, offset: int) -> int:
    _expect(data.startswith(_PNG, offset), "Missing embedded PNG")
    offset += len(_PNG)
    while offset + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, offset)
        offset += length + 12
        _expect(offset <= len(data), "Truncated embedded PNG chunk")
        if kind == b"IEND":
            _expect(length == 0, "Invalid PNG terminator")
            return offset
    raise UnsupportedBtw("Truncated embedded PNG")


def _unpack_archive(data: bytes) -> bytes:
    _expect(data.startswith(_FILE_MAGIC), "Not a BarTender format file")
    header_end = _HEADER_END.search(data, len(_FILE_MAGIC), 16 * 1024)
    _expect(header_end is not None, "Missing BTW header terminator")
    version = _ARCHIVE_VERSION.search(data, 0, header_end.start())
    _expect(version is not None and version[1] == b"112007", "Unsupported BTW archive version")

    # In 112007 the previews precede the archive, with four bytes between PNGs.
    first_png = header_end.end() + 36
    first_end = _png_end(data, first_png)
    _expect(struct.unpack_from("<I", data, first_png - 4)[0] == first_end - first_png,
            "Unexpected first preview size")
    second_end = _png_end(data, first_end + 4)
    _expect(data.startswith(b"\x00\x01", second_end), "Missing compressed archive marker")
    try:
        stream = zlib.decompressobj()
        archive = stream.decompress(memoryview(data)[second_end + 2:], _MAX_ARCHIVE + 1)
    except zlib.error as error:
        raise UnsupportedBtw("Invalid compressed BTW archive") from error
    _expect(len(archive) <= _MAX_ARCHIVE and stream.eof and not stream.unused_data,
            "Truncated, oversized or unrecognized BTW archive")
    _expect(archive.startswith(_ARCHIVE_MAGIC), "Unexpected BTW archive signature")
    return archive


def _read_string(data: bytes, offset: int) -> tuple[str, int]:
    _expect(data.startswith(_STRING, offset) and offset + 4 <= len(data), "Missing UTF-16 string")
    length = data[offset + 3]
    offset += 4
    if length == 0xff:
        _expect(offset + 2 <= len(data), "Truncated string length")
        length = struct.unpack_from("<H", data, offset)[0]
        offset += 2
        _expect(length < 0xfffe, "Unsupported extended string length")
    end = offset + length * 2
    _expect(end <= len(data), "Truncated UTF-16 string")
    try:
        return data[offset:end].decode("utf-16le"), end
    except UnicodeError as error:
        raise UnsupportedBtw("Invalid UTF-16 string") from error


def _read_field_description(archive: bytes, start: int, end: int) -> str:
    marker = archive.find(_short_string("OnPostSerialize"), start, end)
    if marker < 0:
        return ""
    offset = marker + len(_short_string("OnPostSerialize"))
    try:
        _expect(archive.startswith(b"\x05\x80", offset), "Missing description block")
        offset += 2
        _, offset = _read_string(archive, offset)
        _expect(archive.startswith(b"\xff\xff", offset), "Invalid description block")
        offset += 2
        section, offset = _read_string(archive, offset)
        _expect(section == "Functions and Subs", "Invalid description block section")
        _expect(archive.startswith(b"\x05\x80", offset), "Missing description block header")
        offset += 2
        _, offset = _read_string(archive, offset)
        _expect(archive.startswith(b"\xff\xff\xff\xff", offset), "Invalid description block separator")
        offset += 4
        _, offset = _read_string(archive, offset)
        _expect(offset + 15 <= end, "Truncated description metadata")
        offset += 15
        _, offset = _read_string(archive, offset)
        _expect(archive[offset:offset + 1] == b"\x01", "Missing description marker")
        offset += 1
        description, offset = _read_string(archive, offset)
        _expect(offset <= end, "Truncated field description")
        return description.strip()
    except UnsupportedBtw:
        return ""


def _read_fields(archive: bytes) -> tuple[LabelFields, dict[str, str]]:
    marker = archive.find(_TABLE)
    _expect(marker >= 0 and archive.find(_TABLE, marker + len(_TABLE)) < 0,
            "Missing or ambiguous named data source table")
    offset = marker + len(_TABLE)
    _expect(offset + 2 <= len(archive), "Missing field count")
    count = struct.unpack_from("<H", archive, offset)[0]
    offset += 2

    fields: LabelFields = []
    descriptions: dict[str, str] = {}
    names = set()
    for _ in range(count):
        name, offset = _read_string(archive, offset)
        _expect(bool(name) and name.isprintable() and name not in names, "Unexpected field name")
        _expect(archive.startswith(b"\x03\x80", offset), "Unexpected field record type")
        repeated_name, offset = _read_string(archive, offset + 2)
        _expect(name == repeated_name and archive.startswith(_FIELD_SETTINGS, offset),
                "Unexpected named data source settings")

        marker = archive.find(_VALUE, offset, offset + _MAX_FIELD_SETTINGS)
        _expect(marker >= 0, "Missing saved value marker")
        description = _read_field_description(archive, offset, marker)
        if description:
            descriptions[name] = description
        value, offset = _read_string(archive, marker + len(_VALUE))
        _expect(archive.startswith(b"\x01", offset), "Unsupported saved value record")
        other_value, offset = _read_string(archive, offset + 1)
        _expect(not other_value or value == other_value, "Ambiguous saved value")
        _expect(archive.startswith(b"\xff\xff", offset), "Missing field terminator")
        offset += 2
        names.add(name)
        fields.append((name, value))

    _expect(archive.startswith(_TABLE_END, offset), "Unexpected end of named data source table")
    return fields, descriptions


def read_saved_fields(path: Path) -> LabelFields:
    """Return stored name/value pairs, without running BarTender or evaluating sources."""
    return read_saved_fields_and_descriptions(path)[0]


def read_saved_fields_and_descriptions(path: Path) -> tuple[LabelFields, dict[str, str]]:
    with path.open("rb") as file:
        data = file.read(_MAX_FILE + 1)
    _expect(len(data) <= _MAX_FILE, "BTW file too large for offline reading")
    return _read_fields(_unpack_archive(data))


def read_saved_field_descriptions(path: Path) -> dict[str, str]:
    return read_saved_fields_and_descriptions(path)[1]
