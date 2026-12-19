import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from utils.svpd_importer import SVPDImporter
from utils.svpd_operations import SVPDImportOperations
from utils.svpd_service import IMPORT_COLUMNS, IMPORT_MAX_KEYS, IMPORT_ORDER, IMPORT_STEPS, BATCH_ROWS, SVPDService, _Cancelled


class SVPDTransactionTests(unittest.TestCase):
    def test_direct_import_rolls_back_and_closes_both_connections_on_failure(self):
        service = SVPDService(Mock())
        importer = SVPDImporter(service, IMPORT_ORDER, IMPORT_COLUMNS, IMPORT_MAX_KEYS, BATCH_ROWS, IMPORT_STEPS)
        access, raw = Mock(), Mock()
        service.engine.raw_connection.return_value = raw
        raw.cursor.side_effect = RuntimeError("insert failed")
        with patch("utils.svpd_importer.pyodbc.connect", return_value=access):
            with self.assertRaisesRegex(RuntimeError, "insert failed"):
                importer.import_file(Path("sample.svpd"), "road")
        raw.rollback.assert_called_once()
        raw.close.assert_called_once()
        access.close.assert_called_once()

    def test_server_import_rolls_back_and_closes_connection(self):
        service = SVPDService(Mock())
        raw = Mock()
        service.engine.raw_connection.return_value = raw
        raw.cursor.return_value.execute.side_effect = RuntimeError("procedure failed")
        with self.assertRaisesRegex(RuntimeError, "procedure failed"):
            service._run_server_import(Path("sample.svpd"), "road")
        raw.rollback.assert_called_once()
        raw.close.assert_called_once()

    def test_copy_from_file_checks_cancellation_and_closes_cursor(self):
        service = SVPDService(Mock())
        importer = SVPDImporter(service, IMPORT_ORDER, IMPORT_COLUMNS, IMPORT_MAX_KEYS, BATCH_ROWS, IMPORT_STEPS)
        source, target = Mock(), Mock()
        service._cancel = True
        with self.assertRaises(_Cancelled):
            importer._copy_table(source, target, "Road", {}, [("Name", "Name", "", "")], {"name": "Name"})
        source.cursor.return_value.close.assert_called_once()
        target.executemany.assert_not_called()

    def test_import_provider_fallback_uses_direct_import(self):
        service = SVPDService(Mock())
        service.reset = Mock()
        service._run_server_import = Mock(side_effect=RuntimeError("7302 provider unavailable"))
        service._provider_unavailable = Mock(return_value=True)
        operations = SVPDImportOperations(service)
        operations.run_client_import = Mock(return_value=([15], ["direct warning"]))
        file_tables = {name: 0 for name in ("Road", "Way", "High")}
        with patch("utils.svpd_operations.inspect_svpd_file", return_value=(file_tables, [])), \
             patch("utils.svpd_operations.IMPORT_REQUIRED_TABLES", ("Road", "Way", "High")), \
             patch("utils.svpd_service.IMPORT_MAX_PATH", 10000), \
             patch.object(Path, "is_file", return_value=True):
            result = operations.import_file(Path("sample.svpd"))
        self.assertTrue(result.direct)
        self.assertEqual(result.road_ids, [15])
        self.assertIn("direct warning", result.warnings)
        operations.run_client_import.assert_called_once()


if __name__ == "__main__":
    unittest.main()
