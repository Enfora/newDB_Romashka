"""Получение списка принтеров, установленных в системе."""

from __future__ import annotations


def available_printers() -> list[str]:
    """Возвращает имена локальных и подключённых принтеров (как в Miniv3)."""
    try:
        import win32print
    except Exception:
        return []
    try:
        return [
            printer[2]
            for printer in win32print.EnumPrinters(
                win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
            )
        ]
    except Exception:
        return []
