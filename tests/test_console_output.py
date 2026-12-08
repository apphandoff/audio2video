from __future__ import annotations

from contextlib import redirect_stdout
import io
import unittest

from backend.env_utils import console_print


class ConsoleOutputTest(unittest.TestCase):
    def test_unicode_diagnostic_is_escaped_for_cp1252_console(self) -> None:
        output = io.BytesIO()
        stream = io.TextIOWrapper(output, encoding="cp1252", errors="strict")
        try:
            with redirect_stdout(stream):
                console_print("🎙️ Transcribing…", flush=True)
            self.assertIn(b"\\U0001f399", output.getvalue())
            self.assertIn(b"Transcribing\x85", output.getvalue())
        finally:
            stream.detach()


if __name__ == "__main__":
    unittest.main()
