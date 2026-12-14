"""Работа с видео съёмки: поиск файлов, ffprobe/ffmpeg, кадры, конвертация .dav → .avi.

Модуль не знает о конкретных окнах приложения: он принимает пути к папкам
и отдаёт результаты через сигналы/колбэки, поэтому его можно использовать
из любой страницы (``pages/convert_page.py``, ``pages/track_page.py``).
"""

import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtGui import QPixmap

EXTRACT_TIMEOUT = 60  # секунд на извлечение одного кадра
CONVERT_TIMEOUT = 5  # секунд ожидания после terminate()

# Куда внутри кадра ставить -ss: не на границу (там ffmpeg иногда отдаёт
# соседний кадр), но и не в середину — иначе round(t*fps) съедет на соседний
# номер кадра и подпись перестанет совпадать с картинкой
FRAME_INSET = 0.4


# ---------- Файлы съёмки ----------

class VideoLocator:
    """Поиск файла съёмки в папке: Cam1 (если есть Novatel), иначе Cam2."""

    CAMERAS = ("Cam1", "Cam2")
    VIDEO_SUFFIXES = (".dav", ".avi")

    @staticmethod
    def has_novatel(folder):
        """Проверяет наличие подпапки Novatel в папке с видео (без учёта регистра)."""
        base = Path(folder)
        if (base / "Novatel").is_dir():
            return True
        try:
            return any(p.is_dir() and p.name.lower() == "novatel" for p in base.iterdir())
        except OSError:
            return False

    @classmethod
    def camera(cls, folder):
        """Имя камеры съёмки: Cam1 при наличии подпапки Novatel, иначе Cam2."""
        return cls.CAMERAS[0] if cls.has_novatel(folder) else cls.CAMERAS[1]

    @classmethod
    def camera_file(cls, folder):
        """Находит файл съёмки в папке: Cam1 (если есть Novatel), иначе Cam2."""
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


# ---------- ffprobe/ffmpeg ----------

