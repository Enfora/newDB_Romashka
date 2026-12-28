"""Обработчик событий АРМ и алгоритм взвешивания.

Логика взвешивания перенесена из проекта Miniv3 (classApp.py):
опрос весов в отдельном потоке, определение стабильного веса, накопление
изделий в пачке. После получения веса АРМ создаёт файл-задание для
BarTender Integration Builder в папке ``bartender_inbox``.
"""

from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from functools import partial
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event, Thread
from typing import TYPE_CHECKING
from uuid import UUID

from PySide6.QtCore import QObject, Property, QTimer, Signal, Slot

from scale_client import poll_scales
from label_jobs import LabelJobWriter
from label_records import SYSTEM_FIELD_DEFAULTS, with_system_fields
from qt_models import TableModel
from total_label import KIND_TITLE as TOTAL_KIND_TITLE, write_total_label_job
from unit_label import KIND_TITLE as UNIT_KIND_TITLE, write_unit_label_job

if TYPE_CHECKING:
    from qt_controller import AppController

_DEFAULTS = dict(SYSTEM_FIELD_DEFAULTS)
_PIECE_WEIGHT_RE = re.compile(r"^(\d{1,12})(?:[.,](\d{1,3}))?$")
_PIECE_COUNT_MAX = 99999


def parse_piece_weight(value) -> float | None:
    """Проверяет вес в формате 15.3 и возвращает значение в кг."""
    text = str(value or "").strip().replace(" ", "")
    match = _PIECE_WEIGHT_RE.fullmatch(text)
    if match is None:
        return None
    whole, fraction = match.groups()
    try:
        weight = Decimal(f"{whole}.{(fraction or '0').ljust(3, '0')}")
    except InvalidOperation:
        return None
    if weight <= 0:
        return None
    return float(weight)


@dataclass(frozen=True)
class LabelContext:
    record_id: UUID
    label_path: str
    operator_number: str
    article: str
    label_name: str
    fields: tuple[tuple[str, str], ...]
    pieces_entry: int
    date_expiration_days: int
    unit_printer: str
    total_printer: str
    ip_address: str = ""
    label_type: str = "Штучная"

    @property
    def display(self) -> str:
        parts = [self.operator_number, self.article, self.label_name]
        text = " — ".join(part for part in parts if part)
        return text or self.label_path


