#!/usr/bin/env python3
"""
Автотесты для анализатора логов (любой язык: Java, Python, ...).

Запуск:
  python run_tests.py --cmd "java -jar app.jar {file} {out}"
  python run_tests.py --cmd "python analyzer.py {file}"          # JSON в stdout
  python run_tests.py --cmd "..." --only 02 03                    # часть кейсов
  python run_tests.py --cmd "..." --report report.md              # отчёт для презентации

В команде: {file} — путь к логу, {out} — путь, куда программа пишет .json.
Если {out} нет в команде — JSON читается из stdout.

Контракт результата (см. README_TESTS.md):
  status: cause_found | no_failure | insufficient_data | invalid_file
  root_cause: {line, component, message}      (для cause_found)
  explanation: строка
  evidence: [{line, text}, ...]
"""
import argparse, json, os, re, shutil, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
LOGS = os.path.join(HERE, "logs")
STATUSES = {"cause_found", "no_failure", "insufficient_data", "invalid_file"}


def run(cmd_t, path, timeout):
    tmp = tempfile.mkdtemp()
    out = os.path.join(tmp, "result.json")
    cmd = cmd_t.replace("{file}", f'"{path}"').replace("{out}", f'"{out}"')
    t0 = time.time()
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        shutil.rmtree(tmp, ignore_errors=True)
        return None, None, f"таймаут > {timeout}с"
    dt = time.time() - t0
    raw = None
    if "{out}" in cmd_t:
        if os.path.exists(out):
            raw = open(out, "rb").read().decode("utf-8", "replace")
    else:
        raw = p.stdout.decode("utf-8", "replace")
    shutil.rmtree(tmp, ignore_errors=True)
    if raw is None or not raw.strip():
        err = p.stderr.decode("utf-8", "replace").strip().splitlines()
        return None, dt, f"нет JSON-результата (код {p.returncode}). stderr: {' | '.join(err[-3:])[:300]}"
    try:
        # допускаем лишний текст в stdout до/после JSON
        s, e = raw.find("{"), raw.rfind("}")
        return json.loads(raw[s:e + 1]), dt, None
    except Exception as ex:
        return None, dt, f"JSON не разобран: {ex}"


def read_lines(path):
    data = open(path, "rb").read()
    try:
        txt = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return txt.splitlines()


def check(res, exp, path):
    """Возвращает список проблем (пустой = OK)."""
    bad = []
    st = res.get("status")
    if st not in STATUSES:
        return [f"status={st!r}, нужно одно из {sorted(STATUSES)}"]
    if st != exp["status"]:
        bad.append(f"status={st}, ожидали {exp['status']}")
    if not str(res.get("explanation", "")).strip():
        bad.append("пустое explanation (нужно понятное объяснение/сообщение)")

    if exp["status"] == "cause_found" and st == "cause_found":
        rc = res.get("root_cause") or {}
        ok_lines = [exp["root_line"]] + exp.get("root_line_alt", [])
        if rc.get("line") not in ok_lines:
            bad.append(f"root_cause.line={rc.get('line')}, ожидали {exp['root_line']}")
        comp = str(rc.get("component", "")).lower()
        if exp["root_component"].lower() not in comp:
            bad.append(f"root_cause.component={rc.get('component')!r}, ожидали «{exp['root_component']}»")
        ev = {e.get("line") for e in res.get("evidence", []) if isinstance(e, dict)}
        miss = [l for l in exp["evidence_lines"] if l not in ev and l not in exp.get("root_line_alt", [])]
        # строго требуем только корень + хотя бы одно следствие
        if rc.get("line") not in ev:
            bad.append("корневая строка не входит в evidence")
        if len(ev & set(exp["evidence_lines"])) < 2:
            bad.append(f"в evidence мало ожидаемых строк (есть {sorted(ev)}, ждём из {exp['evidence_lines']})")
        if rc.get("line") in exp.get("not_root_lines", []):
            bad.append(f"в качестве корня названа строка-следствие/шум ({rc.get('line')})")

    # evidence: строки должны реально существовать и совпадать с файлом (защита от «выдумок»)
    lines = read_lines(path)
    if lines is not None and st != "invalid_file":
        for e in res.get("evidence", []) or []:
            n, t = e.get("line"), str(e.get("text", ""))
            if not isinstance(n, int) or not (1 <= n <= len(lines)):
                bad.append(f"evidence: нет строки №{n}")
                break
            if t.strip() and t.strip() not in lines[n - 1] and lines[n - 1].strip() not in t:
                bad.append(f"evidence: текст не совпадает со строкой №{n}")
                break
        if st in ("no_failure", "insufficient_data") and res.get("root_cause"):
            bad.append("для этого статуса root_cause должен быть null/пустым (не выдумывать причину)")
    return bad


