"""Работа с видео: поиск файлов, извлечение кадров и конвертация."""

import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtGui import QPixmap

from utils.video_ffmpeg import FfmpegProbe
from utils.video_timeline import VideoTimeline

EXTRACT_TIMEOUT = 60
CONVERT_TIMEOUT = 5
FRAME_INSET = 0.4


class VideoLocator:
    """Поиск файла съемки в папке: Cam1 при наличии Novatel, иначе Cam2."""

    CAMERAS = ("Cam1", "Cam2")
    VIDEO_SUFFIXES = (".dav", ".avi")

    @staticmethod
    def has_novatel(folder):
        """Проверяет наличие подпапки Novatel без учета регистра."""
        base = Path(folder)
        if (base / "Novatel").is_dir():
            return True
        try:
            return any(path.is_dir() and path.name.lower() == "novatel" for path in base.iterdir())
        except OSError:
            return False

    @classmethod
    def camera(cls, folder):
        """Возвращает имя камеры для папки съемки."""
        return cls.CAMERAS[0] if cls.has_novatel(folder) else cls.CAMERAS[1]

    @classmethod
    def camera_file(cls, folder):
        """Находит файл видео нужной камеры."""
        if not folder:
            return None
        base = Path(folder)
        if not base.is_dir():
            return None
        cams = cls.CAMERAS if cls.has_novatel(base) else cls.CAMERAS[::-1]
        for cam in cams:
            for ext in cls.VIDEO_SUFFIXES:
                path = base / f"{cam}{ext}"
                if path.is_file():
                    return path
        return None


