"""Готовые команды BTXML для действия Print BTXML в Integration Builder."""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4
import xml.etree.ElementTree as ET

from label_records import SYSTEM_FIELD_NAMES

INBOX_DIR_NAME = "bartender_inbox"
PDF_DIR_NAME = "bartender_pdf"
WEIGHT_ALIASES = ("bt_massa", "weight", "вес")
RESERVED_COLUMNS = (
    "__label_id",
    "__label_type",
    "__label_path",
    "__printer",
    "__copies",
    "__created_at",
)


def default_inbox_dir() -> Path:
    """Рабочая папка программы, которую отслеживает Integration Builder."""
    return Path(__file__).resolve().parent / INBOX_DIR_NAME


def format_weight(weight: float) -> str:
    return f"{float(weight):.3f}"


def _barcode_weight(weight_text: str, width: int) -> str:
    # Используем уже округлённый вес, который напечатан в bt_massa.
    digits = weight_text.replace(".", "").lstrip("0") or "0"
    if not digits.isdecimal() or len(digits) > width:
        raise ValueError(f"Вес {weight_text} кг не помещается в {width} цифр штрихкода.")
    return digits.zfill(width)


def _unit_barcode(value: str, weight_text: str) -> str:
    prefix = value.strip()[:7]
    if not re.fullmatch(r"[0-9]{7}", prefix):
        raise ValueError("Для bt_shtrih нужны первые 7 цифр штрихкода.")
    return prefix + _barcode_weight(weight_text, 5)


def _total_barcode(value: str, weight_text: str) -> str:
    # В шаблоне перед 3103 идут GTIN (01) и дата производства (11).
    # В 2380148BOX передаются 13 цифр GTIN, также поддерживаем полные 14.
    # Не ищем 3103 внутри самого GTIN или номера партии.
    match = re.match(r"^(?:(?:01|\(01\))[0-9]{13,14})?(?:(?:11|\(11\))[0-9]{6})?"
                     r"(?:3103|\(3103\))([0-9]{6})", value)
    if not match:
        raise ValueError("В bt_ean128 не найдено поле веса 3103 с шестью цифрами.")
    start, end = match.span(1)
    return value[:start] + _barcode_weight(weight_text, 6) + value[end:]


class LabelJobWriter:
    """Создаёт BTXML-файлы заданий печати в папке Integration Builder."""

    def __init__(self, directory: Path | str | None = None) -> None:
        self._directory = Path(directory) if directory is not None else default_inbox_dir()

    @property
    def directory(self) -> Path:
        return self._directory

    @property
    def pdf_directory(self) -> Path:
        """Папка, куда BarTender сохраняет PDF вместо печати на принтер."""
        return self._directory.resolve().parent / PDF_DIR_NAME

    @staticmethod
    def _clear_directory(directory: Path) -> int:
        if not directory.is_dir():
            return 0
        removed = 0
        first_error = None
        for entry in directory.iterdir():
            if entry.is_file():
                try:
                    entry.unlink()
                except FileNotFoundError:
                    continue
                except OSError as error:
                    first_error = first_error or error
                    continue
                removed += 1
        if first_error is not None:
            raise first_error
        return removed

    def clear(self) -> int:
        """Удаляет все файлы очереди заданий в папке Integration Builder."""
        return self._clear_directory(self._directory)

    def clear_pdfs(self) -> int:
        """Удаляет все файлы из папки bartender_pdf."""
        return self._clear_directory(self.pdf_directory)

    def write(
        self,
        *,
        label_id: UUID | str,
        label_path: str,
        printer: str,
        label_type: str,
        fields,
        weight: float,
        pack_weights: tuple[float, ...] = (),
        copies: int = 1,
        created_at: datetime | None = None,
    ) -> Path:
        created = created_at or datetime.now().astimezone()
        weight_text = format_weight(weight)

        printer = (printer or "").strip() or "PDF"
        if not label_path.strip() or int(copies) < 1:
            raise ValueError("Укажите шаблон и положительное количество копий.")

        root = ET.Element("XMLScript", Version="2.0")
        command = ET.SubElement(root, "Command", Name=str(label_id))
        job = ET.SubElement(command, "Print")
        ET.SubElement(job, "Format", CloseAtEndOfJob="true").text = label_path.replace("/", "\\")
        setup = ET.SubElement(job, "PrintSetup")
        ET.SubElement(setup, "IdenticalCopiesOfLabel").text = str(int(copies))
        pdf = printer.casefold() in ("microsoft print to pdf", "pdf")
        ET.SubElement(setup, "Printer").text = "PDF" if pdf else printer
        if pdf:
            folder = self.pdf_directory
            folder.mkdir(parents=True, exist_ok=True)
            stamp = created.isoformat(timespec="microseconds").replace(":", "-").replace("+", "-")
            filename = f"{stamp}_{label_type}_{weight_text}.pdf"
            ET.SubElement(setup, "PrintToFileName", MakeUnique="true",
                          SelectAtPrintTime="false").text = str(folder / filename)

        total = str(label_type).casefold() == "итоговая"
        # В кэше могут остаться нумерованные веса из старой версии BTW.
        values = {name: value for name, value in fields
                  if not name or not re.fullmatch(r"weight_?[0-9]+", name, re.I)}
        if total:
            for index in range(7):
                values[f"weight_{index + 1}"] = (
                    format_weight(pack_weights[index]) if index < len(pack_weights) else ""
                )
        for name, value in values.items():
            if not name or name in RESERVED_COLUMNS or name in SYSTEM_FIELD_NAMES:
                continue
            if name.casefold() in WEIGHT_ALIASES:
                value = weight_text
            elif not total and name.casefold() == "bt_shtrih":
                value = _unit_barcode(str(value or ""), weight_text)
            elif total and name.casefold() == "bt_ean128":
                value = _total_barcode(str(value or ""), weight_text)
            source = ET.SubElement(job, "NamedSubString", Name=name)
            ET.SubElement(source, "Value").text = "" if value is None else str(value)
        ET.indent(root, space="  ")

        self._directory.mkdir(parents=True, exist_ok=True)
        slug = "total" if total else "unit"
        stem = f"{created.strftime('%Y%m%d_%H%M%S_%f')}_{slug}_{uuid4().hex[:8]}"
        return self._publish(stem, ET.tostring(root, encoding="utf-8", xml_declaration=True))

    def reprint(self, original: Path) -> Path:
        """BarTender меняет расширение файла при приёме и при ошибке."""
        if original.parent != self._directory:
            raise ValueError("Задание не принадлежит текущей очереди")
        for source in (original, original.with_suffix(".received"), original.with_suffix(".failed")):
            try:
                data = source.read_bytes()
            except FileNotFoundError:
                continue
            stem = f"{datetime.now():%Y%m%d_%H%M%S_%f}_repeat_{uuid4().hex[:8]}"
            return self._publish(stem, data)
        raise FileNotFoundError(f"В очереди нет задания {original.stem}")

    def _publish(self, stem: str, data: bytes) -> Path:
        target = self._directory / f"{stem}.btxml"
        temporary = self._directory / f".{stem}.tmp"
        try:
            temporary.write_bytes(data)
            os.replace(temporary, target)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        return target
