"""Фоновая запись единичных и итоговых этикеток в PostgreSQL."""

from __future__ import annotations

from datetime import datetime
from queue import SimpleQueue
from threading import Thread
from typing import TYPE_CHECKING

import db_connection

if TYPE_CHECKING:
    from arm import LabelContext


def save_history(config: dict, queue: SimpleQueue, context: LabelContext, label_type: str,
                 weight: float, source: str, created_at: datetime) -> None:
    settings = dict(config)

    def save() -> None:
        try:
            db_connection.save_label_creation(
                settings,
                label_id=context.record_id,
                label_path=context.label_path,
                label_type=label_type,
                article=context.article,
                label_name=context.label_name,
                weight=weight,
                source=source,
                created_at=created_at,
            )
        except Exception as error:
            queue.put(("log", f"Ошибка записи истории этикетки: {error}"))

    Thread(target=save, daemon=True).start()
