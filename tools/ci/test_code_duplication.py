import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import code_duplication as gate


class DuplicationTests(unittest.TestCase):
    def test_ignore_preserves_braces_and_trims_each_glob(self):
        patterns = " **/*.{test,spec}.ts , , **/{a,{b,c}}/**, **/vendor/** "
        self.assertEqual(list(gate.ignore_patterns(patterns)), [
            "**/*.{test,spec}.ts", "**/{a,{b,c}}/**", "**/vendor/**",
        ])

    def test_missing_and_empty_baselines(self):
        for content in (None, "", "  \n"):
            for warn in (True, False):
                with self.subTest(content=content, warn=warn), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    (root / "head").mkdir()
                    (root / "base").mkdir()
                    if content is not None:
                        (root / "base/clones.json").write_text(content)
                    options = {"paths": ".", "baseline-file": "clones.json", "warn-only": warn,
                               "baseline-count": -1, "min-lines": 5, "min-tokens": 50, "ignore": ""}
                    env = {"OPTIONS": json.dumps(options), "HAS_BASE": "true",
                           "GITHUB_STEP_SUMMARY": str(root / "summary")}
                    output = io.StringIO()
                    with patch.dict(os.environ, env), patch.object(Path, "cwd", return_value=root), \
                            patch.object(gate.subprocess, "run") as scan, redirect_stdout(output):
                        if warn:
                            gate.main()
                            scan.assert_called_once()
                            self.assertIn("::warning::Cannot load baseline-file", output.getvalue())
                            self.assertIn("Current baseline JSON", (root / "summary").read_text())
                        else:
                            with self.assertRaises(SystemExit) as failure:
                                gate.main()
                            self.assertEqual(failure.exception.code, 1)
                            scan.assert_not_called()
                            self.assertIn("::error::Cannot load baseline-file", output.getvalue())
