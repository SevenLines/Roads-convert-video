"""Проверка прямого чтения MJPEG-кадров .dav/.avi и запасного пути ffmpeg."""

import base64
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from utils.video_reader import AviFrameIndex, DavFrameIndex, DirectVideo, VideoSource

TINY_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0a"
    "HBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAABAAAAAAAA"
    "AAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AVN//2Q=="
)


def _chunk(fourcc, data):
    pad = b"\x00" if len(data) % 2 else b""
    return fourcc + struct.pack("<I", len(data)) + data + pad


def _list(list_type, payload):
    return _chunk(b"LIST", list_type + payload)


def _build_avi(frames, codec=b"MJPG", scale=1, rate=25, declared=None):
    declared = len(frames) if declared is None else declared
    avih = struct.pack("<IIIIIIIIII", 40000, 0, 0, 0, declared, 0, 1, 0, 1, 1)
    avih += b"\x00" * 16
    strh = (b"vids" + codec + struct.pack("<I", 0) + struct.pack("<HH", 0, 0)
            + struct.pack("<IIIIIIII", 0, scale, rate, 0, declared, 0, 0, 0)
            + b"\x00" * 16)
    strf = struct.pack("<IiiHH", 40, 1, 1, 1, 24) + codec + struct.pack("<IiiII", 0, 0, 0, 0, 0)
    hdrl = _list(b"hdrl", _chunk(b"avih", avih) + _list(b"strl", _chunk(b"strh", strh) + _chunk(b"strf", strf)))
    movi = _list(b"movi", b"".join(_chunk(b"00dc", frame) for frame in frames))
    body = b"AVI " + hdrl + movi
    return b"RIFF" + struct.pack("<I", len(body)) + body


