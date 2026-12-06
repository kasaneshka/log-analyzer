"""
Часть 2. Чтение и разбор лог-файлов.

Совместима с event_chains.py (часть 3).
Python 3.8+, только стандартная библиотека.

Формат результата: список словарей:
line, timestamp, level, component, request_id, message, text.

Поддерживаемые варианты:
1) 2025-03-14 10:00:00,120 INFO [api-gateway] req-501 message
2) 2025-03-14T10:00:00.120 [ERROR] storage: disk is full
3) 2025-03-14 10:00:00 ERROR component=storage request_id=req-1 message
Нераспознанные и пустые строки внутри корректного лога сохраняются,
чтобы номера последующих строк не смещались.
"""

import argparse
import json
import math
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path


MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MiB

# Время в начале строки. Поддерживаются миллисекунды/микросекунды,
# запятая или точка, Z и смещение часового пояса.
TIMESTAMP_RE = re.compile(
    r"^\s*(?P<date>\d{4}-\d{2}-\d{2})[ T]"
    r"(?P<hour>\d{2}):(?P<minute>\d{2}):(?P<second>\d{2})"
    r"(?P<fraction>[.,]\d+)?"
    r"(?P<zone>Z|[+-]\d{2}:?\d{2})?"
    r"(?P<rest>.*)$"
)

LEVEL_RE = re.compile(
    r"^\s*(?:\[(?P<bracket>TRACE|DEBUG|INFO|NOTICE|WARN|WARNING|"
    r"ERROR|FATAL|CRITICAL|SEVERE)\]|"
    r"(?P<plain>TRACE|DEBUG|INFO|NOTICE|WARN|WARNING|ERROR|"
    r"FATAL|CRITICAL|SEVERE)\b)",
    re.IGNORECASE,
)

COMPONENT_BRACKET_RE = re.compile(r"^\s*\[(?P<value>[^\]]+)\]")
COMPONENT_LABEL_RE = re.compile(
    r"^\s*(?:component\s*[=:]\s*)?(?P<value>[A-Za-zА-Яа-яЁё0-9_.-]+)\s*:"
    , re.IGNORECASE
)
COMPONENT_KV_RE = re.compile(
    r"^\s*component\s*=\s*(?P<value>[^\s,;]+)", re.IGNORECASE
)
REQUEST_ID_RE = re.compile(
    r"(?<![\w.-])(?:request[_-]?id\s*[=:]\s*|req(?:uest)?-[\w.-]+)"
    r"(?P<assigned>[\w.-]+)?",
    re.IGNORECASE,
)
ASSIGNED_ID_RE = re.compile(
    r"\b(?:request[_-]?id|requestId)\s*[=:]\s*(?P<id>[A-Za-z0-9_.:-]+)",
    re.IGNORECASE,
)
DIRECT_ID_RE = re.compile(r"(?<![\w.-])(?P<id>req-[A-Za-z0-9_.:-]+)", re.IGNORECASE)


class LogReadError(Exception):
    """Понятная ошибка чтения или проверки лог-файла."""


def _timestamp_to_epoch(match):
    """Преобразует дату и время в секунды Unix; допускает часы больше 23."""
    try:
        day = date.fromisoformat(match.group("date"))
        hour = int(match.group("hour"))
        minute = int(match.group("minute"))
        second = int(match.group("second"))
        fraction = match.group("fraction")
        microsecond = 0
        if fraction:
            digits = fraction[1:]
            microsecond = int((digits + "000000")[:6])

        zone_text = match.group("zone")
        tz = timezone.utc
        if zone_text and zone_text != "Z":
            sign = 1 if zone_text[0] == "+" else -1
            digits = zone_text[1:].replace(":", "")
            offset = timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
            tz = timezone(sign * offset)

        # timedelta также корректно обрабатывает время 25:00:00.
        moment = datetime(day.year, day.month, day.day, tzinfo=tz)
        moment += timedelta(
            hours=hour, minutes=minute, seconds=second, microseconds=microsecond
        )
        value = moment.timestamp()
        if not math.isfinite(value):
            return None
        return value
    except (ValueError, OverflowError, OSError):
        return None


def _extract_request_id(text):
    match = ASSIGNED_ID_RE.search(text)
    if match:
        return match.group("id"), text[:match.start()] + text[match.end():]
    match = DIRECT_ID_RE.search(text)
    if match:
        return match.group("id"), text[:match.start()] + text[match.end():]
    return None, text


