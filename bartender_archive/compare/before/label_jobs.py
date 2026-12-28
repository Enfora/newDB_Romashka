"""Файлы-задания для BarTender Integration Builder.

АРМ не запускает BarTender через COM: после получения веса он складывает
XML-файл в папку ``bartender_inbox`` в каталоге программы. Integration Builder
на этой же машине отслеживает папку (File Trigger), разбирает XML (Parse XML)
и подставляет Named SubStrings.

Структура файла: корневой элемент ``LabelJob``, служебные элементы
``__label_id``, ``__label_type``, ``__label_path``, ``__printer``, ``__copies``,
``__created_at`` и контейнер ``Fields`` с элементами
``<Field Name="...">значение</Field>``. В ``Fields`` всегда есть поле
``weight`` (измеренный вес, три знака после точки); если среди полей этикетки
есть поле «weight»/«Вес», его значение также заменяется на вес.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4
import xml.etree.ElementTree as ET

INBOX_DIR_NAME = "bartender_inbox"
WEIGHT_FIELD = "weight"
WEIGHT_ALIASES = ("weight", "вес")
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


class LabelJobWriter:
    """Создаёт XML-файлы заданий печати в папке Integration Builder."""

    def __init__(self, directory: Path | str | None = None) -> None:
        self._directory = Path(directory) if directory is not None else default_inbox_dir()

    @property
    def directory(self) -> Path:
        return self._directory

    def clear(self) -> int:
        """Удаляет все файлы очереди заданий в папке Integration Builder."""
        if not self._directory.is_dir():
            return 0
        removed = 0
        for entry in self._directory.iterdir():
            if entry.is_file():
                try:
                    entry.unlink()
                except FileNotFoundError:
                    continue
                removed += 1
        return removed

    def write(
        self,
        *,
        label_id: UUID | str,
        label_path: str,
        printer: str,
        label_type: str,
        fields,
        weight: float,
        copies: int = 1,
        created_at: datetime | None = None,
    ) -> Path:
        created = created_at or datetime.now().astimezone()
        weight_text = format_weight(weight)

        field_columns: dict[str, str] = {}
        for name, value in fields:
            text_name = str(name)
            if not text_name or text_name in RESERVED_COLUMNS or text_name == WEIGHT_FIELD:
                continue
            field_columns[text_name] = "" if value is None else str(value)
        for name in list(field_columns):
            if name.casefold() in {alias.casefold() for alias in WEIGHT_ALIASES}:
                field_columns[name] = weight_text

        root = ET.Element("LabelJob")
        metadata = (
            ("__label_id", str(label_id)),
            ("__label_type", str(label_type)),
            ("__label_path", str(label_path)),
            ("__printer", str(printer or "")),
            ("__copies", str(int(copies))),
            ("__created_at", created.isoformat(timespec="seconds")),
        )
        for tag, text in metadata:
            ET.SubElement(root, tag).text = text
        fields_element = ET.SubElement(root, "Fields")
        ET.SubElement(fields_element, "Field", Name=WEIGHT_FIELD).text = weight_text
        for name, value in field_columns.items():
            ET.SubElement(fields_element, "Field", Name=name).text = value
        ET.indent(root, space="  ")

        self._directory.mkdir(parents=True, exist_ok=True)
        slug = "total" if str(label_type).casefold() == "итоговая" else "unit"
        stem = f"{created.strftime('%Y%m%d_%H%M%S_%f')}_{slug}_{uuid4().hex[:8]}"
        target = self._directory / f"{stem}.xml"
        temporary = self._directory / f".{stem}.tmp"
        try:
            tree = ET.ElementTree(root)
            with temporary.open("wb") as file:
                tree.write(file, encoding="utf-8", xml_declaration=True)
            os.replace(temporary, target)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        return target
