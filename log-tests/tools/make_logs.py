"""Генерирует тестовые логи в ../logs и ../expected.json. Запуск: python tools/make_logs.py"""
import json, os, random
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "logs")
os.makedirs(OUT, exist_ok=True)
expected = {}

def write(name, lines, nl="\n", raw=None):
    p = os.path.join(OUT, name)
    if raw is not None:
        open(p, "wb").write(raw)
    else:
        open(p, "w", encoding="utf-8", newline="").write(nl.join(lines) + (nl if lines else ""))

def ts(base_s, ms=0):
    h, m, s = base_s // 3600, base_s // 60 % 60, base_s % 60
    return f"2025-03-14 {h:02d}:{m:02d}:{s:02d},{ms:03d}"

# ---------- 01: нет сбоя ----------
L = []
for i in range(12):
    L.append(f"{ts(36000+i*5)} INFO  [api-gateway] req-{100+i} GET /products 200 {20+i}ms")
L.insert(5, f"{ts(36025)} INFO  [scheduler] cache refresh finished")
write("01_no_failure.log", L)
expected["01_no_failure.log"] = {"status": "no_failure", "desc": "Только INFO, сбоя нет"}

# ---------- 02: классическая цепочка с request id ----------
L = [
 f"{ts(36000)} INFO  [api-gateway] req-501 POST /orders received",
 f"{ts(36000,120)} INFO  [order-service] req-501 creating order for user 77",
 f"{ts(36001)} INFO  [api-gateway] req-502 GET /products 200 18ms",
 f"{ts(36002)} WARN  [db-pool] req-501 connection pool exhausted: 50/50 busy",
 f"{ts(36007)} ERROR [db-pool] req-501 connection timeout after 5000ms to postgres:5432",
 f"{ts(36007,40)} ERROR [order-service] req-501 failed to save order: could not get connection",
 f"{ts(36007,90)} ERROR [api-gateway] req-501 POST /orders 500 Internal Server Error",
 f"{ts(36008)} INFO  [api-gateway] req-503 GET /health 200 2ms",
]
write("02_chain_with_request_id.log", L)
expected["02_chain_with_request_id.log"] = {"status": "cause_found", "root_line": 5, "root_component": "db-pool",
  "evidence_lines": [4, 5, 6, 7], "not_root_lines": [6, 7],
  "desc": "Корень — таймаут БД (стр.5), а не последняя ошибка 500 (стр.7). Стр.4 WARN допустима как корень (ранний признак)", "root_line_alt": [4]}

# ---------- 03: несколько ошибок, шум, посторонний запрос ----------
L = [
 f"{ts(40000)} INFO  [api-gateway] req-900 GET /cart 200 11ms",
 f"{ts(40001)} INFO  [auth-service] req-901 token validated user=12",
 f"{ts(40002)} INFO  [payment-service] req-902 charge started amount=1990 RUB",
 f"{ts(40002,300)} INFO  [payment-service] req-902 calling bank-gateway https://bank.example/api/charge",
 f"{ts(40012,300)} ERROR [payment-service] req-902 bank-gateway read timeout after 10000ms",
 f"{ts(40012,350)} ERROR [payment-service] req-902 charge failed: upstream unavailable",
 f"{ts(40012,400)} WARN  [order-service] req-902 rolling back order 4412",
 f"{ts(40012,500)} ERROR [order-service] req-902 order 4412 creation failed",
 f"{ts(40012,600)} ERROR [api-gateway] req-902 POST /checkout 502 Bad Gateway",
 f"{ts(40013)} INFO  [api-gateway] req-903 GET /products 200 15ms",
 f"{ts(40014)} ERROR [notification-service] req-904 failed to send email: rate limit, will retry",
 f"{ts(40019)} INFO  [notification-service] req-904 email sent on retry 1",
 f"{ts(40020)} INFO  [api-gateway] req-905 GET /cart 200 9ms",
]
write("03_several_errors_noise.log", L)
expected["03_several_errors_noise.log"] = {"status": "cause_found", "root_line": 5, "root_component": "payment-service",
  "evidence_lines": [5, 6, 8, 9], "not_root_lines": [6, 8, 9, 11],
  "desc": "Корень — таймаут банка (стр.5). Стр.11 (ошибка уведомлений, восстановилась) — не причина"}

