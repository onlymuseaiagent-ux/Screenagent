import os
import subprocess
import sys
import unittest


class DemoTests(unittest.TestCase):
    def test_cli_uses_sample_data_without_optional_dependencies(self) -> None:
        result = subprocess.run(
            [sys.executable, "-B", "-m", "screenagent", "--demo"],
            check=True,
            capture_output=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        self.assertIn("오늘 할 일 정리해 줘.", result.stdout)
        self.assertIn("가상 화면 작업 예시", result.stdout)


if __name__ == "__main__":
    unittest.main()
