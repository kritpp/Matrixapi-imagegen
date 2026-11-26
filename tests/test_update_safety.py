import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/Matrixapi-imagegen/scripts'))
import update_skill as updater


class UpdateSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='matrixapi-update-safety-')
        self.root = Path(self.temp.name).resolve()
        self.target = self.root / 'installed'
        self.staged = self.root / 'staged'
        for folder, text in [(self.target, 'old bytes'), (self.staged, 'new bytes')]:
            for name in updater.REQUIRED_FILES:
                p = folder / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text, encoding='utf-8')
        self.before = self.hashes(self.target)
        self.new = self.hashes(self.staged)

    def tearDown(self):
        self.temp.cleanup()

    def hashes(self, folder):
        return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in folder.rglob('*') if p.is_file()}

    def test_first_rename_denied_never_deletes_original(self):
        with mock.patch.object(updater.os, 'replace', side_effect=PermissionError('locked')), \
                mock.patch.object(updater.shutil, 'rmtree') as remove:
            with self.assertRaisesRegex(updater.UpdateError, 'left unchanged'):
                updater._replace_skill(self.target, self.staged)
        remove.assert_not_called()
        self.assertEqual(self.before, self.hashes(self.target))
        self.assertEqual(self.new, self.hashes(self.staged))
        self.assertEqual([], list(self.root.glob('.installed.backup-*')))

    def test_promotion_failure_restores_exact_old_files(self):
        replace = os.replace
        def fail(source, target):
            if source == self.staged:
                raise PermissionError('promotion denied')
            return replace(source, target)
        with mock.patch.object(updater.os, 'replace', side_effect=fail):
            with self.assertRaisesRegex(updater.UpdateError, 'original Skill was restored'):
                updater._replace_skill(self.target, self.staged)
        self.assertEqual(self.before, self.hashes(self.target))

    def test_failed_promotion_and_restore_preserve_backup(self):
        replace = os.replace
        def fail(source, target):
            if source == self.staged or Path(source).name.startswith('.installed.backup-'):
                raise PermissionError('external lock')
            return replace(source, target)
        with mock.patch.object(updater.os, 'replace', side_effect=fail):
            with self.assertRaisesRegex(updater.UpdateError, 'original files are preserved'):
                updater._replace_skill(self.target, self.staged)
        backups = list(self.root.glob('.installed.backup-*'))
        self.assertEqual(1, len(backups))
        self.assertEqual(self.before, self.hashes(backups[0]))
        self.assertEqual(self.new, self.hashes(self.staged))

    def test_recreated_target_is_not_deleted(self):
        replace = os.replace
        def fail(source, target):
            if source == self.staged:
                target.mkdir()
                (target / 'external.txt').write_text('external')
                raise PermissionError('promotion conflict')
            return replace(source, target)
        with mock.patch.object(updater.os, 'replace', side_effect=fail):
            with self.assertRaisesRegex(updater.UpdateError, 'original files are preserved'):
                updater._replace_skill(self.target, self.staged)
        self.assertEqual('external', (self.target / 'external.txt').read_text())
        self.assertEqual(self.before, self.hashes(next(self.root.glob('.installed.backup-*'))))

    def test_incomplete_replacement_rolls_back(self):
        (self.staged / 'SKILL.md').unlink()
        with self.assertRaisesRegex(updater.UpdateError, 'original Skill was restored'):
            updater._replace_skill(self.target, self.staged)
        self.assertEqual(self.before, self.hashes(self.target))

    def test_own_working_directory_moves_out_before_replacement(self):
        cwd = Path.cwd()
        try:
            os.chdir(self.target / 'scripts')
            backup = updater._replace_skill(self.target, self.staged, keep_backup=True)
            self.assertEqual(self.target / 'scripts', Path.cwd())
            self.assertEqual(self.new, self.hashes(self.target))
            self.assertEqual(self.before, self.hashes(backup))
        finally:
            os.chdir(cwd)

    def test_post_validation_rollback_keeps_old_bytes(self):
        backup = updater._replace_skill(self.target, self.staged, keep_backup=True)
        updater._rollback_skill(self.target, backup)
        self.assertEqual(self.before, self.hashes(self.target))

    def test_locked_rollback_keeps_both_versions(self):
        backup = updater._replace_skill(self.target, self.staged, keep_backup=True)
        with mock.patch.object(updater.os, 'replace', side_effect=PermissionError('locked')):
            with self.assertRaisesRegex(updater.UpdateError, 'automatic rollback failed'):
                updater._rollback_skill(self.target, backup)
        self.assertEqual(self.before, self.hashes(backup))
        self.assertEqual(self.new, self.hashes(self.target))

    @unittest.skipUnless(os.name == 'nt', 'Windows native directory locking')
    def test_real_windows_other_process_directory_lock(self):
        child = subprocess.Popen([sys.executable, '-c',
                                  'import sys;print("READY",flush=True);sys.stdin.read(1)'],
                                 cwd=self.target, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual('READY', child.stdout.readline().strip())
            with self.assertRaisesRegex(updater.UpdateError, 'left unchanged'):
                updater._replace_skill(self.target, self.staged)
            self.assertEqual(self.before, self.hashes(self.target))
            self.assertEqual(self.new, self.hashes(self.staged))
        finally:
            child.communicate('', timeout=10)


if __name__ == '__main__':
    unittest.main()
