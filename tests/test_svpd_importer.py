import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from utils.svpd_importer import SVPDImporter
from utils.svpd_service import IMPORT_COLUMNS, IMPORT_MAX_KEYS, IMPORT_ORDER, IMPORT_STEPS, BATCH_ROWS, SVPDService, _Cancelled


class SVPDImporterTests(unittest.TestCase):
    def make_importer(self, service):
        return SVPDImporter(service, IMPORT_ORDER, IMPORT_COLUMNS, IMPORT_MAX_KEYS, BATCH_ROWS, IMPORT_STEPS)

    def test_import_rolls_back_and_closes_connections_on_failure(self):
        service = SVPDService(Mock())
        access, raw = Mock(), Mock()
        service.engine.raw_connection.return_value = raw
        raw.cursor.side_effect = RuntimeError("insert failed")
        with patch("utils.svpd_importer.pyodbc.connect", return_value=access):
            with self.assertRaisesRegex(RuntimeError, "insert failed"):
                self.make_importer(service).import_file(Path("sample.svpd"), "road")
        raw.rollback.assert_called_once()
        raw.close.assert_called_once()
        access.close.assert_called_once()

    def test_cancellation_rolls_back_current_import(self):
        service = SVPDService(Mock())
        importer = self.make_importer(service)
        access, raw = Mock(), Mock()
        service.engine.raw_connection.return_value = raw
        cursor = raw.cursor.return_value
        cursor.execute.return_value.fetchall.return_value = [("Road", "ID_Road")]
        cursor.fetchval.return_value = 1
        service._cancel = True
        with patch("utils.svpd_importer.pyodbc.connect", return_value=access), \
             patch.object(importer, "_max_ids", return_value={"Road": 1}):
            with self.assertRaises(_Cancelled):
                importer.import_file(Path("sample.svpd"), "road")
        raw.rollback.assert_called_once()
        raw.close.assert_called_once()
        access.close.assert_called_once()

    def test_copy_table_checks_cancel_and_closes_file_cursor(self):
        service = SVPDService(Mock())
        importer = self.make_importer(service)
        source, target = Mock(), Mock()
        service._cancel = True
        with self.assertRaises(_Cancelled):
            importer._copy_table(source, target, "Road", {},
                                 [("Name", "Name", "", "")], {"name": "Name"})
        source.cursor.return_value.close.assert_called_once()
        target.executemany.assert_not_called()

    def test_id_offsets_and_converters_are_applied_to_rows(self):
        service = SVPDService(Mock())
        importer = self.make_importer(service)
        source, target = Mock(), Mock()
        source_cursor = source.cursor.return_value
        source_cursor.fetchmany.side_effect = [[(4, b"data")], []]
        count = importer._copy_table(
            source, target, "Unit", {"Unit": 20},
            [("ID_Unit", "ID_Unit", "Unit", 0), ("Data", "Data", "", None)],
            {"id_unit": "ID_Unit", "data": "Data"},
        )
        self.assertEqual(count, 1)
        target.executemany.assert_called_once()
        self.assertEqual(target.executemany.call_args.args[1], [(24, b"data")])


if __name__ == "__main__":
    unittest.main()
