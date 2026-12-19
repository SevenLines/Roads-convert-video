import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from utils.video_workers import ConversionCancelled, FrameProcess, VideoConverter


class FrameProcessTests(unittest.TestCase):
    def test_extract_succeeds_only_when_frame_file_created(self):
        with tempfile.TemporaryDirectory() as temp:
            out_path = Path(temp) / "frame.jpg"
            proc = Mock(returncode=0)
            with patch("utils.video_workers.subprocess.Popen", return_value=proc):
                self.assertFalse(FrameProcess().extract("input.dav", 1.0, out_path))
                out_path.write_bytes(b"jpeg")
                self.assertTrue(FrameProcess().extract("input.dav", 1.0, out_path))

    def test_extract_returns_false_on_nonzero_exit(self):
        with tempfile.TemporaryDirectory() as temp:
            out_path = Path(temp) / "frame.jpg"
            out_path.write_bytes(b"jpeg")
            proc = Mock(returncode=1)
            with patch("utils.video_workers.subprocess.Popen", return_value=proc):
                self.assertFalse(FrameProcess().extract("input.dav", 1.0, out_path))


class VideoConverterTests(unittest.TestCase):
    def test_cancel_before_run_raises_without_touching_files(self):
        with tempfile.TemporaryDirectory() as temp:
            converter = VideoConverter([("road", "part", temp)], temp)
            converter.cancel()
            with self.assertRaises(ConversionCancelled):
                converter.run(Mock())

    @patch("utils.video_workers.shutil.copy2")
    def test_file_conversion_copies_camera_files_converts_and_removes_dav(self, copy2):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "source"
            dest = Path(temp) / "dest"
            source.mkdir()
            dest.mkdir()
            (source / "Cam2.dav").write_bytes(b"video")
            (source / "Cam2.smi").write_text("meta", encoding="utf-8")
            converter = VideoConverter([("R1", "A", source)], dest)
            converter.camera_for = Mock(return_value="Cam2")
            converter._convert_to_avi = Mock(side_effect=lambda dav, avi: Path(avi).write_bytes(b"avi"))
            progress = Mock()

            errors = converter.run(progress)

            self.assertEqual(errors, [])
            self.assertEqual(copy2.call_count, 2)
            converter._convert_to_avi.assert_called_once_with(dest / "R1_A.dav", dest / "R1_A.avi")
            self.assertFalse((dest / "R1_A.dav").exists())
            self.assertTrue((dest / "R1_A.avi").is_file())
            self.assertEqual(progress.call_args_list[-1].args, (4, 4, "Готово: R1_A.avi"))

    def test_copy_failure_is_reported_and_does_not_stop_batch(self):
        with tempfile.TemporaryDirectory() as temp:
            converter = VideoConverter([("R1", "A", temp)], temp)
            converter.camera_for = Mock(return_value="Cam2")
            with patch("utils.video_workers.shutil.copy2", side_effect=OSError("disk full")):
                progress = Mock()
                errors = converter.run(progress)
            self.assertEqual(errors, ["R1_A: disk full"])
            self.assertEqual(progress.call_args.args, (4, 4, "Ошибка: R1_A"))


if __name__ == "__main__":
    unittest.main()
