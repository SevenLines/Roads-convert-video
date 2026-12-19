import unittest
from unittest.mock import patch

from utils.video_ffmpeg import FfmpegProbe


class FfmpegProbeTests(unittest.TestCase):
    def setUp(self):
        FfmpegProbe._DURATION_CACHE.clear()
        FfmpegProbe._VIDEO_INFO_CACHE.clear()

    def test_rate_supports_fraction_decimal_and_invalid_values(self):
        self.assertAlmostEqual(FfmpegProbe.rate("30000/1001"), 29.97002997)
        self.assertEqual(FfmpegProbe.rate("25"), 25.0)
        self.assertIsNone(FfmpegProbe.rate("0/0"))
        self.assertIsNone(FfmpegProbe.rate("bad"))

    def test_frame_command_has_seek_and_output(self):
        command = FfmpegProbe.frame_command("input.dav", 1.25, "frame.jpg")
        self.assertIn("1.250", command)
        self.assertEqual(command[-1], "frame.jpg")

    @patch("utils.video_ffmpeg.subprocess.run")
    def test_duration_is_cached(self, run):
        run.return_value.returncode = 0
        run.return_value.stdout = "12.5\n"
        self.assertEqual(FfmpegProbe.duration("movie.avi"), 12.5)
        self.assertEqual(FfmpegProbe.duration("movie.avi"), 12.5)
        run.assert_called_once()


if __name__ == "__main__":
    unittest.main()
