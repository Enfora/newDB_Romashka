"""Опрос сетевых весов в рабочем потоке."""

import socket
import urllib.error
import urllib.request
from queue import SimpleQueue
from threading import Event


def poll_scales(ip_address: str, interval: float, stop_event: Event, queue: SimpleQueue) -> None:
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
