"""Обработчик событий АРМ и алгоритм взвешивания.

Логика взвешивания перенесена из проекта Miniv3 (classApp.py):
опрос весов в отдельном потоке, определение стабильного веса, накопление
изделий в пачке. После получения веса АРМ создаёт файл-задание для
BarTender Integration Builder в папке ``bartender_inbox``.
"""

from __future__ import annotations

import random
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from queue import Empty, SimpleQueue
from threading import Event, Thread
from typing import TYPE_CHECKING
from uuid import UUID

from PySide6.QtCore import QObject, Property, QTimer, Signal

import db_connection
from label_jobs import LabelJobWriter
from label_records import SYSTEM_FIELD_DEFAULTS, with_system_fields
from qt_models import TableModel
from total_label import KIND_TITLE as TOTAL_KIND_TITLE, write_total_label_job
from unit_label import KIND_TITLE as UNIT_KIND_TITLE, write_unit_label_job

if TYPE_CHECKING:
    from qt_controller import AppController

_DEFAULTS = dict(SYSTEM_FIELD_DEFAULTS)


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
        self._config: dict = {}
        self._last_unit_weight = 0.0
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
    def _build_context(record, fields, config: dict, label_type: str | None = None) -> LabelContext:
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
            unit_printer=(str(getattr(record, "unit_printer", "") or "").strip()
                          or str(config.get("unit_printer", "")).strip()),
            total_printer=(str(getattr(record, "total_printer", "") or "").strip()
                           or str(config.get("total_printer", "")).strip()),
            ip_address=str(getattr(record, "ip_address", "") or "").strip(),
            label_type=label_type or getattr(record, "label_type", "Штучная") or "Штучная",
        )

    def select_label(self, record, fields, config: dict) -> None:
        context = self._build_context(record, fields, config)
        self._contexts[record.id] = context
        self._selected_id = record.id
        self.selectedLabelChanged.emit()
        self.stateChanged.emit()

    def select_total_label(self, record, fields, config: dict) -> None:
        """Запоминает итоговую этикетку с тем же артикулом для печати итога."""
        self._total_context = self._build_context(record, fields, config, label_type="Итоговая")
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

    @Property(str, constant=True)
    def historyTableName(self) -> str:
        return db_connection.LABEL_CREATION_HISTORY_TABLE

    def _parse_settings(self, config: dict) -> None:
        self._config = dict(config)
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
        try:
            removed = self._job_writer.clear()
        except Exception as error:
            self._log(f"Ошибка очистки очереди заданий печати: {error}")
        else:
            if removed:
                self._log(f"Очередь заданий печати очищена: удалено файлов — {removed}.")
        self._running = True
        self._status = "Взвешивание запущено"
        self._count_pieces = 0
        self._set_total_weight(0.0)
        self.totalWeightChanged.emit()
        self._pack_weights = []
        self._pack_total_logged = False
        self._array_weight = []
        self._stable_weight = 0.0
        self._last_unit_weight = 0.0
        self._set_current_weight(0.0)
        self._history.replace([])
        self._stop_event = Event()
        self._queue = SimpleQueue()
        self._log("Старт взвешивания.")
        self.stateChanged.emit()
        if not self._ip_address:
            self._queue.put(("error", "Ошибка опроса весов: не указан IP-адрес весов в рабочем месте оператора."))
            return
        self._thread = Thread(
            target=self._poll_scales,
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
        self._last_unit_weight = 0.0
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
        self._history.replace(rows)
        config = dict(self._config)

        def save() -> None:
            try:
                db_connection.save_label_creation(
                    config,
                    label_id=context.record_id,
                    label_path=context.label_path,
                    label_type=context.label_type,
                    article=context.article,
                    label_name=context.label_name,
                    weight=weight,
                    source=source,
                    created_at=created_at,
                )
            except Exception as error:
                self._queue.put(("log", f"Ошибка записи истории этикетки: {error}"))

        Thread(target=save, daemon=True).start()

    def _record_total_weight(self, context: LabelContext | None, weight: float, created_at: datetime) -> None:
        timestamp = created_at.strftime("%Y-%m-%d %H:%M:%S")
        rows = self._history.rows()
        rows.append((timestamp, "Итоговая", f"{weight:.3f}", "Итоговый вес"))
        self._history.replace(rows)
        total_context = self._total_context
        history_context = total_context or context
        if history_context is not None:
            config = dict(self._config)

            def save() -> None:
                try:
                    db_connection.save_label_creation(
                        config,
                        label_id=history_context.record_id,
                        label_path=history_context.label_path,
                        label_type="Итоговая",
                        article=history_context.article,
                        label_name=history_context.label_name,
                        weight=weight,
                        source="Итоговый вес",
                        created_at=created_at,
                    )
                except Exception as error:
                    self._queue.put(("log", f"Ошибка записи истории этикетки: {error}"))

            Thread(target=save, daemon=True).start()
        if total_context is None:
            fallback = context or history_context
            article = fallback.article if fallback is not None else ""
            self._log(f"Итоговая этикетка для артикула «{article}» не найдена; файл итоговой этикетки не создан.")
            return
        self._write_total_job(total_context, weight, self._resolve_printer(total_context, "total"),
                              created_at=created_at)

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

    def _poll_scales(self, ip_address: str, interval: float, stop_event: Event, queue: SimpleQueue) -> None:
        url = f"http://{ip_address}/rawdata.html"
        last_error = None
        while not stop_event.is_set():
            try:
                request = urllib.request.Request(url, headers={"Cache-Control": "no-cache"})
                with urllib.request.urlopen(request, timeout=2) as response:
                    if getattr(response, "status", 200) != 200:
                        raise OSError(f"Ошибка HTTP: {response.status} - {response.reason}")
                    data = response.read().decode("utf-8", errors="replace")
                lines = data.strip().splitlines()
                if not lines or not lines[0].strip():
                    raise ValueError("получены пустые данные от весов")
                weight = float(lines[0].strip())
                queue.put(("weight", max(weight, 0.0)))
                if last_error is not None:
                    queue.put(("log", "Связь с весами восстановлена."))
                    last_error = None
            except (TimeoutError, socket.timeout):
                message = "Таймаут: весы не ответили за 2 секунды"
                if message != last_error:
                    queue.put(("error", message))
                    last_error = message
            except urllib.error.HTTPError as error:
                message = f"Ошибка HTTP: {error.code} - {error.reason}"
                if message != last_error:
                    queue.put(("error", message))
                    last_error = message
            except urllib.error.URLError as error:
                message = f"Ошибка соединения с весами: {error.reason}"
                if message != last_error:
                    queue.put(("error", message))
                    last_error = message
            except ValueError as error:
                message = f"Ошибка данных весов: {error}"
                if message != last_error:
                    queue.put(("error", message))
                    last_error = message
            except Exception as error:
                message = f"Ошибка опроса весов: {error}"
                if message != last_error:
                    queue.put(("error", message))
                    last_error = message
            stop_event.wait(interval)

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
            elif kind == "weight":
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
        self._last_unit_weight = weight
        if context is not None:
            created_at = datetime.now().astimezone()
            self._record_created_label(context, weight, source, created_at)
            self._write_unit_job(context, weight, self._resolve_printer(context, "unit"),
                                 created_at=created_at)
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


    def _resolve_printer(self, context: LabelContext, kind: str, config: dict | None = None) -> str:
        settings = self._config if config is None else config
        printer = context.unit_printer if kind == "unit" else context.total_printer
        if printer:
            return printer
        key = "unit_printer" if kind == "unit" else "total_printer"
        return str((settings or {}).get(key, "")).strip()

    def _write_unit_job(self, context: LabelContext, weight: float, printer: str,
                        created_at: datetime | None = None) -> None:
        self._write_label_job(write_unit_label_job, UNIT_KIND_TITLE, context, weight, printer, created_at)

    def _write_total_job(self, context: LabelContext, weight: float, printer: str,
                         created_at: datetime | None = None) -> None:
        self._write_label_job(write_total_label_job, TOTAL_KIND_TITLE, context, weight, printer, created_at)

    def _write_label_job(self, builder, kind_title: str, context: LabelContext, weight: float, printer: str,
                         created_at: datetime | None) -> None:
        try:
            path = builder(self._job_writer, context, weight=weight, printer=printer, created_at=created_at)
        except Exception as error:
            self._log(f"Ошибка формирования файла задания печати ({kind_title}): {error}")
            return
        self._log(f"Файл задания печати ({kind_title}) создан: {path.name} -> {printer or 'принтер по умолчанию'}.")

    def print_selected(self, kind: str, config: dict) -> None:
        if kind == "total":
            context = self._total_context
            if context is None:
                unit = self._display_context()
                article = unit.article if unit is not None else ""
                self._log(f"Итоговая этикетка для артикула «{article}» не найдена.")
                return
        else:
            context = self._active_context if self._running else None
            if context is None and self._selected_id is not None:
                context = self._contexts.get(self._selected_id)
            if context is None:
                self._log("Не выбрана этикетка для печати.")
                return
        printer = self._resolve_printer(context, kind, config)
        if kind == "unit":
            weight = self._last_unit_weight if self._last_unit_weight else self._current_weight
        else:
            weight = self._total_weight if self._total_weight else self._current_weight
        kind_title = UNIT_KIND_TITLE if kind == "unit" else TOTAL_KIND_TITLE
        self._log(f"Формирование задания печати ({kind_title}): {context.display} -> {printer or 'принтер по умолчанию'}.")
        if kind == "unit":
            self._write_unit_job(context, weight, printer)
        else:
            self._write_total_job(context, weight, printer)


def open_arm_form(controller: "AppController") -> None:
    """Событие кнопки «АРМ»: открывает модальное окно АРМ."""
    controller.armRequested.emit()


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


def print_unit_label(controller: "AppController") -> None:
    """Кнопка «Печать штучной» в окне АРМ."""
    controller._arm.print_selected("unit", dict(controller._config))


def print_total_label(controller: "AppController") -> None:
    """Кнопка «Печать итоговой» в окне АРМ."""
    controller._arm.print_selected("total", dict(controller._config))
