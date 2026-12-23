"""Offline checks for the public JSON replay suites."""

import base64
import io
import json
import runpy
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

BENCH = Path(__file__).resolve().parents[1] / "benchmarks"
forum = runpy.run_path(str(BENCH / "json-forum/fetch.py"))
replay = runpy.run_path(str(BENCH / "json-maxxing/replay_suite.py"))


def field(stream):
    return stream.read(int(stream.readline()))


class PublicReplays(unittest.TestCase):
    def test_padding_and_roundtrip(self):
        stream = io.BytesIO(replay["binary_payload"]())
        for size in replay["SIZES"]:
            raw, wire = field(stream), json.loads(field(stream))
            self.assertEqual(len(raw), size)
            self.assertEqual(len(wire) - len(wire.rstrip("=")), -size % 3)
            self.assertEqual(base64.b64decode(wire, validate=True), raw)
        self.assertEqual(stream.read(), b"")

    def test_forum_framing_uses_byte_lengths(self):
        message = dict(topic_id=12, created=42, content='中😀\n"\x00')
        stream = io.BytesIO(forum["encode"]([[message]]))
        self.assertEqual([field(stream) for _ in range(4)], [b"1", b"1", b"12", b"42"])
        self.assertEqual(field(stream).decode(), message["content"])
        for value in (message["content"], message, [message]):
            self.assertEqual(json.loads(field(stream)), value)
        control = field(stream)
        self.assertEqual(len(control), 4096)
        self.assertEqual(json.loads(field(stream)), control.decode())
        self.assertEqual(stream.read(), b"")

    def test_complete_forward_reverse_rotations(self):
        for count in (2, 3, 5):
            labels = list(range(count))
            rows = replay["rotations"](labels, 15)
            self.assertGreaterEqual(len(rows), 15)
            self.assertEqual(len(rows) % (2 * count), 0)
            for column in zip(*rows):
                self.assertEqual(Counter(column), Counter(labels * (len(rows) // count)))
        with self.assertRaises(ValueError):
            replay["rotations"](["main"], 0)

    def test_incomplete_or_corrupt_output_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = SimpleNamespace(suite="base64", build_dir=Path(tmp), core=-1, rounds=1,
                                   cxx="c++", cc="cc", rebuild=False, lib_jobs=1, out=None,
                                   allow_subset=False, allow_golden_diff=False, cross_lib=False)
            lines = [f"{op}_{n} 1 4 6 80" for n in replay["SIZES"] for op in ("write", "read")]
            for rows in (lines[1:], ["write_1 2 4 6 80", *lines[1:]], [*lines[:-1], "read_1048576 1 4 6 0"]):
                with patch("subprocess.run"), patch("subprocess.check_output", return_value="\n".join(rows).encode()):
                    with self.assertRaises(ValueError):
                        replay["run_suite"](args, [("A", "reflect-cpp", Path(tmp))],
                                            lambda *a, **k: ("lib.a", {}), "test")


if __name__ == "__main__":
    unittest.main()
