"""Прямое чтение MJPEG-кадров из .dav и .avi без ffmpeg.

* ``.dav`` — сырой поток JPEG-кадров (SOI ``FF D8`` … EOI ``FF D9`` подряд);
* ``.avi`` — те же JPEG-кадры в RIFF-контейнере, видеопоток ``MJPG``.

Файл разбирается один раз в индекс ``(смещение, размер)`` кадров, кадр по
времени читается с диска и декодируется средствами Qt (``QImage``/``QPixmap``).
Для нестандартных файлов (другой кодек AVI, повреждённый контейнер) прямой
читатель возвращает ``None`` — кадры извлекает запасной путь через ffmpeg.
"""

import mmap
import struct
import threading
from pathlib import Path

from PySide6.QtGui import QImage, QPixmap

from utils.video_ffmpeg import FfmpegProbe

JPEG_SOI = b"\xff\xd8"
JPEG_EOI = b"\xff\xd9"
RIFF_MAGIC = b"RIFF"
AVI_MAGIC = b"AVI "
AVIX_MAGIC = b"AVIX"
AVI_DEFAULT_FPS = 25.0
MJPEG_CODECS = {b"MJPG", b"MJPA", b"MJPEG", b"JPEG", b"DMB1"}


class DavFrameIndex:
    """Индекс JPEG-кадров в сыром MJPEG-файле (.dav)."""

    @classmethod
    def scan(cls, path):
        """Возвращает список кадров (offset, size) или None, если кадров нет."""
        try:
            with open(path, "rb") as handle:
                size = handle.seek(0, 2)
                if size <= 0:
                    return None
                with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
                    return cls._scan(data)
        except (OSError, ValueError):
            return None

    @classmethod
    def _scan(cls, data):
        frames = []
        size = len(data)
        pos = 0
        while pos < size:
            start = data.find(JPEG_SOI, pos)
            if start < 0:
                break
            end = cls._jpeg_end(data, start, size)
            if end < 0:
                # Битый кадр: пробуем найти следующий SOI после его начала
                pos = start + 2
                continue
            frames.append((start, end - start))
            pos = end
        return frames or None

    @staticmethod
    def _jpeg_end(data, start, limit):
        """Находит конец JPEG-кадра, пропуская сегменты по их длине.

        Так EOI внутри встроенной миниатюры APP1 не принимается за конец
        кадра, а после SOS (сжатые данные) поиск идёт по маркеру EOI.
        """
        pos = start + 2
        while pos + 1 < limit:
            if data[pos] != 0xFF:
                nxt = data.find(b"\xff", pos + 1)
                if nxt < 0:
                    return -1
                pos = nxt
                continue
            marker = data[pos + 1]
            if marker == 0xFF:
                pos += 1
                continue
            if marker == 0xD9:
                return pos + 2
            if marker == 0xDA:
                if pos + 3 >= limit:
                    return -1
                length = (data[pos + 2] << 8) | data[pos + 3]
                if length < 2:
                    return -1
                end = data.find(JPEG_EOI, pos + 2 + length)
                return -1 if end < 0 else end + 2
            if marker == 0x01 or 0xD0 <= marker <= 0xD7:
                pos += 2
                continue
            if pos + 3 >= limit:
                return -1
            length = (data[pos + 2] << 8) | data[pos + 3]
            if length < 2:
                return -1
            pos += 2 + length
        return -1


