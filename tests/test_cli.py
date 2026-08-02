from __future__ import annotations

import contextlib
import io
import unittest
from pathlib import Path

from kubeproof.cli import main


class CLITests(unittest.TestCase):
    def test_example_prints_text_report(self) -> None:
        root = Path(__file__).resolve().parents[1]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = main(
                [
                    "assess",
                    "--current",
                    str(root / "examples/current-crd.json"),
                    "--proposed",
                    str(root / "examples/proposed-crd.json"),
                    "--resources",
                    str(root / "examples/resources.json"),
                ]
            )
        self.assertEqual(2, status)
        self.assertIn("KubeProof: BLOCK", output.getvalue())
        self.assertIn("FIELD_REMOVED at $.spec.legacyMode", output.getvalue())

    def test_example_returns_block_exit_code_and_json_report(self) -> None:
        root = Path(__file__).resolve().parents[1]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = main(
                [
                    "assess",
                    "--current",
                    str(root / "examples/current-crd.json"),
                    "--proposed",
                    str(root / "examples/proposed-crd.json"),
                    "--resources",
                    str(root / "examples/resources.json"),
                    "--format",
                    "json",
                ]
            )
        self.assertEqual(2, status)
        self.assertIn('"verdict": "BLOCK"', output.getvalue())
        self.assertIn('"code": "FIELD_REMOVED"', output.getvalue())


if __name__ == "__main__":
    unittest.main()
