"""Часть 3. Группировка уже разобранных событий. Python 3.8+."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
import math
from collections.abc import Mapping
import re


# HTTP-ответ может быть записан с уровнем INFO.
HTTP_ERROR = re.compile(
    r"\b(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+\S+\s+(?:HTTP/\d(?:\.\d)?\"?\s+)?[45]\d\d\b"
    r"|\b(?:status(?:_code)?\s*[=:]\s*|HTTP/\d(?:\.\d)?\s+)[45]\d\d\b",
    re.IGNORECASE,
)


def signal(event):
    level = event["level"].strip().upper()
    if level in {"ERROR", "FATAL", "CRITICAL", "SEVERE"} or HTTP_ERROR.search(event["message"]):
        return "error"
    if level in {"WARN", "WARNING"}:
        return "warning"
    return "context"


def build_chains(events, window_seconds=5.0):
    """Формат записей и правила группировки описаны в PART3.md."""
    if not math.isfinite(window_seconds) or window_seconds < 0:
        raise ValueError("Окно должно быть конечным неотрицательным числом")

    # Читатель передаёт секунды на общей шкале времени или None.
    # При совпадении времени сохраняем порядок строк из файла.
    rows = list(events)
    seen_lines = set()
    for position, event in enumerate(rows, 1):
        if not isinstance(event, Mapping):
            raise ValueError(f"Запись {position}: нужен объект с полями события")
        required = ("line", "timestamp", "component", "level", "message", "text")
        missing = [field for field in required if field not in event]
        if missing:
            raise ValueError(f"Запись {position}: отсутствуют поля {', '.join(missing)}")
        number = event["line"]
        if type(number) is not int or number < 1 or number in seen_lines:
            raise ValueError(f"Некорректный или повторный номер строки: {number}")
        for field in ("component", "level", "message", "text"):
            if not isinstance(event[field], str):
                raise ValueError(f"Строка {number}: поле {field} должно быть строкой")
        if event.get("request_id") is not None and not isinstance(event["request_id"], str):
            raise ValueError(f"Строка {number}: request_id должен быть строкой или null")
        seen_lines.add(number)
        timestamp = event["timestamp"]
        if timestamp is not None and (type(timestamp) not in (int, float)
                                      or not math.isfinite(timestamp)):
            raise ValueError(f"Строка {number}: нужны секунды числом или None")
    rows.sort(key=lambda e: (e["timestamp"] is None, e["timestamp"] or 0, e["line"]))
    times = defaultdict(list)
    ids = defaultdict(list)
    run_start = defaultdict(list)
    for row in rows:
        rid, t, comp = row.get("request_id"), row["timestamp"], row["component"]
        if rid and t is not None and comp:
            # Начало непрерывной серии одного ID в индексе компонента.
            last = len(ids[comp])
            start = run_start[comp][-1] if last and ids[comp][-1] == rid else last
            times[comp].append(t)
            ids[comp].append(rid)
            run_start[comp].append(start)

    chains = {}
    window_start = None
    window_key = None
    has_signal = False
    for row in rows:
        rid, t, comp = row.get("request_id"), row["timestamp"], row["component"]
        basis = "request_id"
        ambiguous = False
        if not rid and t is not None and comp in times:
            left = bisect_left(times[comp], t - window_seconds)
            end = bisect_right(times[comp], t + window_seconds)
            if left < end:
                if run_start[comp][end - 1] <= left:
                    rid = ids[comp][left]
                    basis = "component_time"
                else:
                    ambiguous = True

        kind = signal(row)
        if rid:
            key = ("request", rid)
        elif t is None or ambiguous:
            basis = "ambiguous" if ambiguous else "unlinked"
            key = ("single", row["line"])
        else:
            basis = "time"
            if window_start is None or t - window_start > window_seconds:
                window_start = t
                window_key = ("time", row["line"])
                has_signal = False
            # Ранний фоновый INFO не должен разрывать соседние ошибки
            # на границе окна. Продлеваем окно один раз, с первого сигнала.
            if not has_signal and kind != "context":
                window_start = t
                has_signal = True
            key = window_key

        if key not in chains:
            chains[key] = {"request_id": rid or None, "events": [],
                           "error_lines": [], "warning_lines": []}
        chain = chains[key]
        chain["events"].append(dict(row, signal=kind, linked_by=basis))
        if kind == "error":
            chain["error_lines"].append(row["line"])
        elif kind == "warning":
            chain["warning_lines"].append(row["line"])

    return list(chains.values())


def main():
    """Обмен с другими программами через UTF-8 JSON."""
    import argparse
    import json
    from pathlib import Path
    import sys

    parser = argparse.ArgumentParser(description="Собрать цепочки из разобранных событий.")
    parser.add_argument("input", nargs="?", default="-", help="JSON-файл или - для stdin")
    parser.add_argument("--window", type=float, default=5.0, help="Окно связи в секундах")
    parser.add_argument("--summary", action="store_true", help="Только номера строк для показа")
    args = parser.parse_args()
    try:
        data = sys.stdin.buffer.read() if args.input == "-" else Path(args.input).read_bytes()
        events = json.loads(data.decode("utf-8-sig"))
        if not isinstance(events, list):
            raise ValueError("На входе нужен JSON-массив разобранных записей")
        chains = build_chains(events, args.window)
        if args.summary:
            chains = [dict(request_id=c["request_id"], lines=[e["line"] for e in c["events"]],
                           warning_lines=c["warning_lines"], error_lines=c["error_lines"])
                      for c in chains]
        result = json.dumps(chains, ensure_ascii=False, allow_nan=False, indent=2 if args.summary else None)
        sys.stdout.buffer.write((result + "\n").encode("utf-8"))
    except (ValueError, OSError, OverflowError) as exc:
        parser.exit(2, f"Ошибка обработки: {exc}\n")


if __name__ == "__main__":
    main()
