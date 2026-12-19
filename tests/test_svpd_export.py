import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from utils.svpd_exporter import SVPDExporter
from utils.svpd_service import SVPDService, SourceSpec, _Cancelled


class SVPDExportTests(unittest.TestCase):
    def make_exporter(self, service, sources=()):
        return SVPDExporter(service, sources, Path("template.mdb"), 200, "", _Cancelled)

    @patch("utils.svpd_exporter.pyodbc.connect")
    @patch("utils.svpd_exporter.shutil.copyfile")
    def test_export_commits_and_returns_report(self, copyfile, connect):
        service = SVPDService(Mock())
        source = Mock()
        service.engine.connect.return_value = Mock(__enter__=Mock(return_value=source), __exit__=Mock(return_value=False))
        service._check_cancel = Mock()
        exporter = self.make_exporter(service, [SourceSpec("Road", "SELECT 1")])
        report = Mock(rows=1, name="Road")
        exporter._copy_table = Mock(return_value=report)
        with patch("utils.svpd_exporter.SVPDMetadata.read", return_value={}), \
             patch("utils.svpd_exporter.SVPDMetadata.road_name", return_value="Road"), \
             patch.object(Path, "is_file", return_value=True), \
             patch.object(Path, "exists", return_value=False), \
             patch.object(Path, "stat", return_value=Mock(st_size=123)):
            result = exporter.export(7, "out.svpd")
        copyfile.assert_called_once()
        connect.return_value.commit.assert_called_once()
        self.assertEqual(result.total_rows, 1)
        connect.return_value.close.assert_called_once()

    @patch("utils.svpd_exporter.pyodbc.connect")
    @patch("utils.svpd_exporter.shutil.copyfile")
    def test_export_cancellation_rolls_back_and_reports_cancelled(self, copyfile, connect):
        service = SVPDService(Mock())
        service.engine.connect.return_value = Mock(__enter__=Mock(return_value=Mock()), __exit__=Mock(return_value=False))
        service._check_cancel = Mock(side_effect=_Cancelled())
        exporter = self.make_exporter(service, [SourceSpec("Road", "SELECT 1")])
        with patch("utils.svpd_exporter.SVPDMetadata.read", return_value={}), \
             patch.object(Path, "is_file", return_value=True), \
             patch.object(Path, "exists", return_value=False), \
             patch.object(Path, "stat", return_value=Mock(st_size=123)):
            result = exporter.export(7, "out.svpd")
        self.assertTrue(result.cancelled)
        connect.return_value.rollback.assert_called_once()
        connect.return_value.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
