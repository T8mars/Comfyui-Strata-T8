"""Exercise the checked-in CI pin resolver offline, without calling GitHub."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import types
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
REPO = 'T8mars/Strata-T8'


class RuntimePin(unittest.TestCase):
    def setUp(self):
        self.workflow = yaml.safe_load((ROOT/'.github/workflows/ci.yml').read_text(encoding='utf-8'))
        self.job = self.workflow['jobs']['test']
        self.steps = self.job['steps']
        self.checkout = next(step for step in self.steps if step.get('with', {}).get('repository') == REPO)
        self.record = json.loads((ROOT/'speech-shared-source.json').read_text(encoding='utf-8'))

    def output_step(self):
        ref = self.checkout['with']['ref']
        expr = re.fullmatch(r'\$\{\{\s*steps\.([a-zA-Z_][a-zA-Z0-9_-]*)\.outputs\.commit\s*\}\}', ref)
        if expr is None:
            return None
        return next(step for step in self.steps if step.get('id') == expr.group(1))

    def resolve(self, record, *, raw=False, initial=b'existing=stdout\n'):
        resolver = self.output_step()
        if not resolver:
            # A legacy hard-coded checkout never looks at the provenance file.
            return types.SimpleNamespace(returncode=0, stderr=''), initial, self.checkout['with']['ref']
        self.assertEqual(resolver.get('shell'), 'python')
        with tempfile.TemporaryDirectory(prefix='Strata CI pin ') as temp:
            root = Path(temp)
            output = root/'runner output.txt'
            output.write_bytes(initial)
            (root/'speech-shared-source.json').write_text(record if raw else json.dumps(record), encoding='utf-8')
            script = root/'step.py'
            script.write_text(resolver['run'], encoding='utf-8')
            environ = {**os.environ, 'GITHUB_OUTPUT': str(output)}
            proc = subprocess.run([sys.executable,'-B','-X','utf8',str(script)], cwd=root,
                                  env=environ, capture_output=True, text=True, encoding='utf-8', timeout=20)
            actual = output.read_bytes()
            match = re.search(rb'^commit=([0-9a-f]{40})$', actual, re.M)
            return proc, actual, match[1].decode('ascii') if match else None

    def test_r11_resolved_checkout_uses_the_verified_shared_source_objects(self):
        proc, _, checkout = self.resolve(self.record)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        source = os.environ.get('STRATA_SOURCE_DIR')
        if source:
            for node, entry in self.record['files'].items():
                with self.subTest(file=node):
                    raw = subprocess.check_output(['git','-C',source,'show',checkout+':'+entry['source_path']], timeout=20)
                    self.assertEqual(hashlib.sha256(raw).hexdigest(), entry['source_sha256'])
        self.assertEqual(checkout, self.record['commit'])

    def test_r12_updating_the_manifest_moves_the_ci_pin_without_editing_yaml(self):
        alternates = ('ab'*20, '12'*20)
        for alternate in alternates:
            with self.subTest(alternate=alternate):
                proc, _, checkout = self.resolve({**self.record,'commit':alternate})
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(checkout, alternate)

    def rejected(self, data, *, raw=False):
        proc, output, ref = self.resolve(data, raw=raw)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(output, b'existing=stdout\n')
        self.assertIsNone(ref)

    def test_r13_ref_requires_a_full_lowercase_git_sha(self):
        for invalid in ('main', 'v0.2.26', 'a'*39, 'a'*41, 'F'*40, '1'*39+'g', None, 42, ['a'*40]):
            with self.subTest(invalid=invalid):
                self.rejected({**self.record,'commit':invalid})

    def test_r14_ref_requires_a_clean_provenance_record(self):
        excluded = {k:v for k,v in self.record.items() if k!='source_working_tree_modified'}
        for record in ({**excluded,'source_working_tree_modified':True}, excluded,
                       {**excluded,'source_working_tree_modified':0}):
            with self.subTest(record=record.get('source_working_tree_modified')):
                self.rejected(record)

    def test_r15_invalid_document_or_repository_produces_no_runner_output(self):
        for record in ({**self.record,'repository':'other/fixture'}, [], None):
            with self.subTest(record=type(record).__name__):
                self.rejected(record)
        self.rejected('not JSON', raw=True)

    def test_r16_valid_ref_appends_one_lf_terminated_output_line(self):
        proc, output, ref = self.resolve(self.record, initial=b'existing=abc\n')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(output, b'existing=abc\ncommit='+self.record['commit'].encode('ascii')+b'\n')
        self.assertEqual(ref, self.record['commit'])

    def test_r17_resolver_runs_after_setup_and_before_runtime_checkout(self):
        step = self.output_step()
        self.assertIsNotNone(step)
        initial_checkout = next(s for s in self.steps if s.get('uses','').startswith('actions/checkout@'))
        setup = next(s for s in self.steps if s.get('uses','').startswith('actions/setup-python@'))
        self.assertLess(self.steps.index(initial_checkout), self.steps.index(step))
        self.assertLess(self.steps.index(setup), self.steps.index(step))
        self.assertLess(self.steps.index(step), self.steps.index(self.checkout))

    def test_r18_same_triggers_permissions_and_test_matrix(self):
        self.assertEqual(set(self.workflow.get('on', self.workflow.get(True))), {'push','pull_request','workflow_dispatch','workflow_call'})
        self.assertEqual(self.workflow['permissions'], {'contents':'read'})
        self.assertEqual(self.job['strategy']['matrix']['os'], ['ubuntu-latest','windows-latest'])
        self.assertEqual(self.checkout['with']['path'], '_strata')
        self.assertTrue(self.job['env']['STRATA_SOURCE_DIR'].endswith('/_strata'))
        self.assertIn('python -m unittest discover -s tests -q', [s.get('run') for s in self.steps])