# ---------- 04, 05: пустые ----------
write("04_empty.log", [], raw=b"")
expected["04_empty.log"] = {"status": "invalid_file", "desc": "Пустой файл (0 байт)"}
write("05_whitespace_only.txt", [], raw=b"\n\n   \n\t\n\r\n")
expected["05_whitespace_only.txt"] = {"status": "invalid_file", "desc": "Только пробелы и переводы строк"}

# ---------- 06: другой формат (ISO, уровень первым, без request id) ----------
L = [
 "2025-03-14T09:00:01.100Z [INFO] scheduler: nightly job started",
 "2025-03-14T09:00:02.000Z [INFO] storage: opening /var/data/reports.db",
 "2025-03-14T09:00:02.050Z [ERROR] storage: disk full, cannot write /var/data/reports.db (ENOSPC)",
 "2025-03-14T09:00:02.200Z [ERROR] report-builder: failed to persist report 55",
 "2025-03-14T09:00:02.300Z [ERROR] scheduler: nightly job aborted",
 "2025-03-14T09:00:03.000Z [INFO] scheduler: next run in 24h",
]
write("06_other_format_no_ids.log", L)
expected["06_other_format_no_ids.log"] = {"status": "cause_found", "root_line": 3, "root_component": "storage",
  "evidence_lines": [3, 4, 5], "not_root_lines": [4, 5],
  "desc": "Формат ISO + [LEVEL] + 'компонент:' без ID запроса. Корень — диск полон (стр.3)"}

# ---------- 07: не лог ----------
write("07_not_a_log.txt", [
 "Список покупок:", "- молоко", "- хлеб", "- сыр", "", "Не забыть позвонить маме в пятницу.",
 "Lorem ipsum dolor sit amet, consectetur adipiscing elit."])
expected["07_not_a_log.txt"] = {"status": "invalid_file", "desc": "Обычный текст, не лог"}

# ---------- 08: бинарный мусор ----------
random.seed(7)
write("08_binary_garbage.log", [], raw=bytes(random.getrandbits(8) for _ in range(4096)))
expected["08_binary_garbage.log"] = {"status": "invalid_file", "desc": "Случайные байты (не UTF-8). Программа не должна падать"}

# ---------- 09: недостаточно данных ----------
write("09_insufficient_data.log", [
 f"{ts(50000)} ERROR [api-gateway] req-1 request failed",
])
expected["09_insufficient_data.log"] = {"status": "insufficient_data", "desc": "Одна ошибка без контекста — причину честно установить нельзя"}

# ---------- 10: только WARN и восстановление ----------
L = [
 f"{ts(51000)} INFO  [api-gateway] req-31 GET /products 200 20ms",
 f"{ts(51001)} WARN  [cache] req-31 redis slow response 480ms",
 f"{ts(51002)} WARN  [db-pool] connection pool 45/50 busy",
 f"{ts(51005)} INFO  [db-pool] connection pool back to normal 12/50",
 f"{ts(51006)} INFO  [api-gateway] req-32 GET /products 200 19ms",
]
write("10_warn_only_recovered.log", L)
expected["10_warn_only_recovered.log"] = {"status": "no_failure", "desc": "Только предупреждения, система восстановилась — это не сбой"}

# ---------- 11: кириллица + CRLF ----------
L = [
 f"{ts(60000)} INFO  [шлюз] req-77 POST /заказ получен",
 f"{ts(60001)} ERROR [база-данных] req-77 нет места на диске: запись невозможна",
 f"{ts(60001,100)} ERROR [сервис-заказов] req-77 не удалось сохранить заказ",
 f"{ts(60001,200)} ERROR [шлюз] req-77 POST /заказ 500",
]
write("11_cyrillic_crlf.log", L, nl="\r\n")
expected["11_cyrillic_crlf.log"] = {"status": "cause_found", "root_line": 2, "root_component": "база-данных",
  "evidence_lines": [2, 3, 4], "not_root_lines": [3, 4],
  "desc": "Кириллица в компонентах/сообщениях и переводы строк \\r\\n"}