class VideoReaderTest(unittest.TestCase):
    def setUp(self):
        DirectVideo.clear_cache()

    def tearDown(self):
        DirectVideo.clear_cache()

    def test_dav_scans_all_jpeg_frames(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Cam2.dav"
            path.write_bytes(TINY_JPEG + b"junk" + TINY_JPEG + b"\x00" * 4)
            frames = DavFrameIndex.scan(path)
            self.assertEqual(frames, [
                (0, len(TINY_JPEG)),
                (len(TINY_JPEG) + 4, len(TINY_JPEG)),
            ])

    def test_jpeg_end_skips_eoi_inside_segment(self):
        # APP1 с вложенным EOI не должен обрывать кадр раньше времени
        app_data = b"\xff\xd9thumbnail"
        app = b"\xff\xe1" + struct.pack(">H", len(app_data) + 2) + app_data
        sos = b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00"
        frame = b"\xff\xd8" + app + sos + b"\x12\x34\xff\x00\x56\xff\xd9"
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Cam2.dav"
            path.write_bytes(frame + frame)
            self.assertEqual(DavFrameIndex.scan(path), [(0, len(frame)), (len(frame), len(frame))])

    def test_direct_video_reads_dav_frame_by_time(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Cam2.dav"
            path.write_bytes(TINY_JPEG * 3)
            video = DirectVideo.open(path)
            self.assertIsNotNone(video)
            self.assertEqual(video.frame_count, 3)
            self.assertEqual(video.fps, 25.0)
            self.assertAlmostEqual(video.duration, 3 / 25.0)
            self.assertEqual(video.index_at(0.0), 0)
            self.assertEqual(video.index_at(0.05), 1)
            self.assertEqual(video.index_at(100.0), 2)
            image = video.frame_image(1)
            self.assertIsNotNone(image)
            self.assertEqual((image.width(), image.height()), (1, 1))

    def test_avi_parses_mjpeg_frames_and_rate(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Cam2.avi"
            path.write_bytes(_build_avi([TINY_JPEG] * 4, scale=1, rate=30))
            parsed = AviFrameIndex.parse(path)
            self.assertIsNotNone(parsed)
            frames, fps = parsed
            self.assertEqual(len(frames), 4)
            self.assertAlmostEqual(fps, 30.0)
            video = DirectVideo.open(path)
            self.assertEqual(video.frame_count, 4)
            self.assertAlmostEqual(video.fps, 30.0)
            self.assertEqual(video.frame_image(0).width(), 1)

    def test_avi_header_rate_is_reconciled_with_real_frames(self):
        # ffmpeg при копировании MJPEG в AVI пишет завышенные dwRate/dwLength:
        # 600 кадр/с и 96 кадров при 4 реальных — частота должна стать 25.
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Cam2.avi"
            path.write_bytes(_build_avi([TINY_JPEG] * 4, scale=1, rate=600, declared=96))
            parsed = AviFrameIndex.parse(path)
            self.assertIsNotNone(parsed)
            frames, fps = parsed
            self.assertEqual(len(frames), 4)
            self.assertAlmostEqual(fps, 25.0)
            video = DirectVideo.open(path)
            self.assertAlmostEqual(video.duration, 0.16)

    def test_avi_reads_opendml_continuation_segment(self):
        frames = [TINY_JPEG] * 4
        first = _build_avi(frames[:2])
        # OpenDML: продолжение кадров в отдельном сегменте RIFF AVIX
        extra_movi = _list(b"movi", b"".join(_chunk(b"00dc", frame) for frame in frames[2:]))
        body = b"AVIX" + extra_movi
        continuation = b"RIFF" + struct.pack("<I", len(body)) + body
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Cam2.avi"
            path.write_bytes(first + continuation)
            parsed = AviFrameIndex.parse(path)
            self.assertIsNotNone(parsed)
            frames_index, fps = parsed
            self.assertEqual(len(frames_index), 4)
            # dwLength первого сегмента не пересчитывает частоту OpenDML-файла
            self.assertAlmostEqual(fps, 25.0)

    def test_avi_with_other_codec_falls_back_to_none(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Cam2.avi"
            path.write_bytes(_build_avi([TINY_JPEG] * 2, codec=b"XVID"))
            self.assertIsNone(AviFrameIndex.parse(path))
            self.assertIsNone(DirectVideo.open(path))

    def test_non_video_file_is_not_opened_directly(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Cam2.dav"
            path.write_bytes(b"not a video")
            self.assertIsNone(DirectVideo.open(path))
            self.assertIsNone(DirectVideo.open(Path(temp) / "missing.dav"))

    def test_direct_index_is_cached_by_file_signature(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Cam2.dav"
            path.write_bytes(TINY_JPEG * 2)
            first = DirectVideo.open(path)
            second = DirectVideo.open(path)
            self.assertIs(first, second)

    def test_info_for_uses_direct_reader_without_ffprobe(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Cam2.dav"
            path.write_bytes(TINY_JPEG * 5)
            with patch("utils.video_reader.FfmpegProbe.info") as probe:
                self.assertEqual(VideoSource.info_for(path), (5 / 25.0, 25.0))
            probe.assert_not_called()

    def test_info_for_falls_back_to_ffprobe(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Cam2.avi"
            path.write_bytes(_build_avi([TINY_JPEG], codec=b"XVID"))
            with patch("utils.video_reader.FfmpegProbe.info", return_value=(7.5, 12.0)) as probe:
                self.assertEqual(VideoSource.info_for(path), (7.5, 12.0))
            probe.assert_called_once_with(str(path))

    def test_frame_prefers_direct_and_falls_back_when_no_frame(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Cam2.dav"
            path.write_bytes(TINY_JPEG)
            fallback = Mock(return_value="pixmap")
            source = VideoSource(path, fallback)
            source.direct = Mock()
            source.direct.frame_pixmap.return_value = "direct"
            self.assertEqual(source.frame(1.0), "direct")
            fallback.assert_not_called()
            source.direct.frame_pixmap.return_value = None
            self.assertEqual(source.frame(1.0), "pixmap")
            fallback.assert_called_once_with(1.0)

    def test_source_without_direct_uses_fallback(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Cam2.avi"
            path.write_bytes(_build_avi([TINY_JPEG], codec=b"XVID"))
            fallback = Mock(return_value="pixmap")
            source = VideoSource(path, fallback)
            self.assertIsNone(source.direct)
            self.assertEqual(source.frame(0.5), "pixmap")
            fallback.assert_called_once_with(0.5)


if __name__ == "__main__":
    unittest.main()
