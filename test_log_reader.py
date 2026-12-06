import tempfile
import unittest
from pathlib import Path

from log_reader import LogReadError, parse_lines, read_log_file


class LogReaderTests(unittest.TestCase):
    def test_standard_format_and_request_id(self):
        rows = parse_lines([
            "2025-03-14 10:00:00,120 INFO [api-gateway] req-501 request received",
            "2025-03-14 10:00:02,000 ERROR [db-pool] req-501 connection timeout",
        ])
        self.assertEqual(rows[0]["line"], 1)
        self.assertEqual(rows[0]["component"], "api-gateway")
        self.assertEqual(rows[0]["request_id"], "req-501")
        self.assertEqual(rows[1]["level"], "ERROR")
        self.assertEqual(rows[1]["message"], "connection timeout")

    def test_iso_bracket_level_and_component_colon(self):
        row = parse_lines([
            "2025-03-14T10:00:00.125Z [ERROR] storage: disk is full"
        ])[0]
        self.assertEqual(row["component"], "storage")
        self.assertEqual(row["message"], "disk is full")
        self.assertIsNotNone(row["timestamp"])

    def test_blank_and_unrecognized_lines_keep_line_numbers(self):
        rows = parse_lines([
            "2025-03-14 10:00:00 INFO [api] started",
            "",
            "stack trace continuation",
            "2025-03-14 10:00:01 ERROR [api] failed",
        ])
        self.assertEqual([row["line"] for row in rows], [1, 2, 3, 4])
        self.assertEqual(rows[1]["text"], "")
        self.assertEqual(rows[2]["level"], "UNKNOWN")
        self.assertEqual(rows[3]["level"], "ERROR")

    def test_request_id_key_value(self):
        row = parse_lines([
            "2025-03-14 10:00:00 ERROR component=cache request_id=req-77 connection failed"
        ])[0]
        self.assertEqual(row["component"], "cache")
        self.assertEqual(row["request_id"], "req-77")
        self.assertEqual(row["message"], "connection failed")

    def test_25_hour_timestamp(self):
        rows = parse_lines([
            "2025-03-14 24:00:00 INFO [worker] next day event"
        ])
        self.assertIsNotNone(rows[0]["timestamp"])

    def test_empty_and_whitespace_only(self):
        for content in ([], ["", "  ", "\\t"]):
            with self.subTest(content=content):
                with self.assertRaises(LogReadError):
                    parse_lines(content)

    def test_file_extension_utf8_and_size_path(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sample.log"
            path.write_text(
                "2025-03-14 10:00:00 INFO [сервис] запущен\n",
                encoding="utf-8"
            )
            rows = read_log_file(path)
            self.assertEqual(rows[0]["component"], "сервис")
            self.assertEqual(rows[0]["message"], "запущен")

            wrong = Path(folder) / "sample.csv"
            wrong.write_text("x", encoding="utf-8")
            with self.assertRaises(LogReadError):
                read_log_file(wrong)


if __name__ == "__main__":
    unittest.main()