def parse_line(raw_line, line_number):
    """
    Разбирает одну физическую строку.

    Даже если строка не распознана, возвращает запись с исходным номером,
    timestamp=None, пустым component и level='UNKNOWN'.
    """
    text = raw_line.rstrip("\r\n")
    result = {
        "line": line_number,
        "timestamp": None,
        "level": "UNKNOWN",
        "component": "",
        "request_id": None,
        "message": text.strip(),
        "text": text,
    }

    time_match = TIMESTAMP_RE.match(text)
    if not time_match:
        return result

    timestamp = _timestamp_to_epoch(time_match)
    rest = time_match.group("rest")

    level_match = LEVEL_RE.match(rest)
    if not level_match:
        return result

    level = (level_match.group("bracket") or level_match.group("plain")).upper()
    rest = rest[level_match.end():].lstrip()

    component = ""
    component_match = COMPONENT_BRACKET_RE.match(rest)
    if component_match:
        component = component_match.group("value").strip()
        rest = rest[component_match.end():].lstrip()
    else:
        component_match = COMPONENT_KV_RE.match(rest)
        if component_match:
            component = component_match.group("value").strip()
            rest = rest[component_match.end():].lstrip()
        else:
            component_match = COMPONENT_LABEL_RE.match(rest)
            if component_match:
                component = component_match.group("value").strip()
                rest = rest[component_match.end():].lstrip()

    request_id, message = _extract_request_id(rest)
    result.update({
        "timestamp": timestamp,
        "level": level,
        "component": component,
        "request_id": request_id,
        "message": message.strip(),
    })
    return result


def parse_lines(lines):
    """Разбирает последовательность строк, сохраняя нумерацию с единицы."""
    lines = list(lines)
    parsed = []
    recognized = 0

    for number, raw_line in enumerate(lines, start=1):
        if not isinstance(raw_line, str):
            raise TypeError("Каждая строка входных данных должна быть строкой")
        event = parse_line(raw_line, number)
        if event["timestamp"] is not None and event["level"] != "UNKNOWN":
            recognized += 1
        parsed.append(event)

    if not parsed or not any(line.strip() for line in lines):
        raise LogReadError("Файл пустой или содержит только пробельные символы")
    if recognized == 0:
        raise LogReadError(
            "Не удалось распознать формат файла: не найдено ни одной строки "
            "с датой, временем и уровнем сообщения"
        )
    return parsed


def read_log_file(file_path):
    """
    Читает .txt/.log в UTF-8 и возвращает список событий для build_chains().

    Ограничения кейса: размер не более 10 МБ.
    """
    path = Path(file_path)

    if path.suffix.lower() not in {".txt", ".log"}:
        raise LogReadError("Поддерживаются только файлы .txt и .log")

    try:
        size = path.stat().st_size
        if size > MAX_FILE_SIZE:
            raise LogReadError("Размер файла превышает ограничение 10 МБ")
        data = path.read_bytes()
    except OSError as exc:
        raise LogReadError("Не удалось открыть файл: {}".format(exc)) from exc

    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise LogReadError("Файл не является корректным текстом UTF-8") from exc

    # splitlines() убирает только символы перевода строки, не меняя текст строк.
    return parse_lines(content.splitlines())


def read_log_text(content):
    """То же самое для уже загруженного текстового содержимого (например, веб-формы)."""
    if isinstance(content, bytes):
        try:
            content = content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise LogReadError("Файл не является корректным текстом UTF-8") from exc
    if not isinstance(content, str):
        raise TypeError("Ожидалась строка или bytes")
    if len(content.encode("utf-8")) > MAX_FILE_SIZE:
        raise LogReadError("Размер файла превышает ограничение 10 МБ")
    return parse_lines(content.splitlines())


def main():
    parser = argparse.ArgumentParser(
        description="Прочитать лог-файл и вывести разобранные события в JSON."
    )
    parser.add_argument("file", help="Путь к файлу .txt или .log")
    args = parser.parse_args()

    try:
        events = read_log_file(args.file)
        json.dump(events, sys.stdout, ensure_ascii=False, allow_nan=False, indent=2)
        sys.stdout.write("\n")
    except LogReadError as exc:
        parser.exit(2, "Ошибка чтения лога: {}\n".format(exc))


if __name__ == "__main__":
    main()
