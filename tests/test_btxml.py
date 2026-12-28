from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET

from label_jobs import LabelJobWriter


class BTXMLTest(unittest.TestCase):
    def test_pack_weights(self):
        with TemporaryDirectory() as work:
            writer = LabelJobWriter(Path(work) / "in")
            def fields(kind, weights):
                path = writer.write(label_id="test", label_type=kind, label_path="test.btw",
                                    weight=sum(weights), printer="PDF", pack_weights=weights,
                                    fields=[("weight_1", "57.861"), ("weight_7", "old"), ("weight_12", "old")])
                return {n.get("Name"): n.findtext("Value") for n in ET.parse(path).iter("NamedSubString")}

            self.assertEqual(fields("Штучная", (1.0,)), {})
            self.assertEqual(fields("Итоговая", tuple(range(1, 8))),
                             {f"weight_{i}": f"{i}.000" for i in range(1, 8)})
            short = fields("Итоговая", (82.698, 38.849, 99.370))
            self.assertEqual([short[f"weight_{i}"] for i in range(1, 8)],
                             ["82.698", "38.849", "99.370", "", "", "", ""])

    def test_pdf_job(self):
        with TemporaryDirectory() as work:
            writer = LabelJobWriter(Path(work) / "in")
            path = writer.write(
                label_id="test", label_type="Штучная", label_path="D:/Пример & тест.btw",
                weight=1.234, copies=2, printer="Microsoft Print to PDF",
                fields=[("bt_massa", "111"), ("Новый", "<а>&б"), ("bt_shtrih", "012345648904"),
                        ("pieces_entry", "3"), ("GTIN", ""), ("date_Expiration", "21")],
            )
            self.assertEqual(path.suffix, ".btxml")
            job = ET.parse(path).find("Command/Print")
            self.assertEqual(job.findtext("Format"), r"D:\Пример & тест.btw")
            self.assertEqual(job.findtext("PrintSetup/IdenticalCopiesOfLabel"), "2")
            self.assertEqual(job.findtext("PrintSetup/Printer"), "PDF")
            pdf = Path(job.findtext("PrintSetup/PrintToFileName"))
            self.assertEqual(pdf.parent, Path(work).resolve() / "bartender_pdf")
            self.assertEqual({n.get("Name"): n.findtext("Value") for n in job.findall("NamedSubString")},
                             {"bt_massa": "1.234", "Новый": "<а>&б", "bt_shtrih": "012345601234"})
            self.assertFalse(list(writer.directory.glob("*.tmp")))

    def test_weight_codes(self):
        with TemporaryDirectory() as work:
            writer = LabelJobWriter(Path(work))
            fields = [("bt_shtrih", "250076148904"),
                      ("bt_ean128", "0100000002380141126121831030578611001261218180011")]
            def write(kind, weight):
                return writer.write(label_id="test", label_type=kind, label_path="test.btw",
                                    printer="PDF", fields=fields, weight=weight)

            for weight, code in [(0.007, "250076100007"), (76.537, "250076176537"), (99.999, "250076199999")]:
                path = write("Штучная", weight)
                self.assertEqual(ET.parse(path).findtext(".//NamedSubString[@Name='bt_shtrih']/Value"), code)
            path = write("Итоговая", 76.537 + 71.819 + 28.714)
            values = {n.get("Name"): n.findtext("Value") for n in ET.parse(path).findall(".//NamedSubString")}
            self.assertEqual(values["bt_ean128"], "0100000002380141126121831031770701001261218180011")
            self.assertEqual(values["bt_shtrih"], fields[0][1])
            fields[1] = ("bt_ean128", "01000000023801481126121831030578611001261218180011")
            full = write("Итоговая", 1.234)
            self.assertEqual(ET.parse(full).findtext(".//NamedSubString[@Name='bt_ean128']/Value"),
                             "01000000023801481126121831030012341001261218180011")
            received = path.rename(path.with_suffix(".received"))
            self.assertEqual(writer.reprint(path).read_bytes(), received.read_bytes())
            with self.assertRaises(ValueError):
                write("Штучная", 100)
            with self.assertRaises(ValueError):
                write("Итоговая", 1000)

    def test_missing_printer_uses_pdf(self):
        with TemporaryDirectory() as work:
            writer = LabelJobWriter(Path(work) / "in")
            for kind, printer in (("Штучная", ""), ("Итоговая", "   ")):
                path = writer.write(label_id="test", label_type=kind, label_path="test.btw",
                                    printer=printer, fields=[], weight=1.234)
                setup = ET.parse(path).find("Command/Print/PrintSetup")
                self.assertEqual(setup.findtext("Printer"), "PDF")
                self.assertEqual(Path(setup.findtext("PrintToFileName")).parent,
                                 Path(work).resolve() / "bartender_pdf")