class FfmpegProbe:
    """Запросы к ffmpeg/ffprobe: наличие, длительность, частота кадров, кадры.

    Результаты ffprobe кэшируются в полях класса, поэтому повторный вызов
    (в том числе из GUI-потока) стоит почти ничего.
    """

    FFMPEG = "ffmpeg"
    FFPROBE = "ffprobe"
    PROBE_TIMEOUT = 10
    COUNT_TIMEOUT = 120

    # Кэш длительностей видео: путь -> длительность (или None)
    _DURATION_CACHE = {}
    _VIDEO_INFO_CACHE = {}  # путь -> (duration, fps)

    @classmethod
    def available(cls):
        """Есть ли ffmpeg в PATH."""
        return shutil.which(cls.FFMPEG) is not None

    @classmethod
    def duration(cls, video_path):
        """Длительность видео через ffprobe. Возвращает float или None (с кэшем)."""
        key = str(video_path)
        if key in cls._DURATION_CACHE:
            return cls._DURATION_CACHE[key]
        value = None
        try:
            res = subprocess.run(
                [cls.FFPROBE, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", key],
                capture_output=True, text=True, timeout=cls.PROBE_TIMEOUT,
            )
            if res.returncode == 0 and res.stdout.strip():
                value = float(res.stdout.strip())
        except (subprocess.SubprocessError, ValueError, OSError):
            value = None
        cls._DURATION_CACHE[key] = value
        return value

    @staticmethod
    def rate(value):
        """Разбирает частоту кадров ffprobe вида '25/1' или '30000/1001'."""
        try:
            if "/" in value:
                num, _, den = value.partition("/")
                num, den = float(num), float(den)
                if num <= 0 or den <= 0:
                    return None
                return num / den
            rate = float(value)
            return rate if rate > 0 else None
        except (ValueError, ZeroDivisionError):
            return None

    @classmethod
    def info(cls, video_path):
        """Длительность и частота кадров через ffprobe.

        Возвращает ``(duration, fps)``; неизвестные значения — ``None``.
        Результат кэшируется, поэтому повторный вызов (в том числе из
        GUI-потока) стоит почти ничего.
        """
        key = str(video_path)
        if key in cls._VIDEO_INFO_CACHE:
            return cls._VIDEO_INFO_CACHE[key]

        duration = None
        fps = None
        try:
            res = subprocess.run(
                [cls.FFPROBE, "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=r_frame_rate:format=duration",
                 "-of", "default=noprint_wrappers=1", key],
                capture_output=True, text=True, timeout=cls.PROBE_TIMEOUT,
            )
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    name, _, value = line.partition("=")
                    name = name.strip()
                    value = value.strip()
                    if name == "r_frame_rate":
                        fps = cls.rate(value)
                    elif name == "duration":
                        try:
                            duration = float(value)
                        except ValueError:
                            duration = None
        except (subprocess.SubprocessError, OSError):
            duration, fps = None, None

        if not duration or duration <= 0:
            # .dav (raw MJPEG) не сообщает duration вовсе — считаем кадры
            frames = cls.count_frames(key)
            if frames and fps:
                duration = frames / fps
        if not duration or duration <= 0:
            duration = cls.duration(key)
        info = (duration if duration and duration > 0 else None, fps)
        cls._VIDEO_INFO_CACHE[key] = info
        return info

    @classmethod
    def count_frames(cls, video_path):
        """Число кадров видео через ffprobe (перебор пакетов, без декодирования)."""
        try:
            res = subprocess.run(
                [cls.FFPROBE, "-v", "error", "-select_streams", "v:0", "-count_packets",
                 "-show_entries", "stream=nb_read_packets",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(video_path)],
                capture_output=True, text=True, timeout=cls.COUNT_TIMEOUT,
            )
        except (subprocess.SubprocessError, OSError):
            return None
        if res.returncode != 0:
            return None
        lines = res.stdout.strip().splitlines()
        if not lines:
            return None
        try:
            frames = int(lines[0])
        except ValueError:
            return None
        return frames if frames > 0 else None

    @classmethod
    def frame_command(cls, video_path, seek, out_path):
        """Команда ffmpeg для извлечения одного кадра в момент seek."""
        return [
            cls.FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{seek:.3f}", "-i", str(video_path),
            "-vframes", "1", "-q:v", "2", str(out_path),
        ]


# ---------- Извлечение кадров ----------

class FrameProcess:
    """Запуск ffmpeg с возможностью прервать текущий процесс."""

    def __init__(self):
        self._proc = None

    def extract(self, video_path, seek, out_path, timeout=EXTRACT_TIMEOUT):
        """Извлекает кадр; True при успехе. Безопасно вызывать после kill()."""
        try:
            self._proc = subprocess.Popen(
                FfmpegProbe.frame_command(video_path, seek, out_path),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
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
    """Базовый поток извлечения кадра из видео с возможностью отмены."""

    def __init__(self):
        super().__init__()
        self._process = FrameProcess()
        self._cancelled = False

    def cancel(self):
        """Просит поток остановиться и убивает текущий процесс ffmpeg."""
        self._cancelled = True
        self.requestInterruption()
        self._process.kill()

    def stopped(self):
        return self._cancelled or self.isInterruptionRequested()


class FramesWorker(FrameWorker):
    """Извлекает первый и последний кадр видео в фоне (non-blocking)."""

    done = Signal(int, object, object, float, float)  # gen, start, end, duration, seek_end

    def __init__(self, gen, video_path, start_fraction=0.0):
        super().__init__()
        self.gen = gen
        self.video_path = str(video_path)
        # Доля видео 0…1, с которой показывается кадр: при переключении на
        # соседний заезд открываем то же место маршрута, а не начало видео
        try:
            self.start_fraction = max(0.0, min(1.0, float(start_fraction or 0.0)))
        except (TypeError, ValueError):
            self.start_fraction = 0.0

    def _start_seek(self, duration, fps, seek_end):
        """Время стартового кадра: доля видео -> время внутри нужного кадра."""
        rate = fps or 25.0
        if self.start_fraction <= 0 or not duration or duration <= 0:
            return 0.001
        total = max(1, int(round(duration * rate)))
        if total <= 1:
            return 0.001
        index = int(round(self.start_fraction * (total - 1)))
        # Внутри кадра, но не на границе — см. FRAME_INSET
        start = (index + FRAME_INSET) / rate
        return min(max(0.001, start), seek_end)

    def _extract(self, seek, out_path):
        if not self._process.extract(self.video_path, seek, out_path):
            return None
        if self.stopped():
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
            start_pix = self._extract(
                self._start_seek(duration, fps, seek_end), str(tmp_start)
            )
            if self.stopped():
                return
            end_pix = self._extract(seek_end, str(tmp_end))
        finally:
            for p in (tmp_start, tmp_end):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
        if self.stopped():
            return
        self.done.emit(self.gen, start_pix, end_pix, duration or 0.0, seek_end)


class ScrollWorker(FrameWorker):
    """Извлекает один кадр по заданному времени в фоне."""

    # gen, pixmap, role, time_text, seek — время кадра, по которому он извлечён
    frame = Signal(int, object, str, str, float)

    def __init__(self, gen, video_path, seek, role, text=""):
        super().__init__()
        self.gen = gen
        self.video_path = str(video_path)
        self.seek = seek
        self.role = role
        self.text = text or f"{seek:.1f}s"

    def _grab(self, seek, out_path):
        """Кадр в момент seek; None, если ffmpeg его не отдал."""
        if not self._process.extract(self.video_path, seek, out_path):
            return None
        if self.stopped():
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
            # Ровно на границе кадр иногда не отдаётся — пробуем чуть раньше
            if pix is None and self.seek > 0.05 and not self.stopped():
                pix = self._grab(self.seek - min(0.25, self.seek / 2), str(tmp))
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        if self.stopped():
            return
        self.frame.emit(self.gen, pix, self.role, self.text, float(self.seek))


# ---------- Конвертация .dav → .avi ----------

class ConversionCancelled(Exception):
    """Конвертация прервана пользователем."""


class VideoConverter:
    """Копирует .dav/.smi и конвертирует .dav → .avi через ffmpeg.

    ``tasks`` — список кортежей ``(name, desc, folder)``: из папки ``folder``
    берётся файл нужной камеры и сохраняется в ``dest`` как ``{name}_{desc}``.
    """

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

    # --- отмена ---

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

    # --- шаги ---

    @staticmethod
    def camera_for(folder):
        """Камера съёмки: Cam1 при наличии подпапки Novatel, иначе Cam2."""
        return VideoLocator.camera(folder)

    def _convert_to_avi(self, dav, avi):
        """Конвертация .dav (mjpeg) в .avi без перекодирования."""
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
        """Выполняет конвертацию, сообщая о шагах через ``on_progress(step, total, message)``.

        Возвращает список ошибок по съёмкам. При отмене бросает ``ConversionCancelled``.
        """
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
    """Поток конвертации видео (обёртка над ``VideoConverter``)."""

    progress = Signal(int, int, str)
    done = Signal(bool, list)  # cancelled, errors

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


# ---------- Управление кадрами текущего видео ----------

class VideoFrameController(QObject):
    """Состояние и загрузка кадров начала/конца текущего видео + перемотка.

    Не работает с виджетами: отдаёт кадры сигналами ``frames_ready`` /
    ``frame_ready``, а страница сама решает, куда их показать.
    """

    START = "start"
    END = "end"

    FIRST_SEEK = 0.001
    DEFAULT_DURATION = 3600.0  # запасное значение, если ffprobe не ответил
    DEFAULT_FPS = 25.0  # запасная частота кадров
    # Пауза на «сбор» быстрых щелчков колеса: за это время несколько шагов
    # сливаются в один запрос кадра, и перемотка не тормозит
    DEBOUNCE_MS = 30

    frames_ready = Signal(object, object, float, float)  # start_pix, end_pix, duration, seek_end
    frame_ready = Signal(str, object, str, float)  # role, pixmap, time_text, seek

    def __init__(self, parent=None):
        super().__init__(parent)
        self.folder = None
        self.video = None
        self.duration = 0.0
        self.fps = self.DEFAULT_FPS
        # Домен времени траектории (обычно 0 … N с) — не совпадает с длиной видео
        self.track_start = 0.0
        self.track_end = 0.0
        self.time_start = self.FIRST_SEEK
        self.time_end = 0.0
        # Доля видео 0…1, с которой открывать следующее видео: так при
        # переключении на соседний заезд кадр не сбрасывается в начало
        self.start_fraction = 0.0

        # Поколения запросов: ответы устаревших воркеров игнорируются
        self._frame_gen = 0
        self._scroll_gen = 0
        self._frame_worker = None
        self._scroll_worker = None
        self._workers = set()

        # Слияние быстрых шагов перемотки: пока кадр извлекается, новые
        # щелчки только запоминают цель (последнюю), а не запускают новый
        # ffmpeg. За счёт этого крутить колесо можно быстро и без задержек.
        self._scroll_pending = False
        self._scroll_target = None  # (role, time)
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.setInterval(self.DEBOUNCE_MS)
        self._scroll_timer.timeout.connect(self._launch_scroll)

    # ---------- источник ----------

    def set_folder(self, folder):
        """Задаёт папку съёмки (файл видео ищется в ней)."""
        self.folder = folder

    def load(self):
        """Ищет видео в папке и запускает загрузку кадров начала/конца.

        Возвращает True, если файл видео найден.
        """
        self._frame_gen += 1
        gen = self._frame_gen
        self._cancel_frame_worker()
        self._cancel_scroll_worker()  # другое видео — старые запросы кадров не нужны

        video = VideoLocator.camera_file(self.folder)
        if video is None:
            self.video = None
            self.duration = 0.0
            self.time_start = self.FIRST_SEEK
            self.time_end = 0.0
            return False

        self.video = video
        worker = FramesWorker(gen, video, self.start_fraction)
        worker.done.connect(self._on_frames_ready)
        self._start_worker(worker, "_frame_worker")
        return True

    def current_time(self, role):
        """Текущее время кадра для роли ('start' / 'end')."""
        return self.time_end if role == self.END else self.time_start

    # ---------- перемотка ----------

    def frame_duration(self):
        """Длительность одного кадра, с."""
        return 1.0 / self.fps if self.fps and self.fps > 0 else 1.0 / self.DEFAULT_FPS

    def frame_number(self, t):
        """Номер кадра для времени t (с единицы)."""
        return max(1, int(round(t * self.fps)) + 1)

    def frame_count(self):
        """Всего кадров в видео (0, если длительность неизвестна)."""
        if self.duration <= 0:
            return 0
        return max(1, int(round(self.duration * self.fps)))

    def frame_label(self, t):
        """Подпись кадра для метки: номер кадра и время."""
        total = self.frame_count()
        number = self.frame_number(t)
        if total:
            return f"кадр {number}/{total} · {t:.2f} с"
        return f"кадр {number} · {t:.2f} с"

    def set_track_span(self, start_time, end_time):
        """Задаёт домен времени траектории (с).

        Длина видео и длина траектории обычно разные (.dav — короткий
        MJPEG-ролик, траектория — весь лог GNSS), поэтому время кадра
        пересчитывается в время траектории пропорционально —
        см. :meth:`track_time`.
        """
        try:
            start = max(0.0, float(start_time or 0.0))
            end = max(0.0, float(end_time or 0.0))
        except (TypeError, ValueError):
            start = end = 0.0
        if end <= start:
            start = end = 0.0
        self.track_start = start
        self.track_end = end
        if self.track_span() > 0:
            limit = self.end_limit()
            if limit is not None:
                self.time_end = min(self.time_end, limit)
                self.time_start = min(self.time_start, limit)

    def track_span(self):
        """Длина траектории, с (0 — данных нет)."""
        return max(0.0, self.track_end - self.track_start)

    def position_fraction(self, video_time):
        """Доля пройденного видео 0…1, посчитанная по номеру кадра.

        Первый кадр даёт 0, последний — 1 (независимо от запаса в полкадра).
        Именно эта доля переводится в положение маркера на траектории.
        """
        total = self.frame_count()
        if total > 1:
            index = min(total - 1, max(0, self.frame_number(video_time) - 1))
            return index / (total - 1)
        if self.duration > 0:
            return max(0.0, min(1.0, float(video_time or 0.0) / self.duration))
        return 0.0

    def time_at_fraction(self, fraction):
        """Обратная к :meth:`position_fraction`: доля видео -> время кадра.

        Возвращает время внутри нужного кадра (см. ``FRAME_INSET``), поэтому
        ``frame_number(time)`` даёт ровно тот кадр, который покажет ffmpeg.
        """
        try:
            frac = max(0.0, min(1.0, float(fraction or 0.0)))
        except (TypeError, ValueError):
            frac = 0.0
        total = self.frame_count()
        if total > 1:
            index = int(round(frac * (total - 1)))
            index = min(total - 1, max(0, index))
            return (index + FRAME_INSET) * self.frame_duration()
        if self.duration > 0:
            return max(self.FIRST_SEEK, frac * self.duration)
        return self.FIRST_SEEK

    def set_start_fraction(self, fraction):
        """Доля видео 0…1, с которой открывать следующее видео.

        Страница выставляет её перед :meth:`load`: при переключении на
        соседний заезд нужно показать кадр той же точки маршрута, а не
        начало ролика. ``None`` / 0 — открывать с начала.
        """
        try:
            self.start_fraction = max(0.0, min(1.0, float(fraction or 0.0)))
        except (TypeError, ValueError):
            self.start_fraction = 0.0
        return self.start_fraction

    def track_time(self, video_time):
        """Время кадра -> время траектории (пропорционально длинам).

        Первый кадр даёт начало траектории, последний — её конец.
        """
        span = self.track_span()
        if span <= 0:
            return max(0.0, float(video_time or 0.0))
        return self.track_start + self.position_fraction(video_time) * span

    def track_time_label(self, video_time):
        """Подпись времени траектории для кадра ('' — если траектории нет)."""
        if self.track_span() <= 0:
            return ""
        return f"трек {self.track_time(video_time):.2f} с"

    def end_limit(self):
        """Последнее доступное время видео (None — длительность неизвестна)."""
        if self.duration > 0:
            # Полтора кадра отступа: последний кадр ffmpeg отдаёт не всегда
            return max(self.FIRST_SEEK, self.duration - 1.5 * self.frame_duration())
        if self.track_end > 0:
            return self.track_end
        return None

    def step(self, role, direction, frames=1):
        """Перематывает кадр роли на ``frames`` кадров.

        Возвращает True, если время изменилось (False — упёрлись в край).
        """
        if self.video is None:
            return False
        new_time = self._next_time(role, direction, frames)
        if new_time is None:
            return False
        if role == self.END:
            self.time_end = new_time
        else:
            self.time_start = new_time

        # Время уже сдвинуто; кадр попросим одним запросом на всю серию шагов —
        # по последней позиции (см. _launch_scroll)
        self._scroll_pending = True
        self._scroll_target = (role, new_time)
        if self._scroll_worker is None:
            # Небольшая пауза: быстрые щелчки успевают слипнуться в один ffmpeg
            self._scroll_timer.start()
        return True

    def _next_time(self, role, direction, frames=1):
        """Время после перемотки на frames кадров; None, если упёрлись в край."""
        current = self.current_time(role)
        step = self.frame_duration() * max(1, int(frames or 1))
        limit = self.end_limit()
        if direction > 0:
            new_time = min(current + step, limit if limit is not None else self.DEFAULT_DURATION)
        else:
            new_time = max(current - step, self.FIRST_SEEK)
        if abs(new_time - current) < 1e-6:
            return None
        return new_time

    # ---------- воркеры ----------

    def _launch_scroll(self):
        """Запускает извлечение последнего запрошенного кадра, если оно нужно.

        Пока предыдущий кадр ещё извлекается, новый ffmpeg не стартует:
        цель просто запоминается, и по завершении берётся самый свежий кадр.
        """
        if not self._scroll_pending or self.video is None:
            return
        if self._scroll_worker is not None:
            return  # кадр ещё извлекается — дождёмся его
        role, time_value = self._scroll_target
        self._scroll_pending = False
        self._scroll_gen += 1
        worker = ScrollWorker(
            self._scroll_gen, self.video, time_value, role,
            self.frame_label(time_value),
        )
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
            # Пока шёл кадр, колесо могли крутить дальше — берём свежую цель
            self._launch_scroll()

    # ---------- результаты ----------

    def _on_frames_ready(self, gen, start_pix, end_pix, duration, seek_end):
        if gen != self._frame_gen:
            return  # устаревший результат
        probed, fps = FfmpegProbe.info(self.video) if self.video else (duration, None)
        self.duration = probed or duration or 0.0
        self.fps = fps or self.DEFAULT_FPS
        limit = self.end_limit()
        self.time_start = self.FIRST_SEEK
        if self.start_fraction > 0:
            # Кадр начала показан из середины ролика — подпись «кадр N/M»
            # должна совпадать с картинкой
            start = self.time_at_fraction(self.start_fraction)
            self.time_start = min(max(self.FIRST_SEEK, start), limit or start)
        self.time_end = seek_end if limit is None else min(seek_end, limit)
        self.frames_ready.emit(start_pix, end_pix, self.duration, self.time_end)

    def _on_scroll_frame(self, gen, pixmap, role, time_text, seek):
        if gen != self._scroll_gen:
            return  # устаревший результат
        self.frame_ready.emit(role, pixmap, time_text, seek)

    def shutdown(self):
        """Останавливает все фоновые потоки (вызывать при выходе из приложения)."""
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