class ArmService(QObject):
    stateChanged = Signal()
    currentWeightChanged = Signal()
    totalWeightChanged = Signal()
    selectedLabelChanged = Signal()

    def __init__(self, log, context_provider, parent=None, job_writer=None) -> None:
        super().__init__(parent)
        self._log = log
        self._context_provider = context_provider
        self._job_writer = job_writer or LabelJobWriter()
        self._running = False
        self._current_weight = 0.0
        self._status = "Остановлено"
        self._count_pieces = 0
        self._total_weight = 0.0
        self._pack_weights: list[float] = []
        self._pack_total_logged = False
        self._array_weight: list[float] = []
        self._stable_weight = 0.0
        self._queue: SimpleQueue = SimpleQueue()
        self._stop_event = Event()
        self._thread: Thread | None = None
        self._poll_interval = 1.0
        self._stability_threshold = 5
        self._zero_threshold = 0.02
        self._ip_address = ""
        self._history_jobs: list[Path | None] = []
        self._history = TableModel(("Время создания", "Тип этикетки", "Вес, кг", "Источник"), self)
        self._history.set_bold_rule(3, "Итоговый вес")
        self._contexts: dict[UUID, LabelContext] = {}
        self._selected_id: UUID | None = None
        self._active_context: LabelContext | None = None
        self._total_context: LabelContext | None = None
        self._total_record_id: UUID | None = None
        self._timer = QTimer(self, interval=40)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    @Property(str, notify=selectedLabelChanged)
    def selectedLabelId(self) -> str:
        return "" if self._selected_id is None else str(self._selected_id)

    @Property(str, notify=stateChanged)
    def totalLabelId(self) -> str:
        return "" if self._total_record_id is None else str(self._total_record_id)

    def _display_context(self) -> LabelContext | None:
        context = self._contexts.get(self._selected_id) if self._selected_id is not None else None
        if context is None:
            context = self._active_context
        return context

    @Property(str, notify=selectedLabelChanged)
    def selectedLabelText(self) -> str:
        context = self._display_context()
        return context.display if context is not None else ""

    @Property(str, notify=selectedLabelChanged)
    def selectedArticle(self) -> str:
        context = self._display_context()
        return context.article if context is not None else ""

    @Property(str, notify=selectedLabelChanged)
    def selectedLabelName(self) -> str:
        context = self._display_context()
        return context.label_name if context is not None else ""

    @staticmethod
    def _build_context(record, fields, label_type: str | None = None) -> LabelContext:
        prepared = with_system_fields([(str(name), str(value)) for name, value in fields])
        values = dict(prepared)
        try:
            pieces = int(values.get("pieces_entry", SYSTEM_FIELD_DEFAULTS[0][1]))
        except (TypeError, ValueError):
            pieces = int(SYSTEM_FIELD_DEFAULTS[0][1])
        if pieces <= 0:
            pieces = int(SYSTEM_FIELD_DEFAULTS[0][1])
        try:
            expiration_days = int(values.get("date_Expiration", SYSTEM_FIELD_DEFAULTS[1][1]))
        except (TypeError, ValueError):
            expiration_days = int(SYSTEM_FIELD_DEFAULTS[1][1])
        return LabelContext(
            record_id=record.id,
            label_path=record.label_path,
            operator_number=record.operator_number,
            article=record.article,
            label_name=record.label_name,
            fields=tuple(prepared),
            pieces_entry=pieces,
            date_expiration_days=expiration_days,
            unit_printer=record.unit_printer.strip() or "PDF",
            total_printer=record.total_printer.strip() or "PDF",
            ip_address=str(getattr(record, "ip_address", "") or "").strip(),
            label_type=label_type or getattr(record, "label_type", "Штучная") or "Штучная",
        )

    def select_label(self, record, fields) -> None:
        context = self._build_context(record, fields)
        self._contexts[record.id] = context
        self._selected_id = record.id
        self.selectedLabelChanged.emit()
        self.stateChanged.emit()

    def select_total_label(self, record, fields) -> None:
        """Запоминает итоговую этикетку с тем же артикулом для печати итога."""
        self._total_context = self._build_context(record, fields, label_type="Итоговая")
        self._total_record_id = record.id
        self.stateChanged.emit()

    def clear_total_label(self) -> None:
        if self._total_context is None and self._total_record_id is None:
            return
        self._total_context = None
        self._total_record_id = None
        self.stateChanged.emit()

    def total_context(self) -> LabelContext | None:
        return self._total_context

    def select_cached(self, record_id: UUID) -> bool:
        if record_id not in self._contexts:
            return False
        self._selected_id = record_id
        self.selectedLabelChanged.emit()
        self.stateChanged.emit()
        return True

    def invalidate_label(self, record_id: UUID) -> None:
        self._contexts.pop(record_id, None)
        if self._total_record_id == record_id:
            self._total_context = None
            self._total_record_id = None
            self.stateChanged.emit()

    def forget_label(self, record_id: UUID) -> None:
        self._contexts.pop(record_id, None)
        if self._total_record_id == record_id:
            self._total_context = None
            self._total_record_id = None
            self.stateChanged.emit()
        if self._selected_id == record_id:
            self._selected_id = None
            self.selectedLabelChanged.emit()
            self.stateChanged.emit()

    def selected_context(self) -> LabelContext | None:
        if self._active_context is not None:
            return self._active_context
        if self._selected_id is None:
            return None
        return self._contexts.get(self._selected_id)

    @Property(bool, notify=stateChanged)
    def running(self) -> bool:
        return self._running

    @Property(float, notify=currentWeightChanged)
    def currentWeight(self) -> float:
        return self._current_weight

    @Property(str, notify=currentWeightChanged)
    def currentWeightText(self) -> str:
        return f"{self._current_weight:.3f}"

    @Property(str, notify=stateChanged)
    def status(self) -> str:
        return self._status

    @Property(int, notify=stateChanged)
    def countPieces(self) -> int:
        return self._count_pieces

    @Property(int, notify=stateChanged)
    def packSize(self) -> int:
        context = self.selected_context()
        return context.pieces_entry if context is not None else int(_DEFAULTS.get("pieces_entry", "4"))

    @Property(float, notify=totalWeightChanged)
    def totalWeight(self) -> float:
        return self._total_weight

    @Property(str, notify=totalWeightChanged)
    def totalWeightText(self) -> str:
        return f"{self._total_weight:.3f}"

    @Property(QObject, constant=True)
    def history(self):
        return self._history

    def _parse_settings(self, config: dict) -> None:
        try:
            interval = float(str(config.get("poll_interval", "0.01")).strip())
        except (TypeError, ValueError):
            interval = 1.0
        self._poll_interval = interval if interval > 0 else 1.0
        try:
            threshold = int(str(config.get("stability_threshold", "5")).strip())
        except (TypeError, ValueError):
            threshold = 5
        self._stability_threshold = threshold if threshold > 0 else 5
        try:
            zero = float(str(config.get("zero_threshold", "0.02")).strip())
        except (TypeError, ValueError):
            zero = 0.02
        self._zero_threshold = zero if zero >= 0 else 0.02

    def _context_value(self, name: str) -> str:
        context = self.selected_context()
        if context is not None:
            if name == "pieces_entry":
                return str(context.pieces_entry)
            if name == "date_Expiration":
                return str(context.date_expiration_days)
            if name == "article":
                return context.article
            values = dict(context.fields)
            if name in values:
                return values[name]
        try:
            fallback = self._context_provider() or {}
        except Exception:
            fallback = {}
        return str(fallback.get(name, _DEFAULTS.get(name, "")))

    @Slot()
    def clearPrintInbox(self) -> None:
        try:
            removed = self._job_writer.clear()
        except OSError as error:
            self._log(f"Не удалось полностью очистить очередь печати: {error}")
            return
        if removed:
            self._log(f"Из очереди печати удалено файлов: {removed}.")

    @Slot()
    def clearPdfOutput(self) -> None:
        try:
            removed = self._job_writer.clear_pdfs()
        except OSError as error:
            self._log(f"Не удалось полностью очистить папку PDF: {error}")
            return
        if removed:
            self._log(f"Из папки PDF удалено файлов: {removed}.")

    @Slot(int, str, result=bool)
    def printPieceLabels(self, count: int, weight_text: str) -> bool:
        """Печать штучных этикеток выбранного артикула с заданным весом и числом копий."""
        context = self._contexts.get(self._selected_id) if self._selected_id is not None else None
        if context is None:
            self._log("Не выбрана штучная этикетка для печати.")
            return False
        if context.label_type.casefold() == "итоговая":
            self._log("Печать штучных этикеток недоступна для итоговой этикетки.")
            return False
        if count < 1 or count > _PIECE_COUNT_MAX:
            self._log(f"Количество этикеток должно быть от 1 до {_PIECE_COUNT_MAX}.")
            return False
        weight = parse_piece_weight(weight_text)
        if weight is None:
            self._log("Укажите вес в формате 15.3 (больше нуля, не более 3 знаков после запятой).")
            return False
        created_at = datetime.now().astimezone()
        builder = partial(write_unit_label_job, copies=count)
        path = self._write_label_job(builder, UNIT_KIND_TITLE, context, weight,
                                     context.unit_printer, created_at)
        if path is None:
            return False
        self._log(f"Отправлено на печать штучных этикеток: {count} шт., вес {weight:.3f} кг.")
        return True

    def _clear_history(self) -> None:
        self._history_jobs.clear()
        self._history.replace([])

    @Slot()
    def closeSession(self) -> None:
        if self._running or self._history.rowCount():
            self.stop()
        self._set_current_weight(0.0)
        self._clear_history()
        self.clearPrintInbox()

    def start(self, config: dict) -> None:
        if self._running:
            return
        context = self.selected_context()
        if context is not None:
            self._active_context = context
        else:
            self._log("Не выбрана этикетка для работы АРМ.")
            return
        self._parse_settings(config)
        self._ip_address = context.ip_address
        self._running = True
        self._status = "Взвешивание запущено"
        self._count_pieces = 0
        self._set_total_weight(0.0)
        self.totalWeightChanged.emit()
        self._pack_weights = []
        self._pack_total_logged = False
        self._array_weight = []
        self._stable_weight = 0.0
        self._set_current_weight(0.0)
        self._clear_history()
        self._stop_event = Event()
        self._queue = SimpleQueue()
        self._log("Старт взвешивания.")
        self.stateChanged.emit()
        if not self._ip_address:
            self._queue.put(("error", "Ошибка опроса весов: не указан IP-адрес весов в рабочем месте оператора."))
            return
        self._thread = Thread(
            target=poll_scales,
            args=(self._ip_address, self._poll_interval, self._stop_event, self._queue),
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._running = False
        self._active_context = None
        self._thread = None
        self._array_weight = []
        self._stable_weight = 0.0
        self._pack_weights = []
        self._pack_total_logged = False
        self._count_pieces = 0
        self._set_total_weight(0.0)
        self._status = "Остановлено"
        self._log("Окончание взвешивания.")
        self.stateChanged.emit()

    def close_pack(self) -> None:
        if not self._pack_weights:
            return
        total = self._total_weight
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        self._log("-------------------------------------")
        self._log(f"Пачка закрыта. Вес: {total:.3f} кг")
        self._log(timestamp + f" НАКОПЛЕННЫЙ ВЕС: {total:.3f}")
        context = self.selected_context()
        if not self._pack_total_logged:
            self._record_total_weight(context, total, datetime.now().astimezone())
            self._pack_total_logged = True
        self._pack_weights = []
        self._count_pieces = 0
        self._set_current_weight(0.0)
        self._status = f"Пачка закрыта. Итоговый вес: {total:.3f} кг"
        self.stateChanged.emit()

    def _record_created_label(self, context: LabelContext, weight: float, source: str, created_at: datetime) -> None:
        timestamp = created_at.strftime("%Y-%m-%d %H:%M:%S")
        rows = self._history.rows()
        rows.append((timestamp, context.label_type, f"{weight:.3f}", source))
        path = self._write_label_job(write_unit_label_job, UNIT_KIND_TITLE, context, weight,
                                     context.unit_printer, created_at)
        self._history_jobs.append(path)
        self._history.replace(rows)

    def _record_total_weight(self, context: LabelContext | None, weight: float, created_at: datetime) -> None:
        timestamp = created_at.strftime("%Y-%m-%d %H:%M:%S")
        rows = self._history.rows()
        rows.append((timestamp, "Итоговая", f"{weight:.3f}", "Итоговый вес"))
        total_context = self._total_context
        path = None
        if total_context is None:
            article = context.article if context is not None else ""
            self._log(f"Итоговая этикетка для артикула «{article}» не найдена.")
        else:
            builder = partial(write_total_label_job, pack_weights=tuple(self._pack_weights))
            path = self._write_label_job(builder, TOTAL_KIND_TITLE, total_context, weight,
                                         total_context.total_printer, created_at)
        self._history_jobs.append(path)
        self._history.replace(rows)

    def _set_current_weight(self, weight: float) -> None:
        weight = max(0.0, float(weight))
        if weight != self._current_weight:
            self._current_weight = weight
            self.currentWeightChanged.emit()

    def _set_total_weight(self, weight: float) -> None:
        weight = max(0.0, float(weight))
        if weight != self._total_weight:
            self._total_weight = weight
            self.totalWeightChanged.emit()

    def _poll(self) -> None:
        changed_weight = False
        state_dirty = False
        while True:
            try:
                kind, payload = self._queue.get_nowait()
            except Empty:
                break
            if kind == "log":
                self._log(payload)
            elif kind == "error":
                self._status = payload
                self._log(payload)
                state_dirty = True
            elif kind == "weight" and self._running:
                self._set_current_weight(payload)
                changed_weight = True
                self._process_weight(payload, manual=False)
        if changed_weight:
            state_dirty = True
        if state_dirty:
            self.stateChanged.emit()

    def _process_weight(self, weight: float, manual: bool) -> None:
        if not manual and not self._running:
            return
        if weight <= self._zero_threshold:
            self._array_weight.clear()
            self._stable_weight = 0.0
            return
        if manual:
            self._register_weight(weight, "Тест")
            return
        if len(self._array_weight) < self._stability_threshold:
            self._array_weight.append(weight)
        else:
            if len(set(self._array_weight)) == 1:
                weight_value = self._array_weight[0]
                rounded_weight = round(weight_value, 2)
                rounded_stable = round(self._stable_weight, 2)
                if abs(rounded_stable - rounded_weight) >= 0.02:
                    self._stable_weight = weight_value
                    self._register_weight(weight_value, "Весы")
            self._array_weight.clear()

    def _register_weight(self, weight: float, event_prefix: str = "") -> None:
        try:
            pieces = int(self._context_value("pieces_entry"))
        except (TypeError, ValueError):
            pieces = int(_DEFAULTS.get("pieces_entry", "4"))
        if pieces <= 0:
            pieces = int(_DEFAULTS.get("pieces_entry", "4"))
        if self._count_pieces == 0:
            self._set_total_weight(0.0)
            self._pack_weights = []
            self._pack_total_logged = False
        self._count_pieces += 1
        piece_number = self._count_pieces
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        self._set_total_weight(self._total_weight + weight)
        self._pack_weights.append(weight)
        source = event_prefix or "Весы"
        context = self.selected_context()
        if context is not None:
            created_at = datetime.now().astimezone()
            self._record_created_label(context, weight, source, created_at)
        self._log(f"Текущий вес: {weight:.3f}")
        self._log(f"{piece_number}/{pieces}  {timestamp}    {weight:.3f} кг")
        if piece_number == pieces:
            self._log("-------------------------------------")
            self._log(f"ОБЩИЙ ВЕС РАВЕН            {self._total_weight:.3f} кг")
            if context is not None and not self._pack_total_logged:
                self._record_total_weight(context, self._total_weight, datetime.now().astimezone())
                self._pack_total_logged = True
            self._count_pieces = 0
            # При показе общего веса сбрасываем устаревшее значение текущего веса.
            self._set_current_weight(0.0)
        self._status = f"Взвешивание запущено: {self._count_pieces}/{pieces}"
        self.stateChanged.emit()

    def test_weight(self, config: dict) -> None:
        """Кнопка «Тест»: генерирует вес и регистрирует одно измерение."""
        self._parse_settings(config)
        try:
            pieces = int(self._context_value("pieces_entry"))
        except (TypeError, ValueError):
            pieces = int(_DEFAULTS.get("pieces_entry", "4"))
        if pieces <= 0:
            pieces = int(_DEFAULTS.get("pieces_entry", "4"))
        minimum = max(1, int(self._zero_threshold * 1000) + 1)
        remaining = max(1, pieces - self._count_pieces)
        used = round(self._total_weight * 1000) if self._count_pieces else 0
        maximum = min(99999, (999999 - used) // remaining)
        if minimum > maximum:
            self._log("Тест: с этим порогом нуля превышен допустимый вес.")
            return
        kg, grams = divmod(random.randint(minimum, maximum), 1000)
        weight = float(f"{kg}.{grams:03d}")
        self._set_current_weight(weight)
        self._log(f"Тест: сгенерирован вес {weight:.3f} кг")
        self._process_weight(weight, manual=True)


    def _write_label_job(self, builder, kind_title: str, context: LabelContext, weight: float, printer: str,
                         created_at: datetime) -> Path | None:
        try:
            path = builder(self._job_writer, context, weight=weight, printer=printer, created_at=created_at)
        except Exception as error:
            self._log(f"Ошибка формирования файла задания печати ({kind_title}): {error}")
            return
        self._log(f"Файл задания печати ({kind_title}) создан: {path.name} -> {printer or 'принтер по умолчанию'}.")

        return path

    @Slot(int, result=bool)
    def canPrintHistory(self, row: int) -> bool:
        return 0 <= row < len(self._history_jobs) and self._history_jobs[row] is not None

    @Slot(int)
    def printHistory(self, row: int) -> None:
        if not self.canPrintHistory(row):
            return
        try:
            path = self._job_writer.reprint(self._history_jobs[row])
        except OSError as error:
            self._status = f"Повторная печать невозможна: {error}"
            self._log(self._status)
            self.stateChanged.emit()
            return
        self._log(f"Повторная печать из очереди: {path.name}")


def open_arm_form(controller: "AppController") -> None:
    """Событие кнопки «АРМ»: открывает модальное окно АРМ."""
    controller.armRequested.emit()


def open_piece_print_form(controller: "AppController") -> None:
    """Событие кнопки «ШТУЧ»: открывает окно печати штучных этикеток."""
    controller.piecePrintRequested.emit()


def start_weighing(controller: "AppController") -> None:
    """Кнопка «Начать» в окне АРМ."""
    controller._arm.start(dict(controller._config))


def stop_weighing(controller: "AppController") -> None:
    """Кнопка «Остановить» в окне АРМ."""
    controller._arm.stop()


def close_pack(controller: "AppController") -> None:
    """Кнопка «Закрыть пачку» в окне АРМ."""
    controller._arm.close_pack()


def test_weight(controller: "AppController") -> None:
    """Кнопка «Тест» в окне АРМ."""
    controller._arm.test_weight(dict(controller._config))
