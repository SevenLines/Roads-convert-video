"""Запоминание корней видео и поиск перемещённых папок съёмок.

Классы одной бизнес-логики:

* :class:`VideoRootStore` — последние корни видео (два уровня выше папки съёмки)
  в ``settings.json`` (ключ ``video_paths``);
* :class:`VideoFolderFinder` — поиск папки съёмки по имени в сохранённых корнях;
* :class:`VideoPathService` — разрешение папки съёмки: проверка видео на месте,
  поиск в сохранённых корнях, запоминание корня и запись пути в ``Survey_Item.Folder``;
* :class:`VideoSearchWorker` — фоновый поток поиска папки с возможностью отмены;
* :class:`VideoSearchController` — запуск фонового поиска: новый поиск
  останавливает предыдущий поток, устаревшие результаты игнорируются.
"""

import os
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal

from common import Settings
from repositories.track_repository import TrackRepository
from utils.video import VideoLocator


class VideoRootStore:
    """Последние успешно открытые корни видео в ``settings.json``."""

    KEY = "video_paths"
    LIMIT = 20

    @classmethod
    def load(cls):
        """Сохранённые корни видео (последний открытый — первым)."""
        raw = Settings.load().get(cls.KEY)
        if not isinstance(raw, list):
            return []
        return [str(item) for item in raw if isinstance(item, str) and item.strip()]

    @staticmethod
    def root_for(folder):
        """Корень видео для папки съёмки: на два уровня выше неё."""
        if not folder:
            return None
        path = Path(folder)
        if len(path.parts) < 3:
            return None
        return str(path.parent.parent)

    @classmethod
    def remember(cls, folder):
        """Запоминает корень папки съёмки первым в списке."""
        root = cls.root_for(folder)
        if root is None:
            return None
        roots = cls.load()
        if roots and cls._key(roots[0]) == cls._key(root):
            return root
        key = cls._key(root)
        roots = [item for item in roots if cls._key(item) != key]
        roots.insert(0, root)
        try:
            Settings.save(**{cls.KEY: roots[: cls.LIMIT]})
        except OSError:
            # Недоступный settings.json не должен мешать показу видео
            pass
        return root

    @staticmethod
    def _key(path):
        return os.path.normcase(os.path.normpath(str(path)))


class VideoFolderFinder:
    """Поиск папки съёмки по имени в сохранённых корнях видео."""

    MAX_DEPTH = 4

    def find(self, folder_name, roots, stop=None):
        """Путь к папке с видео из сохранённых корней или None.

        ``stop`` — необязательная функция проверки отмены поиска.
        """
        if not folder_name:
            return None
        wanted = str(folder_name).casefold()
        for root in roots or ():
            if not root:
                continue
            found = self._find_in_root(root, wanted, stop)
            if found is not None:
                return found
            if self._stopped(stop):
                return None
        return None

    def _find_in_root(self, root, wanted, stop=None):
        base = Path(root)
        if not base.is_dir():
            return None
        for current, dirs, _files in os.walk(base):
            if self._stopped(stop):
                return None
            path = Path(current)
            if path.name.casefold() == wanted and VideoLocator.camera_file(path) is not None:
                return path
            try:
                depth = len(path.relative_to(base).parts)
            except ValueError:
                depth = self.MAX_DEPTH
            dirs[:] = [] if depth >= self.MAX_DEPTH else [
                name for name in dirs if not name.startswith(".")
            ]
        return None

    @staticmethod
    def _stopped(stop):
        return stop is not None and stop()


class VideoPathService:
    """Разрешает папку съёмки и запоминает корни открытых видео."""

    def __init__(self, engine=None, roots=None, finder=None, repository=None):
        self.engine = engine
        self.roots = roots if roots is not None else VideoRootStore
        self.finder = finder if finder is not None else VideoFolderFinder()
        self.repository = repository
        if self.repository is None and engine is not None:
            self.repository = TrackRepository(engine)

    def set_engine(self, engine):
        self.engine = engine
        self.repository = TrackRepository(engine) if engine is not None else None

    def has_video(self, folder):
        """Есть ли уже файл видео в папке съёмки."""
        return bool(folder) and VideoLocator.camera_file(folder) is not None

    def locate(self, folder, stop=None):
        """Ищет папку с видео без записи в настройки и БД (можно в фоне).

        Возвращает пару ``(папка, найдена ли)``.
        """
        if not folder:
            return folder, False
        if self.has_video(folder):
            return folder, True
        found = self.finder.find(Path(folder).name, self.roots.load(), stop=stop)
        if found is None:
            return folder, False
        return str(found), True

    def commit(self, survey_id, folder, located, found):
        """Запоминает корень найденной папки и пишет новый путь в Survey_Item.Folder."""
        if not found or not located:
            return located
        self.roots.remember(located)
        if located != folder:
            self._save_folder(survey_id, located)
        return located

    def resolve(self, survey_id, folder):
        """Возвращает папку с видео: прежнюю или найденную в сохранённых корнях."""
        located, found = self.locate(folder)
        return self.commit(survey_id, folder, located, found)

    def _save_folder(self, survey_id, folder):
        """Записывает найденную папку в Survey_Item.Folder, не ломая показ видео."""
        if survey_id is None or self.repository is None:
            return False
        try:
            self.repository.update_survey_folder(survey_id, folder)
        except Exception:
            # Ошибка записи в БД не должна мешать показу видео
            return False
        return True


class VideoSearchWorker(QThread):
    """Фоновый поиск папки съёмки с возможностью отмены."""

    done = Signal(int, object, object, object, bool)

    def __init__(self, gen, service, survey_id, folder):
        super().__init__()
        self.gen = gen
        self.service = service
        self.survey_id = survey_id
        self.folder = folder
        self._cancelled = threading.Event()

    def cancel(self):
        """Просит поток остановить поиск."""
        self._cancelled.set()
        self.requestInterruption()

    def stopped(self):
        return self._cancelled.is_set() or self.isInterruptionRequested()

    def run(self):
        located, found = self.service.locate(self.folder, stop=self.stopped)
        if not self.stopped():
            self.done.emit(self.gen, self.survey_id, self.folder, located, found)


class VideoSearchController(QObject):
    """Фоновый поиск папки съёмки: новый поиск останавливает предыдущий поток."""

    finished = Signal(object, object, object, bool)

    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self._gen = 0
        self._worker = None
        self._workers = set()

    def is_searching(self):
        return self._worker is not None

    def start(self, survey_id, folder):
        """Запускает новый поиск, отменяя предыдущий."""
        self.cancel()
        self._gen += 1
        gen = self._gen
        worker = VideoSearchWorker(gen, self.service, survey_id, folder)
        worker.done.connect(self._on_done)
        worker.finished.connect(lambda: self._worker_finished(worker))
        self._workers.add(worker)
        self._worker = worker
        worker.start()
        return gen

    def cancel(self):
        """Останавливает текущий поиск; его результат будет проигнорирован."""
        self._gen += 1
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.cancel()

    def shutdown(self):
        """Останавливает все потоки поиска перед выходом из приложения."""
        self.cancel()
        for worker in list(self._workers):
            try:
                worker.cancel()
                worker.wait(2000)
            except RuntimeError:
                pass
        self._workers.clear()
        self._worker = None

    def _on_done(self, gen, survey_id, folder, located, found):
        if gen != self._gen:
            return
        self._worker = None
        self.finished.emit(survey_id, folder, located, found)

    def _worker_finished(self, worker):
        self._workers.discard(worker)
        try:
            worker.deleteLater()
        except RuntimeError:
            pass
