import unittest
from unittest.mock import Mock

from utils.svpd_metadata import SVPDMetadata
from utils.svpd_service import SourceSpec, TableReport


class SVPDMetadataTests(unittest.TestCase):
    def test_read_metadata_groups_columns_and_keeps_schema_order(self):
        conn = Mock()
        conn.execute.return_value.fetchall.return_value = [
            ("Road", "ID_Road", "int", None, 10, 0),
            ("Road", "Name", "nvarchar", 80, None, None),
            ("Way", "ID_Way", "int", None, 10, 0),
        ]

        metadata = SVPDMetadata.read(conn)

        self.assertEqual(list(metadata), ["Road", "Way"])
        self.assertEqual([column["name"] for column in metadata["Road"]], ["ID_Road", "Name"])
        self.assertEqual(metadata["Road"][1]["len"], 80)

    def test_columns_for_respects_source_column_list(self):
        metadata = {"Road": [{"name": "ID_Road"}, {"name": "Name"}]}
        all_columns = SVPDMetadata.columns_for(SourceSpec("Road", "SELECT *"), metadata)
        selected = SVPDMetadata.columns_for(
            SourceSpec("Road", "SELECT *", columns=("Name", "Missing")), metadata,
        )

        self.assertEqual([column["name"] for column in all_columns], ["ID_Road", "Name"])
        self.assertEqual([column["name"] for column in selected], ["Name"])

    def test_ensure_access_table_creates_schema_once(self):
        cursor = Mock()
        existing = set()
        report = TableReport("Road")
        columns = [{"name": "ID_Road", "type": "int", "len": None, "precision": 10, "scale": 0}]

        SVPDMetadata.ensure_access_table(cursor, existing, "Road", columns, report)
        SVPDMetadata.ensure_access_table(cursor, existing, "Road", columns, report)

        cursor.execute.assert_called_once()
        self.assertIn("CREATE TABLE [Road]", cursor.execute.call_args.args[0])
        self.assertEqual(existing, {"Road"})
        self.assertTrue(report.created)

    def test_road_name_returns_empty_when_query_fails(self):
        conn = Mock()
        conn.execute.side_effect = RuntimeError("db down")
        self.assertEqual(SVPDMetadata.road_name(conn, 7), "")


if __name__ == "__main__":
    unittest.main()