def invariance_tests(cmd_t, timeout):
    """Переименование файла и замена id запросов не должны менять смысл (требование кейса)."""
    results = []
    for name in ["02_chain_with_request_id.log", "03_several_errors_noise.log", "12_red_herring_first_error.log"]:
        src = os.path.join(LOGS, name)
        tmpd = tempfile.mkdtemp()
        base, _ = run(cmd_t, src, timeout)[:2][0], None
        txt = open(src, encoding="utf-8").read()
        cnt = [0]
        def rep(m):
            return f"req-ZZ{abs(hash(m.group(0))) % 99999}"
        variants = {
            "переименован файл (error.txt)": ("error.txt", txt),
            "другие id запросов": ("x.log", re.sub(r"req-\d+", rep, txt)),
            "id запросов -> uuid": ("y.log", re.sub(r"req-(\d+)", lambda m: "a1b2c3d4-%04d-4e5f-9a8b-0c1d2e3f4a5b" % int(m.group(1)), txt)),
        }
        for label, (fn, content) in variants.items():
            p = os.path.join(tmpd, fn)
            open(p, "w", encoding="utf-8").write(content)
            r, dt, err = run(cmd_t, p, timeout)
            if err:
                results.append((f"{name}: {label}", False, [err])); continue
            if base is None:
                results.append((f"{name}: {label}", False, ["базовый запуск не дал результата"])); continue
            b_rc, r_rc = (base.get("root_cause") or {}), (r.get("root_cause") or {})
            probs = []
            if base.get("status") != r.get("status"):
                probs.append(f"status {base.get('status')} -> {r.get('status')}")
            if b_rc.get("line") != r_rc.get("line"):
                probs.append(f"root line {b_rc.get('line')} -> {r_rc.get('line')}")
            if b_rc.get("component") != r_rc.get("component"):
                probs.append(f"component {b_rc.get('component')} -> {r_rc.get('component')}")
            results.append((f"{name}: {label}", not probs, probs))
        shutil.rmtree(tmpd, ignore_errors=True)
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cmd", required=True)
    ap.add_argument("--only", nargs="*", help="префиксы кейсов, напр. 02 03")
    ap.add_argument("--timeout", type=int, default=30)
    ap.add_argument("--report", help="сохранить отчёт в .md")
    ap.add_argument("--no-invariance", action="store_true")
    a = ap.parse_args()

    expected = json.load(open(os.path.join(HERE, "expected.json"), encoding="utf-8"))
    rows, failed = [], 0
    for name, exp in sorted(expected.items()):
        if a.only and not any(name.startswith(x) for x in a.only):
            continue
        path = os.path.join(LOGS, name)
        res, dt, err = run(a.cmd, path, exp.get("max_seconds", a.timeout))
        probs = [err] if err else check(res, exp, path)
        ok = not probs
        failed += (not ok) and not exp.get("hard")
        mark = "PASS" if ok else ("WARN(сложный)" if exp.get("hard") else "FAIL")
        t = f"{dt:.1f}с" if dt is not None else "-"
        print(f"[{mark:5}] {name:40} {t:>6}  {exp['desc']}")
        for p in probs:
            print(f"          - {p}")
        rows.append((name, mark, t, exp["desc"], probs))

    inv = []
    if not a.no_invariance and not a.only:
        print("\n--- Устойчивость: переименование / замена id запросов ---")
        inv = invariance_tests(a.cmd, a.timeout)
        for label, ok, pr in inv:
            print(f"[{'PASS' if ok else 'FAIL':5}] {label}")
            for p in pr: print(f"          - {p}")
            failed += (not ok)

    total = len(rows) + len(inv)
    passed = sum(r[1] == "PASS" for r in rows) + sum(i[1] for i in inv)
    print(f"\nИтог: {passed}/{total} пройдено, критичных провалов: {failed}")

    if a.report:
        with open(a.report, "w", encoding="utf-8") as f:
            f.write(f"# Отчёт тестирования\n\nПройдено {passed}/{total}\n\n| Кейс | Результат | Время | Что проверяем | Проблемы |\n|---|---|---|---|---|\n")
            for n, m, t, d, pr in rows:
                f.write(f"| {n} | {m} | {t} | {d} | {'; '.join(pr)} |\n")
            for l, ok, pr in inv:
                f.write(f"| {l} | {'PASS' if ok else 'FAIL'} | - | устойчивость | {'; '.join(pr)} |\n")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
