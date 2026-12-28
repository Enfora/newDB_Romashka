"""Формирование файла-задания штучной этикетки."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from label_jobs import LabelJobWriter

LABEL_TYPE = "Штучная"
KIND = "unit"
KIND_TITLE = "штучная"


def write_unit_label_job(
    writer: LabelJobWriter,
    context,
    *,
    weight: float,
    printer: str,
    copies: int = 1,
    created_at: datetime | None = None,
) -> Path:
    """Создаёт XML-задание печати штучной этикетки из кэшированных полей АРМ."""
    created = created_at or datetime.now().astimezone()
    return writer.write(
        label_id=context.record_id,
        label_path=context.label_path,
        printer=printer,
        label_type=LABEL_TYPE,
        fields=list(context.fields),
        weight=weight,
        copies=copies,
        created_at=created,
    )