class AviFrameIndex:
    """Разбор AVI-контейнера (RIFF): кадры MJPEG-потока и частота кадров."""

    VIDEO_TYPE = b"vids"
    FRAME_SUFFIXES = (b"dc", b"db")
    VIDEO_STREAM = b"00"

    @classmethod
    def parse(cls, path):
        """Возвращает (frames, fps) для MJPEG-видео или None."""
        try:
            with open(path, "rb") as handle:
                if handle.seek(0, 2) < 12:
                    return None
                with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
                    return cls._parse(data)
        except (OSError, ValueError):
            return None

    @classmethod
    def _parse(cls, data):
        size = len(data)
        state = {
            "frames": [], "handler": None, "codec": None, "scale": None,
            "rate": None, "microsec": None, "length": None, "opendml": False,
        }
        pos = 0
        first = True
        while pos + 12 <= size:
            head = data[pos:pos + 12]
            if head[:4] != RIFF_MAGIC or head[8:12] not in (AVI_MAGIC, AVIX_MAGIC):
                break
            if first and head[8:12] != AVI_MAGIC:
                return None
            riff_end = pos + struct.unpack_from("<I", head, 4)[0] + 8
            limit = min(size, riff_end) if riff_end > pos + 12 else size
            cls._walk(data, pos + 12, limit, state, False)
            pos = (limit + 1) & ~1
            state["opendml"] = not first
            first = False
        if first:
            return None
        codec = state["codec"] or state["handler"]
        if not codec or codec.upper() not in MJPEG_CODECS:
            return None
        frames = state["frames"]
        if not frames or data[frames[0][0]:frames[0][0] + 2] != JPEG_SOI:
            return None
        return frames, cls._fps(state, len(frames))

    @staticmethod
    def _fps(state, count):
        """Частота кадров с поправкой на расхождение заголовка и кадров.

        MJPEG, скопированный ffmpeg в AVI без перекодирования, получает в
        заголовке завышенные dwRate/dwLength (например, 600 кадр/с и 2400
        кадров при 100 реальных). Длительность из заголовка при этом верна,
        поэтому частоту считаем по фактическому числу кадров.
        """
        rate, scale = state["rate"], state["scale"]
        if rate and scale:
            fps = rate / scale
        elif state["microsec"]:
            fps = 1_000_000.0 / state["microsec"]
        else:
            return AVI_DEFAULT_FPS
        if fps <= 0:
            return AVI_DEFAULT_FPS
        length = state["length"] or 0
        if count and length and count != length and not state.get("opendml"):
            fps = count * fps / length
        return fps

    @classmethod
    def _walk(cls, data, start, end, state, in_movi, stream=None):
        pos = start
        while pos + 8 <= end:
            fourcc = data[pos:pos + 4]
            size = struct.unpack_from("<I", data, pos + 4)[0]
            data_start = pos + 8
            data_end = min(data_start + size, end)
            if fourcc == b"LIST" and data_start + 4 <= end:
                list_type = data[data_start:data_start + 4]
                if list_type == b"strl":
                    sub_stream = {}
                    cls._walk(data, data_start + 4, data_end, state, in_movi, sub_stream)
                    cls._commit_stream(state, sub_stream)
                else:
                    cls._walk(data, data_start + 4, data_end, state,
                              in_movi or list_type == b"movi", stream)
            elif fourcc == b"avih" and data_end - data_start >= 4:
                state["microsec"] = struct.unpack_from("<I", data, data_start)[0]
            elif fourcc == b"dmlh":
                state["opendml"] = True
            elif fourcc == b"strh" and data_end - data_start >= 28 and stream is not None:
                if data[data_start:data_start + 4] == cls.VIDEO_TYPE:
                    stream["video"] = True
                    stream["handler"] = data[data_start + 4:data_start + 8]
                    stream["scale"] = struct.unpack_from("<I", data, data_start + 20)[0]
                    stream["rate"] = struct.unpack_from("<I", data, data_start + 24)[0]
                    if data_end - data_start >= 36:
                        stream["length"] = struct.unpack_from("<I", data, data_start + 32)[0]
            elif fourcc == b"strf" and data_end - data_start >= 20:
                if stream is not None and stream.get("video") and "codec" not in stream:
                    stream["codec"] = data[data_start + 16:data_start + 20]
            elif in_movi and cls._is_frame(fourcc) and data_end > data_start:
                state["frames"].append((data_start, data_end - data_start))
            pos = data_start + size + (size & 1)

    @classmethod
    def _is_frame(cls, fourcc):
        return (len(fourcc) == 4 and fourcc[:2] == cls.VIDEO_STREAM
                and fourcc[2:] in cls.FRAME_SUFFIXES)

    @staticmethod
    def _commit_stream(state, stream):
        if not stream.get("video") or state["handler"] is not None:
            return
        state["handler"] = stream.get("handler")
        state["scale"] = stream.get("scale")
        state["rate"] = stream.get("rate")
        state["length"] = stream.get("length")
        state["codec"] = stream.get("codec")