class FrameProcess:
    """Запускает ffmpeg для извлечения кадра с возможностью отмены."""

    def __init__(self):
        self._proc = None

    def extract(self, video_path, seek, out_path, timeout=EXTRACT_TIMEOUT):
        """Извлекает кадр; возвращает True при успехе."""
        try:
            self._proc = subprocess.Popen(FfmpegProbe.frame_command(video_path, seek, out_path),
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self._proc.communicate(timeout=timeout)
            return self._proc.returncode == 0
        except (subprocess.SubprocessError, OSError):
            return False
        finally:
            self._proc = None

    def kill(self):
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass


class FrameWorker(QThread):
    """Базовый поток извлечения кадра с поддержкой отмены."""

    def __init__(self):
        super().__init__()
        self._process = FrameProcess()
        self._cancelled = False

    def cancel(self):
        self._cancelled = True
        self.requestInterruption()
        self._process.kill()

    def stopped(self):
        return self._cancelled or self.isInterruptionRequested()


class FramesWorker(FrameWorker):
    """Извлекает начальный и конечный кадры видео в фоне."""

    done = Signal(int, object, object, float, float)

    def __init__(self, gen, video_path, start_fraction=0.0):
        super().__init__()
        self.gen = gen
        self.video_path = str(video_path)
        try:
            self.start_fraction = max(0.0, min(1.0, float(start_fraction or 0.0)))
        except (TypeError, ValueError):
            self.start_fraction = 0.0

    def _start_seek(self, duration, fps, seek_end):
        """Находит время внутри кадра по заданной доле видео."""
        rate = fps or 25.0
        if self.start_fraction <= 0 or not duration or duration <= 0:
            return 0.001
        total = max(1, int(round(duration * rate)))
        if total <= 1:
            return 0.001
        index = int(round(self.start_fraction * (total - 1)))
        start = (index + FRAME_INSET) / rate
        return min(max(0.001, start), seek_end)

    def _extract(self, seek, out_path):
        if not self._process.extract(self.video_path, seek, out_path) or self.stopped():
            return None
        pix = QPixmap(out_path)
        return None if pix.isNull() else pix

    def run(self):
        duration, fps = FfmpegProbe.info(self.video_path)
        seek_start = 0.001
        if duration and duration > 0:
            frame = 1.0 / (fps if fps else 25.0)
            seek_end = max(seek_start, duration - 1.5 * frame)
        else:
            seek_end = 10.0
        if seek_end <= seek_start:
            seek_end = seek_start + 1.0
        tmp_start = Path(tempfile.mktemp(suffix=".jpg"))
        tmp_end = Path(tempfile.mktemp(suffix=".jpg"))
        start_pix = end_pix = None
        try:
            start_pix = self._extract(self._start_seek(duration, fps, seek_end), str(tmp_start))
            if self.stopped():
                return
            end_pix = self._extract(seek_end, str(tmp_end))
        finally:
            for path in (tmp_start, tmp_end):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
        if not self.stopped():
            self.done.emit(self.gen, start_pix, end_pix, duration or 0.0, seek_end)


class ScrollWorker(FrameWorker):
    """Извлекает один кадр в указанной временной точке."""

    frame = Signal(int, object, str, str, float)

    def __init__(self, gen, video_path, seek, role, text=""):
        super().__init__()
        self.gen = gen
        self.video_path = str(video_path)
        self.seek = seek
        self.role = role
        self.text = text or f"{seek:.1f}s"

    def _grab(self, seek, out_path):
        """Возвращает pixmap кадра или None, если ffmpeg его не отдал."""
        if not self._process.extract(self.video_path, seek, out_path) or self.stopped():
            return None
        path = Path(out_path)
        if not path.is_file():
            return None
        pix = QPixmap(str(path))
        return None if pix.isNull() else pix

    def run(self):
        tmp = Path(tempfile.mktemp(suffix=".jpg"))
        pix = None
        try:
            pix = self._grab(self.seek, str(tmp))
            if pix is None and self.seek > 0.05 and not self.stopped():
                pix = self._grab(self.seek - min(0.25, self.seek / 2), str(tmp))
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        if not self.stopped():
            self.frame.emit(self.gen, pix, self.role, self.text, float(self.seek))


class ConversionCancelled(Exception):
    """Конвертация остановлена пользователем."""


class VideoConverter:
    """Копирует файлы съемки и конвертирует DAV в AVI."""

    STEPS_PER_TASK = 4
    DAV = ".dav"
    SMI = ".smi"
    AVI = ".avi"

    def __init__(self, tasks, dest):
        self.tasks = tasks
        self.dest = Path(dest)
        self._cancel = threading.Event()
        self._proc = None

    @property
    def total_steps(self):
        return len(self.tasks) * self.STEPS_PER_TASK

    def cancel(self):
        self._cancel.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    def _check_cancel(self):
        if self._cancel.is_set():
            raise ConversionCancelled()

    @staticmethod
    def camera_for(folder):
        return VideoLocator.camera(folder)

    def _convert_to_avi(self, dav, avi):
        """Конвертирует MJPEG без перекодирования."""
        self._proc = subprocess.Popen(
            [FfmpegProbe.FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
             "-f", "mjpeg", "-i", str(dav), "-c:v", "copy", "-c:a", "copy", str(avi)],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        while self._proc.poll() is None:
            if self._cancel.wait(0.2):
                self._proc.terminate()
                try:
                    self._proc.wait(CONVERT_TIMEOUT)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                raise ConversionCancelled()
        err = self._proc.stderr.read().decode("utf-8", "replace").strip()
        if self._proc.returncode != 0:
            raise RuntimeError(f"ffmpeg (код {self._proc.returncode}): {err or 'неизвестная ошибка'}")

    def run(self, on_progress):
        """Конвертирует список съемок, сообщая прогресс через callback."""
        errors = []
        total = self.total_steps
        step = 0
        for idx, (name, desc, folder) in enumerate(self.tasks):
            base = f"{name}_{desc}"
            dav = self.dest / (base + self.DAV)
            smi = self.dest / (base + self.SMI)
            avi = self.dest / (base + self.AVI)
            try:
                cam = self.camera_for(folder)
                self._check_cancel()
                on_progress(step, total, f"Копируем {base}.dav ({cam})")
                shutil.copy2(Path(folder) / f"{cam}.dav", dav)
                step += 1
                self._check_cancel()
                on_progress(step, total, f"Копируем {base}.smi")
                smi_src = Path(folder) / f"{cam}.smi"
                if smi_src.exists():
                    shutil.copy2(smi_src, smi)
                step += 1
                self._check_cancel()
                on_progress(step, total, f"Конвертируем {base}.avi")
                self._convert_to_avi(dav, avi)
                step += 1
                self._check_cancel()
                on_progress(step, total, f"Удаляем {base}.dav")
                dav.unlink(missing_ok=True)
                step += 1
                on_progress(step, total, f"Готово: {base}.avi")
            except ConversionCancelled:
                raise
            except Exception as exc:
                errors.append(f"{base}: {exc}")
                step = (idx + 1) * self.STEPS_PER_TASK
                on_progress(step, total, f"Ошибка: {base}")
        return errors


class ConvertWorker(QThread):
    """Qt-поток для выполнения VideoConverter."""

    progress = Signal(int, int, str)
    done = Signal(bool, list)

    def __init__(self, tasks, dest):
        super().__init__()
        self.converter = VideoConverter(tasks, dest)

    def cancel(self):
        self.converter.cancel()

    def run(self):
        try:
            errors = self.converter.run(self.progress.emit)
        except ConversionCancelled:
            self.done.emit(True, [])
            return
        self.done.emit(False, errors)


class VideoFrameController(QObject):
    """Управляет загрузкой и перемоткой кадров текущего видео."""

    START = "start"
    END = "end"
    FIRST_SEEK = VideoTimeline.FIRST_SEEK
    DEFAULT_DURATION = VideoTimeline.DEFAULT_DURATION
    DEFAULT_FPS = VideoTimeline.DEFAULT_FPS
    DEBOUNCE_MS = 30

    frames_ready = Signal(object, object, float, float)
    frame_ready = Signal(str, object, str, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.folder = None
        self.video = None
        self.duration = 0.0
        self.fps = self.DEFAULT_FPS
        self._timeline = VideoTimeline(self.duration, self.fps)
        self.time_start = self.FIRST_SEEK
        self.time_end = 0.0
        self.start_fraction = 0.0
        self._frame_gen = 0
        self._scroll_gen = 0
        self._frame_worker = None
        self._scroll_worker = None
        self._workers = set()
        self._scroll_pending = False
        self._scroll_target = None
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.setInterval(self.DEBOUNCE_MS)
        self._scroll_timer.timeout.connect(self._launch_scroll)

    @property
    def track_start(self):
        return self._timeline.track_start

    @track_start.setter
    def track_start(self, value):
        self._timeline.track_start = value

    @property
    def track_end(self):
        return self._timeline.track_end

    @track_end.setter
    def track_end(self, value):
        self._timeline.track_end = value

    def set_folder(self, folder):
        """Задает папку, в которой ищется видео."""
        self.folder = folder

    def load(self):
        """Ищет видео и запускает асинхронную загрузку кадров."""
        self._frame_gen += 1
        gen = self._frame_gen
        self._cancel_frame_worker()
        self._cancel_scroll_worker()
        video = VideoLocator.camera_file(self.folder)
        if video is None:
            self.video = None
            self.duration = 0.0
            self._sync_timeline()
            self.time_start = self.FIRST_SEEK
            self.time_end = 0.0
            return False
        self.video = video
        worker = FramesWorker(gen, video, self.start_fraction)
        worker.done.connect(self._on_frames_ready)
        self._start_worker(worker, "_frame_worker")
        return True

    def current_time(self, role):
        return self.time_end if role == self.END else self.time_start

    def _sync_timeline(self):
        self._timeline.duration = self.duration
        self._timeline.fps = self.fps

    def frame_duration(self):
        self._sync_timeline()
        return self._timeline.current_frame_duration()

    def frame_number(self, t):
        self._sync_timeline()
        return self._timeline.frame_number(t)

    def frame_count(self):
        self._sync_timeline()
        return self._timeline.frame_count()

    def frame_label(self, t):
        self._sync_timeline()
        return self._timeline.frame_label(t)

    def set_track_span(self, start_time, end_time):
        self._timeline.set_track_span(start_time, end_time)
        if self.track_span() > 0:
            limit = self.end_limit()
            if limit is not None:
                self.time_end = min(self.time_end, limit)
                self.time_start = min(self.time_start, limit)

    def track_span(self):
        return self._timeline.track_span()

    def position_fraction(self, video_time):
        self._sync_timeline()
        return self._timeline.position_fraction(video_time)

    def time_at_fraction(self, fraction):
        self._sync_timeline()
        return self._timeline.time_at_fraction(fraction)

    def set_start_fraction(self, fraction):
        try:
            self.start_fraction = max(0.0, min(1.0, float(fraction or 0.0)))
        except (TypeError, ValueError):
            self.start_fraction = 0.0
        return self.start_fraction

    def track_time(self, video_time):
        self._sync_timeline()
        return self._timeline.track_time(video_time)

    def track_time_label(self, video_time):
        self._sync_timeline()
        return self._timeline.track_time_label(video_time)

    def end_limit(self):
        self._sync_timeline()
        return self._timeline.end_limit()

    def step(self, role, direction, frames=1):
        """Перематывает видео на заданное число кадров."""
        if self.video is None:
            return False
        new_time = self._next_time(role, direction, frames)
        if new_time is None:
            return False
        if role == self.END:
            self.time_end = new_time
        else:
            self.time_start = new_time
        self._scroll_pending = True
        self._scroll_target = (role, new_time)
        if self._scroll_worker is None:
            self._scroll_timer.start()
        return True

    def _next_time(self, role, direction, frames=1):
        current = self.current_time(role)
        step = self.frame_duration() * max(1, int(frames or 1))
        limit = self.end_limit()
        if direction > 0:
            new_time = min(current + step, limit if limit is not None else self.DEFAULT_DURATION)
        else:
            new_time = max(current - step, self.FIRST_SEEK)
        return None if abs(new_time - current) < 1e-6 else new_time

    def _launch_scroll(self):
        """Запускает извлечение последнего запрошенного кадра."""
        if not self._scroll_pending or self.video is None or self._scroll_worker is not None:
            return
        role, time_value = self._scroll_target
        self._scroll_pending = False
        self._scroll_gen += 1
        worker = ScrollWorker(self._scroll_gen, self.video, time_value, role, self.frame_label(time_value))
        worker.frame.connect(self._on_scroll_frame)
        self._start_worker(worker, "_scroll_worker")

    def _start_worker(self, worker, attr):
        worker.finished.connect(lambda: self._worker_finished(worker))
        self._workers.add(worker)
        setattr(self, attr, worker)
        worker.start()

    def _cancel_frame_worker(self):
        worker, self._frame_worker = self._frame_worker, None
        if worker is not None:
            worker.cancel()

    def _cancel_scroll_worker(self):
        self._scroll_timer.stop()
        self._scroll_pending = False
        worker, self._scroll_worker = self._scroll_worker, None
        if worker is not None:
            worker.cancel()

    def _worker_finished(self, worker):
        self._workers.discard(worker)
        if self._frame_worker is worker:
            self._frame_worker = None
        was_scroll = self._scroll_worker is worker
        if was_scroll:
            self._scroll_worker = None
        worker.deleteLater()
        if was_scroll:
            self._launch_scroll()

    def _on_frames_ready(self, gen, start_pix, end_pix, duration, seek_end):
        if gen != self._frame_gen:
            return
        probed, fps = FfmpegProbe.info(self.video) if self.video else (duration, None)
        self.duration = probed or duration or 0.0
        self.fps = fps or self.DEFAULT_FPS
        self._sync_timeline()
        limit = self.end_limit()
        self.time_start = self.FIRST_SEEK
        if self.start_fraction > 0:
            start = self.time_at_fraction(self.start_fraction)
            self.time_start = min(max(self.FIRST_SEEK, start), limit or start)
        self.time_end = seek_end if limit is None else min(seek_end, limit)
        self.frames_ready.emit(start_pix, end_pix, self.duration, self.time_end)

    def _on_scroll_frame(self, gen, pixmap, role, time_text, seek):
        if gen != self._scroll_gen:
            return
        self.frame_ready.emit(role, pixmap, time_text, seek)

    def shutdown(self):
        """Останавливает фоновые потоки перед завершением приложения."""
        self._scroll_timer.stop()
        self._scroll_pending = False
        for worker in list(self._workers):
            try:
                worker.cancel()
                worker.wait(2000)
            except RuntimeError:
                pass
        self._workers.clear()
        self._frame_worker = None
        self._scroll_worker = None
