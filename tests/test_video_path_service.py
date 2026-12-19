"""Тесты запоминания корней видео и поиска перемещённых папок съёмок."""

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer

from repositories.track_repository import TrackRepository
from services.video_path_service import (
    VideoFolderFinder, VideoPathService, VideoRootStore,
    VideoSearchController, VideoSearchWorker,
)


class VideoRootStoreTests(unittest.TestCase):
    """Сохранение корней видео в settings.json."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.settings_file = Path(temp.name) / "settings.json"
        patcher = patch("services.video_path_service.Settings.FILE", self.settings_file)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_root_is_two_levels_above_survey_folder(self):
        folder = str(Path("e:/Roads/2026/21/2026.10.14_11-01_NovayaChara_moldovanova_zaezd1_pryamo"))
        self.assertEqual(VideoRootStore.root_for(folder), str(Path("e:/Roads/2026")))

    def test_root_is_none_for_short_path(self):
        self.assertIsNone(VideoRootStore.root_for(str(Path("e:/Roads"))))
        self.assertIsNone(VideoRootStore.root_for(None))

    def test_remember_keeps_other_settings_and_orders_latest_first(self):
        self.settings_file.write_text(json.dumps({"server": "MSI"}), encoding="utf-8")
        VideoRootStore.remember(str(Path("e:/Roads/2026/21/part1")))
        VideoRootStore.remember(str(Path("e:/Roads/2025/07/part2")))
        stored = json.loads(self.settings_file.read_text(encoding="utf-8"))
        self.assertEqual(stored["server"], "MSI")
        self.assertEqual(stored["video_paths"], [str(Path("e:/Roads/2025")), str(Path("e:/Roads/2026"))])

    def test_remember_deduplicates_roots(self):
        VideoRootStore.remember(str(Path("e:/Roads/2026/21/part1")))
        VideoRootStore.remember(str(Path("e:/Roads/2026/22/part2")))
        self.assertEqual(VideoRootStore.load(), [str(Path("e:/Roads/2026"))])

    def test_remember_limits_stored_roots(self):
        with patch.object(VideoRootStore, "LIMIT", 3):
            for index in range(5):
                VideoRootStore.remember(str(Path(f"e:/Roads/{index}/sub/part")))
        self.assertEqual(
            VideoRootStore.load(),
            [str(Path(f"e:/Roads/{index}")) for index in (4, 3, 2)],
        )

    def test_remember_ignores_unwritable_settings(self):
        self.settings_file.mkdir()
        self.assertEqual(
            VideoRootStore.remember(str(Path("e:/Roads/2026/21/part"))),
            str(Path("e:/Roads/2026")),
        )


class VideoFolderFinderTests(unittest.TestCase):
    """Поиск папки съёмки по имени в сохранённых корнях."""

    def test_finds_named_folder_with_video(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "2026" / "21" / "part"
            target.mkdir(parents=True)
            (target / "Cam1.dav").write_bytes(b"")
            finder = VideoFolderFinder()
            found = finder.find("part", [str(Path(temp) / "other"), str(Path(temp) / "2026")])
            self.assertEqual(found, target)

    def test_matches_folder_name_case_insensitively(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "2026" / "21" / "Part"
            target.mkdir(parents=True)
            (target / "Cam2.avi").write_bytes(b"")
            self.assertEqual(VideoFolderFinder().find("part", [str(Path(temp) / "2026")]), target)

    def test_skips_folder_without_video(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "2026" / "21" / "part"
            target.mkdir(parents=True)
            self.assertIsNone(VideoFolderFinder().find("part", [str(Path(temp) / "2026")]))

    def test_skips_missing_roots_and_empty_name(self):
        finder = VideoFolderFinder()
        self.assertIsNone(finder.find("part", [str(Path(tempfile.gettempdir()) / "no-such-root")]))
        self.assertIsNone(finder.find("", [tempfile.gettempdir()]))


class VideoPathServiceTests(unittest.TestCase):
    """Разрешение папки съёмки и запись найденного пути в БД."""

    def setUp(self):
        self.roots = Mock()
        self.finder = Mock()
        self.repository = Mock()
        self.service = VideoPathService(
            roots=self.roots, finder=self.finder, repository=self.repository,
        )

    @patch("services.video_path_service.VideoLocator.camera_file", return_value=None)
    def test_resolve_searches_saved_roots_and_updates_database(self, _camera_file):
        found = Path("e:/Roads/2026/99/part")
        self.roots.load.return_value = ["e:/Roads/2026"]
        self.finder.find.return_value = found
        resolved = self.service.resolve(5, "e:/Roads/2026/21/part")
        self.assertEqual(resolved, str(found))
        self.finder.find.assert_called_once_with("part", ["e:/Roads/2026"], stop=None)
        self.roots.remember.assert_called_once_with(str(found))
        self.repository.update_survey_folder.assert_called_once_with(5, str(found))

    @patch("services.video_path_service.VideoLocator.camera_file")
    def test_resolve_keeps_existing_folder_and_remembers_root(self, camera_file):
        folder = "e:/Roads/2026/21/part"
        camera_file.return_value = Path(folder) / "Cam1.dav"
        self.assertEqual(self.service.resolve(5, folder), folder)
        self.finder.find.assert_not_called()
        self.roots.remember.assert_called_once_with(folder)
        self.repository.update_survey_folder.assert_not_called()

    @patch("services.video_path_service.VideoLocator.camera_file", return_value=None)
    def test_resolve_returns_original_folder_when_not_found(self, _camera_file):
        self.roots.load.return_value = ["e:/Roads/2026"]
        self.finder.find.return_value = None
        self.assertEqual(self.service.resolve(5, "e:/Roads/2026/21/part"), "e:/Roads/2026/21/part")
        self.roots.remember.assert_not_called()
        self.repository.update_survey_folder.assert_not_called()

    @patch("services.video_path_service.VideoLocator.camera_file", return_value=None)
    def test_resolve_survives_database_error(self, _camera_file):
        found = Path("e:/Roads/2026/99/part")
        self.roots.load.return_value = ["e:/Roads/2026"]
        self.finder.find.return_value = found
        self.repository.update_survey_folder.side_effect = RuntimeError("db is locked")
        self.assertEqual(self.service.resolve(5, "e:/Roads/2026/21/part"), str(found))

    def test_resolve_empty_folder_returns_it_unchanged(self):
        self.assertIsNone(self.service.resolve(5, None))
        self.assertEqual(self.service.resolve(5, ""), "")


class VideoPathServiceIntegrationTests(unittest.TestCase):
    """Полный сценарий: папка съёмки переехала, видео найдено в сохранённом корне."""

    def test_moved_folder_is_found_and_saved(self):
        with tempfile.TemporaryDirectory() as temp:
            settings_file = Path(temp) / "settings.json"
            root = Path(temp) / "Roads" / "2026"
            moved = root / "99" / "part"
            moved.mkdir(parents=True)
            (moved / "Cam1.dav").write_bytes(b"")
            old_folder = str(Path(temp) / "Roads" / "2026" / "21" / "part")
            repository = Mock()
            with patch("services.video_path_service.Settings.FILE", settings_file):
                VideoRootStore.remember(str(root / "21" / "part"))
                service = VideoPathService(repository=repository)
                resolved = service.resolve(7, old_folder)
            self.assertEqual(resolved, str(moved))
            repository.update_survey_folder.assert_called_once_with(7, str(moved))


class TrackRepositoryUpdateTests(unittest.TestCase):
    """SQL-запись найденной папки в Survey_Item.Folder."""

    def test_update_survey_folder_updates_row_by_survey_id(self):
        engine = Mock()
        context = Mock()
        connection = Mock()
        context.__enter__ = Mock(return_value=connection)
        context.__exit__ = Mock(return_value=False)
        engine.begin.return_value = context
        folder = str(Path("e:/Roads/2026/21/part"))
        TrackRepository(engine).update_survey_folder(7, folder)
        statement = connection.execute.call_args.args[0]
        sql = str(statement)
        self.assertIn("UPDATE dbo", sql)
        self.assertIn("Survey_Item", sql)
        self.assertIn("Folder", sql)
        self.assertEqual(set(statement.compile().params.values()), {7, folder})


class VideoFolderFinderStopTests(unittest.TestCase):
    """Отмена поиска папки съёмки."""

    def test_find_stops_when_cancelled(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "2026" / "21" / "part"
            target.mkdir(parents=True)
            (target / "Cam1.dav").write_bytes(b"")
            root = str(Path(temp) / "2026")
            finder = VideoFolderFinder()
            self.assertEqual(finder.find("part", [root]), target)
            self.assertIsNone(finder.find("part", [root], stop=lambda: True))


class VideoPathServiceLocateTests(unittest.TestCase):
    """Поиск без побочных эффектов и отдельная фиксация результата."""

    def setUp(self):
        self.roots = Mock()
        self.finder = Mock()
        self.repository = Mock()
        self.service = VideoPathService(
            roots=self.roots, finder=self.finder, repository=self.repository,
        )

    @patch("services.video_path_service.VideoLocator.camera_file", return_value=None)
    def test_locate_does_not_touch_settings_or_database(self, _camera_file):
        found = Path("e:/Roads/2026/99/part")
        self.roots.load.return_value = ["e:/Roads/2026"]
        self.finder.find.return_value = found
        stop = Mock(return_value=False)
        self.assertEqual(
            self.service.locate("e:/Roads/2026/21/part", stop=stop),
            (str(found), True),
        )
        self.finder.find.assert_called_once_with("part", ["e:/Roads/2026"], stop=stop)
        self.roots.remember.assert_not_called()
        self.repository.update_survey_folder.assert_not_called()

    @patch("services.video_path_service.VideoLocator.camera_file", return_value=None)
    def test_locate_reports_missing_folder(self, _camera_file):
        self.roots.load.return_value = []
        self.finder.find.return_value = None
        self.assertEqual(
            self.service.locate("e:/Roads/2026/21/part"),
            ("e:/Roads/2026/21/part", False),
        )

    def test_commit_saves_only_moved_folder(self):
        folder = "e:/Roads/2026/21/part"
        self.assertEqual(self.service.commit(5, folder, folder, True), folder)
        self.roots.remember.assert_called_once_with(folder)
        self.repository.update_survey_folder.assert_not_called()
        moved = "e:/Roads/2026/99/part"
        self.assertEqual(self.service.commit(5, folder, moved, True), moved)
        self.roots.remember.assert_called_with(moved)
        self.repository.update_survey_folder.assert_called_once_with(5, moved)

    def test_commit_ignores_not_found_folder(self):
        folder = "e:/Roads/2026/21/part"
        self.assertEqual(self.service.commit(5, folder, folder, False), folder)
        self.roots.remember.assert_not_called()
        self.repository.update_survey_folder.assert_not_called()


class VideoSearchWorkerTests(unittest.TestCase):
    """Фоновый поток поиска папки съёмки."""

    def test_run_emits_located_folder(self):
        service = Mock()
        service.locate.return_value = ("e:/Roads/2026/99/part", True)
        worker = VideoSearchWorker(3, service, 7, "e:/Roads/2026/21/part")
        results = []
        worker.done.connect(lambda *args: results.append(args))
        worker.run()
        self.assertEqual(
            results,
            [(3, 7, "e:/Roads/2026/21/part", "e:/Roads/2026/99/part", True)],
        )
        self.assertEqual(service.locate.call_args.kwargs["stop"], worker.stopped)

    def test_cancelled_worker_does_not_emit_result(self):
        service = Mock()
        worker = None

        def locate(folder, stop=None):
            worker.cancel()
            return folder, False

        service.locate.side_effect = locate
        worker = VideoSearchWorker(3, service, 7, "e:/Roads/2026/21/part")
        results = []
        worker.done.connect(lambda *args: results.append(args))
        worker.run()
        self.assertEqual(results, [])
        self.assertTrue(worker.stopped())


class VideoSearchControllerTests(unittest.TestCase):
    """Запуск фонового поиска и остановка предыдущего потока."""

    def setUp(self):
        self.controller = VideoSearchController(Mock())

    @patch("services.video_path_service.VideoSearchWorker")
    def test_start_cancels_previous_worker(self, worker_class):
        first, second = Mock(), Mock()
        worker_class.side_effect = [first, second]
        self.controller.start(1, "e:/Roads/2026/21/first")
        self.controller.start(2, "e:/Roads/2026/21/second")
        first.start.assert_called_once_with()
        first.cancel.assert_called_once_with()
        second.start.assert_called_once_with()
        second.cancel.assert_not_called()
        self.assertTrue(self.controller.is_searching())

    @patch("services.video_path_service.VideoSearchWorker")
    def test_stale_result_is_ignored(self, worker_class):
        worker_class.return_value = Mock()
        results = []
        self.controller.finished.connect(lambda *args: results.append(args))
        old_gen = self.controller.start(1, "e:/Roads/2026/21/first")
        new_gen = self.controller.start(2, "e:/Roads/2026/21/second")
        self.controller._on_done(old_gen, 1, "e:/Roads/2026/21/first", "x", True)
        self.assertEqual(results, [])
        self.controller._on_done(new_gen, 2, "e:/Roads/2026/21/second", "y", True)
        self.assertEqual(results, [(2, "e:/Roads/2026/21/second", "y", True)])
        self.assertFalse(self.controller.is_searching())

    @patch("services.video_path_service.VideoSearchWorker")
    def test_cancel_stops_worker_and_ignores_result(self, worker_class):
        worker = Mock()
        worker_class.return_value = worker
        results = []
        self.controller.finished.connect(lambda *args: results.append(args))
        gen = self.controller.start(1, "e:/Roads/2026/21/first")
        self.controller.cancel()
        worker.cancel.assert_called_once_with()
        self.controller._on_done(gen, 1, "e:/Roads/2026/21/first", "x", True)
        self.assertEqual(results, [])


class VideoSearchThreadTests(unittest.TestCase):
    """Сквозной поиск папки съёмки в отдельном потоке."""

    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])

    def test_controller_searches_in_separate_thread(self):
        with tempfile.TemporaryDirectory() as temp:
            settings_file = Path(temp) / "settings.json"
            root = Path(temp) / "Roads" / "2026"
            moved = root / "99" / "part"
            moved.mkdir(parents=True)
            (moved / "Cam1.dav").write_bytes(b"")
            old_folder = str(root / "21" / "part")
            threads = []
            with patch("services.video_path_service.Settings.FILE", settings_file):
                VideoRootStore.remember(str(root / "21" / "part"))
                service = VideoPathService()
                original = service.locate

                def locate(folder, stop=None):
                    threads.append(threading.get_ident())
                    return original(folder, stop=stop)

                service.locate = locate
                controller = VideoSearchController(service)
                results = []
                loop = QEventLoop()
                controller.finished.connect(lambda *args: (results.append(args), loop.quit()))
                controller.start(7, old_folder)
                QTimer.singleShot(5000, loop.quit)
                loop.exec()
                controller.shutdown()
            self.assertEqual(results, [(7, old_folder, str(moved), True)])
            self.assertNotEqual(threads, [threading.get_ident()])


if __name__ == "__main__":
    unittest.main()
