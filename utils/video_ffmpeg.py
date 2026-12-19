"""Вызовы ffprobe и построение команд ffmpeg для видео."""

import shutil
import subprocess
from pathlib import Path


class FfmpegProbe:
    """Запросы к ffmpeg/ffprobe с кэшированием метаданных видео."""

    FFMPEG = "ffmpeg"
    FFPROBE = "ffprobe"
    PROBE_TIMEOUT = 10
    COUNT_TIMEOUT = 120

    _DURATION_CACHE = {}
    _VIDEO_INFO_CACHE = {}

    @classmethod
    def available(cls):
        """Проверяет наличие ffmpeg в PATH."""
        return shutil.which(cls.FFMPEG) is not None

    @classmethod
    def duration(cls, video_path):
        """Возвращает длительность видео через ffprobe или None."""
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
        """Разбирает частоту кадров, например 25/1 или 30000/1001."""
        try:
            if "/" in value:
                num, _, den = value.partition("/")
                num, den = float(num), float(den)
                if num <= 0 or den <= 0:
                    return None
                return num / den
            rate = float(value)
            return rate if rate > 0 else None
        except (ValueError, ZeroDivisionError, TypeError):
            return None

    @classmethod
    def info(cls, video_path):
        """Возвращает кортеж (длительность, частота кадров)."""
        key = str(video_path)
        if key in cls._VIDEO_INFO_CACHE:
            return cls._VIDEO_INFO_CACHE[key]
        duration = fps = None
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
                    if name.strip() == "r_frame_rate":
                        fps = cls.rate(value.strip())
                    elif name.strip() == "duration":
                        try:
                            duration = float(value.strip())
                        except ValueError:
                            duration = None
        except (subprocess.SubprocessError, OSError):
            duration, fps = None, None
        if not duration or duration <= 0:
            frames = cls.count_frames(key)
            if frames and fps:
                duration = frames / fps
        if not duration or duration <= 0:
            duration = cls.duration(key)
        result = (duration if duration and duration > 0 else None, fps)
        cls._VIDEO_INFO_CACHE[key] = result
        return result

    @classmethod
    def count_frames(cls, video_path):
        """Возвращает число видеокадров через подсчет пакетов ffprobe."""
        try:
            res = subprocess.run(
                [cls.FFPROBE, "-v", "error", "-select_streams", "v:0", "-count_packets",
                 "-show_entries", "stream=nb_read_packets",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(video_path)],
                capture_output=True, text=True, timeout=cls.COUNT_TIMEOUT,
            )
        except (subprocess.SubprocessError, OSError):
            return None
        if res.returncode != 0 or not res.stdout.strip():
            return None
        try:
            frames = int(res.stdout.strip().splitlines()[0])
        except ValueError:
            return None
        return frames if frames > 0 else None

    @classmethod
    def frame_command(cls, video_path, seek, out_path):
        """Строит команду ffmpeg для извлечения одного кадра."""
        command = [cls.FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
        # .dav — сырой MJPEG (jpeg_pipe): без явного формата -ss не перематывает
        if Path(str(video_path)).suffix.lower() == ".dav":
            command += ["-f", "mjpeg"]
        command += ["-ss", f"{seek:.3f}", "-i", str(video_path),
                    "-vframes", "1", "-q:v", "2", str(out_path)]
        return command
