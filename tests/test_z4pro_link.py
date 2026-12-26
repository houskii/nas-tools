import os
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from watchdog.events import FileClosedEvent, FileCreatedEvent, FileMovedEvent

from app.sync import FileMonitorHandler
from app.utils.system_utils import SystemUtils


class Z4ProLinkTest(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.src = Path(folder.name) / "source.mkv"
        self.src.write_bytes(b"video")
        self.dest = Path(folder.name) / "Season 1" / "第一集.mkv"
        self.dest.parent.mkdir()
        release = patch("platform.release", return_value="5.19.17-z4pro-generic")
        self.release = release.start()
        self.addCleanup(release.stop)

    def test_rename_in_destination_directory(self):
        with patch("os.rename", wraps=os.rename) as rename:
            self.assertEqual(SystemUtils.link(self.src, self.dest), (0, ""))
        rename.assert_called_once()
        tmp, target = map(Path, rename.call_args[0])
        self.assertEqual(tmp.parent, self.dest.parent)
        self.assertEqual(target, self.dest)
        self.assertFalse(tmp.exists())
        self.assertTrue(self.dest.samefile(self.src))
        self.src.unlink()
        self.assertEqual(self.dest.read_bytes(), b"video")

    def test_existing_target_is_preserved(self):
        self.dest.write_bytes(b"old")
        self.assertNotEqual(SystemUtils.link(self.src, self.dest)[0], 0)
        self.assertEqual(self.dest.read_bytes(), b"old")
        self.assertEqual(list(self.dest.parent.iterdir()), [self.dest])

    def test_rename_failure_removes_only_temp_link(self):
        with patch("os.rename", side_effect=OSError("rename failed")):
            self.assertNotEqual(SystemUtils.link(self.src, self.dest)[0], 0)
        self.assertEqual(list(self.dest.parent.iterdir()), [])
        self.assertEqual(self.src.read_bytes(), b"video")

    def test_other_kernels_keep_direct_link(self):
        self.release.return_value = "6.1.0-generic"
        with patch("os.rename") as rename:
            self.assertEqual(SystemUtils.link(self.src, self.dest), (0, ""))
        rename.assert_not_called()
        self.assertTrue(self.dest.samefile(self.src))


class Z4ProSyncTest(TestCase):
    def test_regular_create_waits_for_close(self):
        sync = Mock()
        handler = FileMonitorHandler("/tv", sync, wait_for_close=True)
        handler.dispatch(FileCreatedEvent("/tv/a.mkv"))
        sync.file_change_handler.assert_not_called()
        handler.dispatch(FileClosedEvent("/tv/a.mkv"))
        sync.file_change_handler.assert_called_once()
        self.assertEqual(sync.file_change_handler.call_args[0][-1], "/tv/a.mkv")

    def test_moved_files_and_synthetic_events(self):
        sync = Mock()
        handler = FileMonitorHandler("/tv", sync, wait_for_close=True)
        handler.dispatch(FileMovedEvent("/tv/tmp", "/tv/a.mkv"))
        event = FileCreatedEvent("/tv/series/b.mkv")
        event.is_synthetic = True
        handler.dispatch(event)
        self.assertEqual([c[0][-1] for c in sync.file_change_handler.call_args_list],
                         ["/tv/a.mkv", "/tv/series/b.mkv"])

    def test_default_observer_still_uses_creation(self):
        sync = Mock()
        handler = FileMonitorHandler("/tv", sync)
        handler.dispatch(FileCreatedEvent("/tv/a.mkv"))
        handler.dispatch(FileClosedEvent("/tv/a.mkv"))
        sync.file_change_handler.assert_called_once()
