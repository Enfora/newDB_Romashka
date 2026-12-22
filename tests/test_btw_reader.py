import base64
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bartender_fields import read_label_fields
from btw_reader import UnsupportedBtw, read_saved_fields


_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a704AAAAASUVORK5CYII="
)


def _string(value):
    encoded = value.encode("utf-16le")
    count = len(encoded) // 2
    length = bytes([count]) if count < 255 else b"\xff" + struct.pack("<H", count)
    return b"\xff\xfe\xff" + length + encoded


def _template(fields, archive_version=b"112007", count=None):
    archive = (
        _string("BarTender") + _string("idbtlf") + _string("Functions and Subs")
        + bytes.fromhex("0580 fffeff00 ffffffff fffeff00 00000000 ffffffff 0000ffff")
        + struct.pack("<H", len(fields) if count is None else count)
    )
    for name, value, other in fields:
        archive += (
            _string(name) + b"\x03\x80" + _string(name)
            + bytes.fromhex("00000000 fffeff00 01000000")
            + _string("(???) ???-????") + _string("") + b"\xff" * 4
            + _string(value) + b"\x01" + _string(other) + b"\xff\xff"
        )
    archive += bytes.fromhex("ffff050000000000010000020000")
    archive += _string("Not a named source")
    return (
        b"\r\nBar Tender Format File\r\nDocument: CompatibleVersion=2020 R1; ArchiveVersion="
        + archive_version + b"\r\n" + b"-" * 46 + b"\r\n\x1a" + b"\x00" * 32
        + struct.pack("<I", len(_PNG)) + _PNG + b"\x00" * 4 + _PNG
        + b"\x00\x01" + zlib.compress(archive)
    )


class BtwReaderTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "template.btw"

    def test_reads_names_and_saved_values_without_com(self):
        rows = [("Штрихкод", "000123"), ("Пустое", ""), ("Описание", "строка\n" * 50)]
        data = _template([(name, value, value if index == 0 else "")
                          for index, (name, value) in enumerate(rows)])
        self.path.write_bytes(data)
        with patch("bartender_fields._bartender_document") as com:
            self.assertEqual(read_label_fields(str(self.path)), rows)
            com.assert_not_called()
        self.assertEqual(self.path.read_bytes(), data)

    def test_rejects_truncated_archive_and_inconsistent_count(self):
        for data in (_template([])[:-5], _template([("Поле", "123", "")], count=0)):
            with self.subTest(length=len(data)):
                self.path.write_bytes(data)
                with self.assertRaises(UnsupportedBtw):
                    read_saved_fields(self.path)

    def test_falls_back_to_com_for_unknown_version_or_ambiguous_value(self):
        for data in (_template([], archive_version=b"999999"),
                     _template([("Поле", "123", "456")])):
            with self.subTest(length=len(data)):
                self.path.write_bytes(data)
                with patch("bartender_fields._bartender_document") as com:
                    com.return_value.__enter__.return_value = SimpleNamespace(
                        NamedSubStrings=[SimpleNamespace(Name="Поле", Value="789")]
                    )
                    self.assertEqual(read_label_fields(str(self.path)), [("Поле", "789")])
                    com.assert_called_once_with(str(self.path.resolve()))
