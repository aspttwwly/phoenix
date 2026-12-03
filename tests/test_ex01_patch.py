"""Actual Git round trips for model proposals with absent final newlines."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from collaboration.engineering_model_jobs import source_patch

ROOT = Path(__file__).resolve().parents[1]


class Ex01PatchTests(unittest.TestCase):
    def test_exact_source_roundtrips_with_eof_newline_variants(self):
        parent = ROOT / '.model_committee_backups/ex01_tests'
        parent.mkdir(parents=True, exist_ok=True)
        cases = [('a\nb', 'a\nc\n'), ('a\nb\n', 'a\nc'), ('a\nb', 'a\nc'),
                 ('a\nb\n', 'a\nc\n'), ('# 中文\na', '# 中文\nb\n')]
        for original, replacement in cases:
            with self.subTest(original=original, replacement=replacement), tempfile.TemporaryDirectory(dir=parent) as folder:
                target = Path(folder) / 'source.py'
                target.write_bytes(original.encode())
                env = {**os.environ, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_SYSTEM': os.devnull,
                       'GIT_CONFIG_NOSYSTEM': '1'}
                subprocess.run(['git', 'init', '-q', folder], check=True, capture_output=True, env=env)
                patch = source_patch(original, replacement, 'source.py').encode()
                subprocess.run(['git', '-c', 'core.autocrlf=false', 'apply', '--check', '-'],
                               input=patch, cwd=folder, check=True, capture_output=True, env=env)
                subprocess.run(['git', '-c', 'core.autocrlf=false', 'apply', '-'],
                               input=patch, cwd=folder, check=True, capture_output=True, env=env)
                self.assertEqual(target.read_bytes(), replacement.encode())