# ---------- 12: красная селёдка: ранняя ошибка, которая восстановилась ----------
L = [
 f"{ts(70000)} INFO  [api-gateway] req-10 GET /profile received",
 f"{ts(70000,50)} ERROR [cache] req-10 redis connection refused, falling back to database",
 f"{ts(70000,90)} INFO  [user-service] req-10 profile loaded from database",
 f"{ts(70000,120)} INFO  [api-gateway] req-10 GET /profile 200 70ms",
 f"{ts(70500)} INFO  [api-gateway] req-11 POST /upload received",
 f"{ts(70501)} INFO  [file-service] req-11 saving 48MB to s3://bucket/uploads",
 f"{ts(70511)} ERROR [file-service] req-11 s3 PutObject failed: AccessDenied (credentials expired)",
 f"{ts(70511,40)} ERROR [api-gateway] req-11 POST /upload 500",
]
write("12_red_herring_first_error.log", L)
expected["12_red_herring_first_error.log"] = {"status": "cause_found", "root_line": 7, "root_component": "file-service",
  "evidence_lines": [7, 8], "not_root_lines": [2, 8],
  "desc": "Первая ERROR в файле (стр.2) обработана и не привела к сбою. Реальный сбой — стр.7. Правило «первая ошибка в файле» тут ломается",
  "hard": True}

# ---------- 13: большой файл (~6 МБ) ----------
random.seed(1)
lines = []
n = 60000
fail_at = 30000
comps = ["api-gateway", "auth-service", "catalog", "search"]
for i in range(n):
    t = 20000 + i // 8
    lines.append(f"{ts(t, (i % 8) * 100)} INFO  [{random.choice(comps)}] req-{i} GET /items/{i} 200 {random.randint(5,90)}ms padding-{'x'*40}")
inject = [
 f"{ts(20000+fail_at//8, 0)} ERROR [queue-broker] req-big broker connection lost: heartbeat missed 3 times",
 f"{ts(20000+fail_at//8, 10)} ERROR [worker] req-big task 9981 failed: queue unavailable",
 f"{ts(20000+fail_at//8, 20)} ERROR [api-gateway] req-big POST /jobs 503",
]
lines[fail_at:fail_at] = inject
write("13_large_file.log", lines)
expected["13_large_file.log"] = {"status": "cause_found", "root_line": fail_at + 1, "root_component": "queue-broker",
  "evidence_lines": [fail_at + 1, fail_at + 2, fail_at + 3], "not_root_lines": [fail_at + 2, fail_at + 3],
  "desc": "60 000 строк (~6 МБ), сбой посередине. Проверка скорости и верного номера строки", "max_seconds": 20}

# ---------- 14: неполные строки, смешанный мусор внутри нормального лога ----------
L = [
 f"{ts(80000)} INFO  [api-gateway] req-5 GET /a 200 10ms",
 "",
 "---- restart marker ----",
 f"{ts(80001)} INFO  [auth-service] req-6 login ok",
 "java.lang.NullPointerException",
 f"{ts(80002)} ERROR [auth-service] req-7 ldap bind failed: connection refused ldap:389",
 "    at com.example.auth.Ldap.bind(Ldap.java:88)",
 "    at com.example.auth.Login.run(Login.java:41)",
 f"{ts(80002,100)} ERROR [auth-service] req-7 login failed for user=ivan",
 f"{ts(80002,200)} ERROR [api-gateway] req-7 POST /login 401",
 "битая строка без времени и уровня",
]
write("14_stacktrace_and_broken_lines.log", L)
expected["14_stacktrace_and_broken_lines.log"] = {"status": "cause_found", "root_line": 6, "root_component": "auth-service",
  "evidence_lines": [6, 9, 10], "not_root_lines": [9, 10],
  "desc": "Пустые строки, stacktrace, строки без формата. Нумерация должна считать ВСЕ строки (корень — стр.6)"}

# ---------- 15: без request id, связь по времени/компоненту ----------
L = [
 f"{ts(90000)} INFO  [api-gateway] GET /feed 200 22ms",
 f"{ts(90010)} INFO  [config-loader] reloading config from /etc/app/app.yaml",
 f"{ts(90010,30)} ERROR [config-loader] invalid YAML at line 14: mapping values are not allowed here",
 f"{ts(90010,60)} ERROR [feature-flags] cannot initialise flags: config unavailable",
 f"{ts(90011)} ERROR [api-gateway] GET /feed 500 flags service not ready",
 f"{ts(90012)} ERROR [api-gateway] GET /feed 500 flags service not ready",
 f"{ts(90050)} INFO  [metrics] heartbeat",
]
write("15_no_ids_time_correlation.log", L)
expected["15_no_ids_time_correlation.log"] = {"status": "cause_found", "root_line": 3, "root_component": "config-loader",
  "evidence_lines": [3, 4, 5], "not_root_lines": [4, 5, 6],
  "desc": "Нет ID запросов — связь только по времени и компонентам. Корень — битый YAML (стр.3)"}

json.dump(expected, open(os.path.join(HERE, "..", "expected.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("ok:", len(expected), "cases")
