import uuid
import unittest

from utils.svpd_schema import access_type, normalize, svpd_bytes, svpd_guid


class SVPDSchemaTests(unittest.TestCase):
    def test_access_types(self):
        self.assertEqual(access_type("int", None, None, None), "INTEGER")
        self.assertEqual(access_type("varchar", 50, None, None), "VARCHAR(50)")
        self.assertEqual(access_type("varchar", -1, None, None), "MEMO")
        self.assertEqual(access_type("decimal", None, 40, 35), "DECIMAL(28,28)")

    def test_binary_and_guid_converters(self):
        self.assertEqual(svpd_bytes(memoryview(b"abc")), b"abc")
        self.assertEqual(svpd_bytes("text"), b"text")
        self.assertIsNone(svpd_guid("  "))
        self.assertEqual(svpd_guid(" {ABC} "), "{ABC}")

    def test_normalize_uuid(self):
        value = uuid.UUID("12345678-1234-5678-1234-567812345678")
        self.assertEqual(normalize(value), str(value).upper())
        self.assertEqual(normalize(bytearray(b"x")), b"x")


if __name__ == "__main__":
    unittest.main()
