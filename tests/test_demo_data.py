"""Checks the fake demo export matches what the loader and removal parser expect. No database needed."""
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "demo"))
import apply_removals as ar
import load_registry_pg as loader
import make_demo_data as demo


class DemoDataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        out = Path(cls.tmp.name)
        cls.rows, cls.people = demo.generate(50)
        demo.write_zip(out / "demo.zip", cls.rows)
        demo.write_notice(out / "notice.txt", cls.people[:3])
        cls.zip = zipfile.ZipFile(out / "demo.zip")
        cls.notice = (out / "notice.txt").read_text()

    @classmethod
    def tearDownClass(cls):
        cls.zip.close()
        cls.tmp.cleanup()

    def test_format_files_parse_with_expected_columns(self):
        for table, cols in demo.LAYOUT.items():
            parsed = loader.parse_format(self.zip.read(f"{demo.ROOT}/SqlBcpFormatFiles/{table}.xml"))
            self.assertEqual([c[1] for c in parsed], [c[0] for c in cols], table)

    def test_rows_have_one_field_per_column(self):
        for table, cols in demo.LAYOUT.items():
            for line in self.zip.read(f"{demo.ROOT}/{table}.txt").decode().splitlines():
                self.assertEqual(len(line.split("\t")), len(cols), table)

    def test_no_photos(self):
        # A fake DPS number must never make the dashboard load a real person's photo.
        self.assertEqual(self.rows["Photo"], [])

    def test_notice_parses_to_demo_people(self):
        recs = ar.parse_notice(self.notice)
        self.assertEqual([r[2] for r in recs], [p[2] for p in self.people[:3]])
        self.assertTrue(all(r[2].startswith("99") for r in recs))


if __name__ == "__main__":
    unittest.main()
