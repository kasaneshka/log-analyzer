"""Локальная страница и адаптер к analyze(text) из пункта 4. Python 3.10+."""
import argparse
import importlib
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent
MAX_BYTES = 10 * 1024 * 1024
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/examples/result.json": ("examples/result.json", "application/json; charset=utf-8"),
    "/examples/demo.log": ("examples/demo.log", "text/plain; charset=utf-8"),
}


def validate_result(result, text):
    """Проверяем контракт и соответствие доказательств исходному файлу, без анализа."""
    if not isinstance(result, dict):
        raise ValueError("Результат должен быть объектом")
    status = result.get("status")
    if status not in ("probable_cause", "no_failure", "insufficient_data"):
        raise ValueError("Неизвестный status")
    for field in ("cause", "component"):
        if field not in result or (result[field] is not None and not isinstance(result[field], str)):
            raise ValueError(f"Неверное поле {field}")
    if not isinstance(result.get("explanation"), str) or not result["explanation"].strip():
        raise ValueError("Не заполнено explanation")
    evidence = result.get("evidence")
    if not isinstance(evidence, list):
        raise ValueError("evidence должен быть массивом")
    lines = text.splitlines()
    for entry in evidence:
        if (not isinstance(entry, dict) or type(entry.get("line")) is not int
                or not 1 <= entry["line"] <= len(lines)
                or entry.get("text") != lines[entry["line"] - 1]):
            raise ValueError("Доказательство не соответствует строке исходного файла")
    if status == "probable_cause" and (not evidence or not all(result.get(f) and result[f].strip() for f in ("cause", "component"))):
        raise ValueError("Для причины нужны cause, component и evidence")
    return {key: result[key] for key in ("status", "cause", "component", "explanation", "evidence")}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def reply(self, status, body, content_type="application/json; charset=utf-8"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        target = STATIC.get(urlsplit(self.path).path)
        if not target:
            self.reply(404, {"error": "Страница не найдена"})
            return
        name, content_type = target
        self.reply(200, (ROOT / name).read_bytes(), content_type)

    def do_POST(self):
        if self.path != "/api/analyze":
            self.reply(404, {"error": "Маршрут не найден"})
            return
        try:
            size = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            size = -1
        if not 0 <= size <= MAX_BYTES:
            self.reply(413 if size > MAX_BYTES else 400, {"error": "Требуется размер файла от 0 до 10 МБ."})
            return
        name = unquote(self.headers.get("X-File-Name", ""))
        if not name.lower().endswith((".txt", ".log")):
            self.reply(400, {"error": "Поддерживаются только .txt и .log."})
            return
        self.connection.settimeout(15)
        try:
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError("Неполный файл")
            text = raw.decode("utf-8-sig", errors="strict")
            if not text.strip():
                raise ValueError("Файл пустой или содержит только пробелы.")
            if "\0" in text:
                raise ValueError("Файл содержит бинарные данные.")
        except (ValueError, OSError):
            self.reply(400, {"error": "Нужен непустой текстовый файл в UTF-8 без бинарных данных."})
            return
        analyzer = self.server.analyzer
        if analyzer is None:
            self.reply(503, {"error": "Модуль анализа ещё не подключён. Для проверки интерфейса нажмите «Показать пример». Подключение описано в README."})
            return
        try:
            result = analyzer(text)
        except Exception:
            self.reply(500, {"error": "Модуль анализа завершился с ошибкой. Проверьте его отдельно и повторите загрузку."})
            return
        try:
            result = validate_result(result, text)
            json.dumps(result, ensure_ascii=False, allow_nan=False)
        except (ValueError, TypeError):
            self.reply(502, {"error": "Модуль анализа вернул неверный формат или строки-доказательства. Проверьте контракт в README."})
            return
        self.reply(200, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--analyzer", help="Функция анализа в виде module:function, например analyzer:analyze")
    args = parser.parse_args()
    analyzer = None
    if args.analyzer:
        try:
            module, function = args.analyzer.split(":", 1)
            analyzer = getattr(importlib.import_module(module), function)
            if not callable(analyzer):
                raise TypeError("Не функция")
        except (ValueError, ImportError, AttributeError, TypeError) as error:
            parser.error(f"Не удалось подключить анализатор: {error}")
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.analyzer = analyzer
    print(f"LogScope: http://127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
