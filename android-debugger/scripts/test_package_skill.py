#!/usr/bin/env python3
"""Offline delivery regressions; all polluted source trees and outputs live in temporary directories."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

import package_skill as p


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='android-debugger-package-test-')
        self.root = Path(self.temp.name) / 'skill'
        self.root.mkdir()
        self.files = ['SKILL.md', 'package-manifest.json', '.gitignore', 'scripts/tool.py']
        self.write('SKILL.md', '# Test\n\n## 典型输入与期望输出\n\n```bash\npython3 -B scripts/tool.py\n```\n\n```json\n{"status":"passed"}\n```\n\n[清单](package-manifest.json)\n[忽略](.gitignore)\n[工具](scripts/tool.py)\n')
        self.write('.gitignore', '__pycache__/\n')
        self.write('scripts/tool.py', 'print("passed")\n')
        self.manifest()

    def tearDown(self):
        self.temp.cleanup()

    def write(self, name, text):
        file = self.root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)

    def manifest(self):
        self.write('package-manifest.json', json.dumps({'schema_version': 1, 'files': self.files}))

    def add(self, name, text, link=True):
        self.files.append(name)
        self.write(name, text)
        self.manifest()
        if link:
            with (self.root / 'SKILL.md').open('a') as file:
                file.write('\n[Resource](' + name + ')\n')

    def test_polluted_tree_excludes_noise_and_archive_readback(self):
        noise = ['.DS_Store', '._SKILL.md', 'scripts/__pycache__/new.cpython-314.pyc',
                 '.idea/workspace.xml', '.vscode/settings.json', '.pytest_cache/cache',
                 'scripts/compiled.class', 'nested/debug.log', 'nested/file.tmp', 'dist/old.zip',
                 '.venv/bin/python', 'nested/file.py~', 'server.json']
        for name in noise:
            self.write(name, 'noise')
        output = Path(self.temp.name) / 'delivery.zip'
        result = p.build(self.root, output)
        self.assertEqual(result['files'], len(self.files))
        self.assertEqual(result['archiveReadback'], 'passed')
        self.assertTrue(result['excluded'])
        self.assertEqual(result['sha256'], hashlib.sha256(output.read_bytes()).hexdigest())
        with zipfile.ZipFile(output) as archive:
            self.assertEqual(set(archive.namelist()), {'android-debugger/' + name for name in self.files})
            self.assertEqual(archive.read('android-debugger/scripts/tool.py'), b'print("passed")\n')
        self.assertTrue((self.root / '.idea/workspace.xml').exists())

    def test_unknown_file_blocks_instead_of_silently_deleting(self):
        self.write('scripts/unregistered.java', 'class Other {}')
        with self.assertRaisesRegex(ValueError, 'Unregistered'):
            p.audit(self.root)
        self.assertTrue((self.root / 'scripts/unregistered.java').exists())

    def test_manifest_cannot_include_cache(self):
        self.add('scripts/__pycache__/tool.pyc', 'cache')
        with self.assertRaisesRegex(ValueError, 'forbidden artifact'):
            p.audit(self.root)

    def test_missing_required_file_blocks(self):
        (self.root / 'scripts/tool.py').unlink()
        with self.assertRaisesRegex(ValueError, 'Missing'):
            p.audit(self.root)

    def test_orphan_java_resource_blocks(self):
        self.add('scripts/Engine.java', 'class Engine {}', link=False)
        with self.assertRaisesRegex(ValueError, 'no reachable documentation reference'):
            p.audit(self.root)

    def test_long_reference_requires_toc_and_real_anchors(self):
        self.add('references/long.md', '# Long\n\n## 内容\n' + '\n' * 101)
        with self.assertRaisesRegex(ValueError, 'missing recognized TOC'):
            p.audit(self.root)
        self.write('references/long.md', '# Long\n\n## 目录\n\n- [内容](#不存在)\n\n## 内容\n' + '\n' * 101)
        with self.assertRaisesRegex(ValueError, 'missing heading anchor'):
            p.audit(self.root)
        self.write('references/long.md', '# Long\n\n## 目录\n\n- [内容](#内容)\n\n## 内容\n' + '\n' * 101)
        self.assertEqual(p.audit(self.root)[1]['status'], 'passed')

    def test_valid_toc_must_cover_all_sections(self):
        self.add('references/long.md', '# Long\n\n## 目录\n- [One](#one)\n\n## One\n\n## Two\n' + '\n' * 101)
        with self.assertRaisesRegex(ValueError, 'TOC misses sections'):
            p.audit(self.root)

    def test_broken_reference_and_missing_example_block(self):
        with (self.root / 'SKILL.md').open('a') as file:
            file.write('\n[Missing](references/missing.md)\n')
        with self.assertRaisesRegex(ValueError, 'missing or unpackaged reference'):
            p.audit(self.root)
        self.write('SKILL.md', '# Test\n')
        with self.assertRaisesRegex(ValueError, 'missing typical input'):
            p.audit(self.root)

    def test_paths_duplicates_and_symlinks_are_rejected(self):
        for name in ['../escape.py', '/absolute.py', 'scripts/../tool.py', 'scripts\\tool.py']:
            with self.assertRaises(ValueError):
                p.safe_path(name)
        self.files.append('scripts/tool.py')
        self.manifest()
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            p.audit(self.root)
        self.files.pop()
        self.manifest()
        (self.root / 'scripts/tool.py').unlink()
        (self.root / 'scripts/tool.py').symlink_to(Path(self.temp.name) / 'outside.py')
        with self.assertRaisesRegex(ValueError, 'symlinked'):
            p.audit(self.root)

    def test_invalid_output_examples_block_delivery(self):
        original = (self.root / 'SKILL.md').read_text()
        self.write('SKILL.md', original.replace('{"status":"passed"}', '{"status":broken}'))
        with self.assertRaisesRegex(ValueError, 'invalid JSON output example'):
            p.audit(self.root)
        self.write('SKILL.md', original.replace('```bash', '```python'))
        with self.assertRaisesRegex(ValueError, 'missing typical input'):
            p.audit(self.root)

    def test_archive_is_deterministic_and_does_not_overwrite(self):
        one, two = Path(self.temp.name) / 'one.zip', Path(self.temp.name) / 'two.zip'
        p.build(self.root, one)
        self.write('.DS_Store', 'new noise')
        p.build(self.root, two)
        self.assertEqual(one.read_bytes(), two.read_bytes())
        with self.assertRaisesRegex(ValueError, 'already exists'):
            p.build(self.root, one)
        with self.assertRaisesRegex(ValueError, 'outside'):
            p.build(self.root, self.root / 'delivery.zip')

    def test_shipped_skill_has_complete_inventory_and_documentation(self):
        root = Path(__file__).resolve().parent.parent
        blobs, result = p.audit(root)
        self.assertEqual(result['status'], 'passed')
        self.assertEqual(result['files'], result['referencedFiles'])
        for required in ['scripts/JdiDebugger.java', 'scripts/JdiExpression.java', 'scripts/JdiParser.java',
                         'scripts/test_enhanced_jdi.py', 'references/backend-capabilities.md']:
            self.assertIn(required, blobs)


if __name__ == '__main__':
    unittest.main(verbosity=2)