class DirectVideo:
    """Прямой доступ к кадрам MJPEG-видео (.dav/.avi) через индекс кадров."""

    DEFAULT_FPS = 25.0
    CACHE_LIMIT = 8

    _CACHE = {}
    _LOCK = threading.Lock()

    def __init__(self, path, frames, fps):
        self.path = Path(path)
        self.frames = tuple(frames)
        self.fps = fps if fps and fps > 0 else self.DEFAULT_FPS
        self.duration = len(self.frames) / self.fps if self.frames else 0.0

    @property
    def frame_count(self):
        return len(self.frames)

    def available(self):
        return self.frame_count > 0

    @classmethod
    def open(cls, video_path):
        """Возвращает прямой читатель файла или None, если формат не MJPEG."""
        path = Path(video_path)
        try:
            stat = path.stat()
        except OSError:
            return None
        key = str(path)
        signature = (stat.st_mtime_ns, stat.st_size)
        with cls._LOCK:
            cached = cls._CACHE.get(key)
            if cached is not None and cached[0] == signature:
                return cached[1]
        video = cls._build(path)
        if video is None:
            return None
        with cls._LOCK:
            if len(cls._CACHE) >= cls.CACHE_LIMIT:
                cls._CACHE.pop(next(iter(cls._CACHE)))
            cls._CACHE[key] = (signature, video)
        return video

    @classmethod
    def clear_cache(cls):
        with cls._LOCK:
            cls._CACHE.clear()

    @classmethod
    def _build(cls, path):
        try:
            with open(path, "rb") as handle:
                head = handle.read(12)
        except OSError:
            return None
        if len(head) >= 12 and head[:4] == RIFF_MAGIC and head[8:12] == AVI_MAGIC:
            parsed = AviFrameIndex.parse(path)
            if parsed is None:
                return None
            frames, fps = parsed
            return cls(path, frames, fps)
        if path.suffix.lower() == ".dav":
            frames = DavFrameIndex.scan(path)
            if not frames:
                return None
            return cls(path, frames, cls.DEFAULT_FPS)
        return None

    def index_at(self, seek):
        """Номер кадра (0…N−1) для времени в секундах."""
        total = self.frame_count
        if not total:
            return None
        try:
            value = float(seek or 0.0)
        except (TypeError, ValueError):
            value = 0.0
        index = int(round(value * self.fps))
        return max(0, min(total - 1, index))

    def frame_bytes(self, index):
        offset, size = self.frames[index]
        try:
            with open(self.path, "rb") as handle:
                handle.seek(offset)
                return handle.read(size)
        except OSError:
            return None

    def frame_image(self, index):
        data = self.frame_bytes(index)
        if not data:
            return None
        image = QImage.fromData(data, "JPEG")
        return None if image.isNull() else image

    def frame_pixmap(self, seek):
        index = self.index_at(seek)
        if index is None:
            return None
        image = self.frame_image(index)
        if image is None:
            return None
        return QPixmap.fromImage(image)


class VideoSource:
    """Источник кадров видео: прямое чтение MJPEG, ffmpeg — запасной путь."""

    def __init__(self, video_path, fallback=None):
        self.video_path = str(video_path)
        self.direct = DirectVideo.open(self.video_path)
        self._fallback = fallback

    @classmethod
    def info_for(cls, video_path):
        """Длительность и fps: из индекса кадров, иначе через ffprobe."""
        direct = DirectVideo.open(video_path)
        if direct is not None:
            return direct.duration, direct.fps
        return FfmpegProbe.info(str(video_path))

    def info(self):
        if self.direct is not None:
            return self.direct.duration, self.direct.fps
        return FfmpegProbe.info(self.video_path)

    def frame(self, seek):
        """Возвращает QPixmap кадра на заданном времени или None."""
        if self.direct is not None:
            pixmap = self.direct.frame_pixmap(seek)
            if pixmap is not None:
                return pixmap
        if self._fallback is not None:
            return self._fallback(seek)
        return None
