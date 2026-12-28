"""Формирование файла-задания итоговой (общей) этикетки."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from label_jobs import LabelJobWriter

LABEL_TYPE = "Итоговая"
KIND = "total"
KIND_TITLE = "итоговая"


def write_total_label_job(
    writer: LabelJobWriter,
    context,
    *,
    weight: float,
    pack_weights: tuple[float, ...],
    printer: str,
    created_at: datetime | None = None,
) -> Path:
    """Создаёт XML-задание печати итоговой этикетки из её кэшированных полей."""
    created = created_at or datetime.now().astimezone()
    return writer.write(
        label_id=context.record_id,
        label_path=context.label_path,
        printer=printer,
        label_type=LABEL_TYPE,
        fields=list(context.fields),
        weight=weight,
        pack_weights=pack_weights,
        created_at=created,
    )
