"""Проверки части 3 на границе с читателем и анализатором."""
import unittest
from copy import deepcopy
from event_chains import build_chains


def row(n, t, rid=None, level="INFO", component="db", message="ok"):
    return dict(line=n, timestamp=t, request_id=rid, level=level,
                component=component, message=message, text=f"  строка {n}  ")


def lines(chains):
    return [[event["line"] for event in chain["events"]] for chain in chains]


class ChainTests(unittest.TestCase):
    def test_interleaved_requests_and_original_text(self):
        rows = [row(3, 10, "A", "ERROR", "api"), row(1, 0, "A", "WARN"),
                row(2, 0, "B")]
        original = deepcopy(rows)
        chains = build_chains(iter(rows))
        self.assertEqual(lines(chains), [[1, 3], [2]])
        self.assertEqual(chains[0]["error_lines"], [3])
        self.assertEqual(chains[0]["warning_lines"], [1])
        self.assertEqual(chains[0]["events"][1]["text"], "  строка 3  ")
        self.assertEqual(rows, original)

    def test_ambiguous_request_including_repeated_id(self):
        chains = build_chains([row(1, 0, "A"), row(2, 1, "B"), row(3, 2, "A"),
                               row(4, 3), row(5, 4, "A")])
        self.assertEqual(lines(chains), [[1, 3, 5], [2], [4]])
        self.assertEqual(chains[-1]["events"][0]["linked_by"], "ambiguous")

    def test_single_candidate_same_component_only(self):
        chains = build_chains([row(1, 0), row(2, 1, "X", component="cache"),
                               row(3, 5, "Y")])
        self.assertEqual(lines(chains), [[1, 3], [2]])
        self.assertEqual(chains[0]["events"][0]["linked_by"], "component_time")

    def test_time_window_across_background_and_later_gap(self):
        rows = [row(1, 0), row(2, 4.9, level="WARN"), row(3, 5.1, level="ERROR"),
                row(4, 9.9, level="ERROR"), row(5, 10, level="ERROR")]
        self.assertEqual(lines(build_chains(rows)), [[1, 2, 3, 4], [5]])

    def test_no_time_and_zero_window(self):
        rows = [row(7, None), row(5, None, "A"), row(2, 0), row(3, 0),
                row(4, 1), row(1, 0, "A", component="gateway")]
        self.assertEqual(lines(build_chains(rows, 0)), [[1, 5], [2, 3], [4], [7]])

    def test_http_and_successful_retry(self):
        rows = [row(1, 1, "A", message='"GET /cart HTTP/1.1" 502 18'),
                row(2, 2, "A", message="email sent on retry 1"),
                row(3, 3, "B", message="GET /items/500 200 502ms")]
        chains = build_chains(rows)
        self.assertEqual(chains[0]["error_lines"], [1])
        self.assertEqual(chains[0]["events"][1]["signal"], "context")
        self.assertEqual(chains[1]["error_lines"], [])

    def test_empty_and_invalid_input(self):
        self.assertEqual(build_chains([]), [])
        for rows in ([row(1, 0), row(1, 3)], [row(0, None)], [row(2, float("nan"))]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                build_chains(rows)
        with self.assertRaises(ValueError):
            build_chains([], -1)

    def test_command_line_matches_python_api(self):
        import json
        from pathlib import Path
        import subprocess
        import sys

        folder = Path(__file__).resolve().parent
        events = json.loads((folder / "example_02.json").read_text(encoding="utf-8"))
        events[0]["text"] = "  заказ принят  "
        command = [sys.executable, str(folder / "event_chains.py")]
        result = subprocess.run(command, input=json.dumps(events).encode("utf-8"),
                                capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout), build_chains(events))
        result = subprocess.run(command + [str(folder / "example_02.json"), "--summary"],
                                capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout)[0], dict(request_id="req-501",
                         lines=[1, 2, 4, 5, 6, 7], warning_lines=[4], error_lines=[5, 6, 7]))
        for data in (b"{}", b"broken json", b"[{}]", b'[{"line":1}]'):
            with self.subTest(data=data):
                result = subprocess.run(command, input=data, capture_output=True)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b"")
                self.assertTrue(result.stderr)
                self.assertNotIn(b"Traceback", result.stderr)
