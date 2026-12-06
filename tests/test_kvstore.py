"""Integration tests for the key-value database."""

import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "kvstore.py"


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)

    def run_cli(self, commands):
        result = subprocess.run(
            [sys.executable, "-u", str(SCRIPT)],
            input=commands,
            capture_output=True,
            text=True,
            cwd=self.directory,
            timeout=15,
            check=True,
        )

        return result.stdout.splitlines()

    def test_basic(self):
        self.assertEqual(
            self.run_cli("SET a 1\nGET a\nSET a 2\nGET missing\n"),
            ["OK", "1", "OK", "ERR not found"],
        )

        self.assertTrue((self.directory / "data.db").exists())

        self.assertEqual(
            self.run_cli("GET a\nEXISTS a\nDEL a\nEXISTS a\n"),
            ["2", "1", "1", "0"],
        )

    def test_multi_range(self):
        self.assertEqual(
            self.run_cli("MSET a 1 b 2 c 3 d 4\nMGET a b c\nRANGE b d\n"),
            [
                "OK",
                "1",
                "2",
                "3",
                "b",
                "c",
                "d",
                "END",
            ],
        )

        self.assertEqual(
            self.run_cli("RANGE x z\n"),
            ["END"],
        )

    def test_ttl(self):
        self.assertEqual(
            self.run_cli("SET a 1\nTTL a\nEXPIRE a 1\n"),
            ["OK", "-1", "1"],
        )

        time.sleep(1.2)

        self.assertEqual(
            self.run_cli("GET a\nTTL a\nEXISTS a\n"),
            ["ERR not found", "-2", "0"],
        )

    def test_transactions(self):
        self.assertEqual(
            self.run_cli(
                "SET a 1\nBEGIN\nSET a 2\nGET a\nABORT\nGET a\nBEGIN\nSET b 2\nCOMMIT\n"
            ),
            [
                "OK",
                "OK",
                "OK",
                "2",
                "OK",
                "1",
                "OK",
                "OK",
                "OK",
            ],
        )

        self.assertEqual(
            self.run_cli("GET b\nBEGIN\nSET b 4\nEXIT\n"),
            ["2", "OK", "OK"],
        )

        self.assertEqual(
            self.run_cli("GET b\n"),
            ["2"],
        )

    def test_hash_list_counter_flush(self):
        self.assertEqual(
            self.run_cli(
                "HSET h f x\n"
                "HSET h f y\n"
                "HGET h f\n"
                "HGETALL h\n"
                "LPUSH l a\n"
                "RPUSH l b\n"
                "INCR n\n"
                "DECR n\n"
            ),
            [
                "1",
                "0",
                "y",
                "f y",
                "1",
                "2",
                "1",
                "0",
            ],
        )

        self.assertEqual(
            self.run_cli("HGET h f\nLRANGE l 0 -1\nGET n\nFLUSHDB\nEXISTS h\n"),
            [
                "y",
                "a",
                "b",
                "0",
                "OK",
                "0",
            ],
        )

        self.assertEqual(
            self.run_cli("EXISTS l\n"),
            ["0"],
        )

    def test_torn_record(self):
        self.assertEqual(
            self.run_cli("SET a good\n"),
            ["OK"],
        )

        with open(
            self.directory / "data.db",
            "ab",
        ) as stream:
            stream.write(b'[["put","broken"')

        self.assertEqual(
            self.run_cli("GET a\nSET b next\n"),
            ["good", "OK"],
        )

        self.assertEqual(
            self.run_cli("GET a\nGET b\n"),
            ["good", "next"],
        )


if __name__ == "__main__":
    unittest.main()
