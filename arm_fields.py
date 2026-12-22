"""Кэш значений полей этикетки для АРМ.

При открытии формы АРМ значения полей выбранной этикетки читаются из базы
данных один раз. При взвешивании меняется только вес, поэтому файл задания
печати формируется из сохранённого снимка полей и текущего веса без
повторных обращений к базе.
"""

from __future__ import annotations

from dataclasses import dataclass
from threading import RLock
from uuid import UUID

from label_records import SYSTEM_FIELD_DEFAULTS, LabelFields, LabelRecord, with_system_fields


def _parse_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_positive_int(value, default: int) -> int:
    parsed = _parse_int(value, default)
    return parsed if parsed > 0 else default


@dataclass(frozen=True)
class ArmLabelSnapshot:
    """Снимок значений полей этикетки, загруженный для работы АРМ."""

    record_id: UUID
    fields_key: tuple[UUID, str]
    label_path: str
    operator_number: str
    article: str
    label_name: str
    label_type: str
    fields: tuple[tuple[str, str], ...]
    pieces_entry: int
    date_expiration_days: int


@dataclass(frozen=True)
class ArmLabelSet:
    """Структура АРМ: снимок штучной этикетки и снимок итоговой этикетки."""

    unit: ArmLabelSnapshot
    total: ArmLabelSnapshot | None = None


def find_total_label(records, unit_record: LabelRecord) -> LabelRecord | None:
    """Находит итоговую этикетку с тем же артикулом, что и штучная."""
    article = unit_record.article.strip().casefold()
    candidates = [
        record for record in records
        if record.id != unit_record.id
        and record.label_type.strip().casefold() == "итоговая"
        and record.article.strip().casefold() == article
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda record: (
        record.operator_number != unit_record.operator_number,
        record.operator_number.casefold(), record.label_path.casefold(), str(record.id),
    ))
    return candidates[0]


class ArmFieldCache:
    """Хранит поля этикеток, прочитанные из БД один раз при открытии АРМ."""

    def __init__(self, loader) -> None:
        self._loader = loader
        self._entries: dict[tuple[UUID, str], ArmLabelSnapshot] = {}
        self._lock = RLock()

    def clear(self) -> None:
        """Сбрасывает кэш (вызывается при открытии формы АРМ)."""
        with self._lock:
            self._entries.clear()

    def invalidate(self, record_id: UUID) -> None:
        """Удаляет из кэша поля указанной этикетки."""
        with self._lock:
            for key in [key for key in self._entries if key[0] == record_id]:
                del self._entries[key]

    def has(self, record: LabelRecord) -> bool:
        with self._lock:
            return record.fields_key in self._entries

    def get(self, record: LabelRecord, config: dict, fields: LabelFields | None = None) -> ArmLabelSnapshot:
        """Возвращает снимок полей, читая их из БД только при первом обращении."""
        key = record.fields_key
        with self._lock:
            cached = self._entries.get(key)
        if cached is not None and fields is None:
            return cached

        source = list(fields) if fields is not None else list(self._loader(config, record))
        prepared = tuple(
            with_system_fields([(str(name), "" if value is None else str(value)) for name, value in source])
        )
        values = dict(prepared)
        defaults = dict(SYSTEM_FIELD_DEFAULTS)
        snapshot = ArmLabelSnapshot(
            record_id=record.id,
            fields_key=key,
            label_path=record.label_path,
            operator_number=record.operator_number,
            article=record.article,
            label_name=record.label_name,
            label_type=record.label_type,
            fields=prepared,
            pieces_entry=_parse_positive_int(values.get("pieces_entry"), int(defaults["pieces_entry"])),
            date_expiration_days=_parse_int(values.get("date_Expiration"), int(defaults["date_Expiration"])),
        )
        with self._lock:
            self._entries[key] = snapshot
        return snapshot
