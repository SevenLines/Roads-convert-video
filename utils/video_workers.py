"""Фоновые потоки и файловая конвертация видео."""

import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QPixmap

from utils.video_ffmpeg import FfmpegProbe

EXTRACT_TIMEOUT = 60
CONVERT_TIMEOUT = 5
FRAME_INSET = 0.4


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
            # ffmpeg может вернуть 0 и не записать кадр (за пределами видео)
            return (self._proc.returncode == 0
                    and Path(str(out_path)).is_file())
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
        from utils.video import VideoLocator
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
