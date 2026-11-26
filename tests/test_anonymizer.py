from __future__ import annotations

import base64
import io
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cimanon.attachments import anonymize_base64
from cimanon.config import load_config, load_dictionary
from cimanon.engine import Anonymizer
from cimanon.fpe import DigitPermutation, inn_is_valid, snils_is_valid
from cimanon.morph import fruit_adjective_stem, patronymic_from_name, surname_from_name
from cimanon.names import Pseudonymizer
from cimanon.parallel import run_parallel
from cimanon.verify import verify

SEED = "unit-test-seed"

def P(lang: str = "ru", seed: str = SEED) -> Pseudonymizer:
    return Pseudonymizer(load_dictionary(lang), seed)

class TestNumbers(unittest.TestCase):
    def test_bijection_all_lengths(self):
        perm = DigitPermutation(b"k", "t")
        for n in (1, 2, 3, 4):
            src = [str(x).zfill(n) for x in range(10 ** n)]
            out = [perm.apply(s) for s in src]
            self.assertEqual(len(set(out)), len(out), "разные номера -> разные номера")

            self.assertTrue(all(a != b for a, b in zip(src, out) if a != "0"),
                            "ни один номер не остаётся прежним")
            self.assertTrue(all(len(o) == n for o in out), "длина сохраняется")
            self.assertTrue(all((o[0] == "0") == (s[0] == "0") for s, o in zip(src, out) if n > 1))

    def test_large_domain_injective(self):
        perm = DigitPermutation(b"k", "t")
        out = {perm.apply(str(x)) for x in range(10 ** 9, 10 ** 9 + 30000)}
        self.assertEqual(len(out), 30000)

    def test_inn_snils_checksums(self):
        p = P()
        for inn in ("7451234567", "745123456789", "7728168971"):
            new = p.digits(inn, "inn")
            self.assertEqual(len(new), len(inn))
            self.assertNotEqual(new, inn)
            self.assertTrue(inn_is_valid(new), new)
        s = p.digits("112-233-445 95", "snils")
        self.assertTrue(snils_is_valid(re.sub(r"\D", "", s)))
        self.assertRegex(s, r"^\d{3}-\d{3}-\d{3} \d{2}$", "формат сохранён")

    def test_phone_format_preserved(self):
        out = P().phone("+7 (351) 234-56-78")
        self.assertRegex(out, r"^\+7 \(\d{3}\) \d{3}-\d{2}-\d{2}$")
        self.assertNotEqual(out, "+7 (351) 234-56-78")

class TestMorphology(unittest.TestCase):
    def test_fruit_to_adjective(self):
        cases = {"Яблоко": "Яблочн", "Груша": "Грушев", "Клюква": "Клюквенн", "Абрикос": "Абрикосов",
                 "Клубника": "Клубничн", "Морковь": "Морковн", "Огурец": "Огуречн", "Кабачок": "Кабачков"}
        for noun, stem in cases.items():
            self.assertEqual(fruit_adjective_stem(noun), stem)

    def test_name_to_surname_patronymic(self):
        self.assertEqual(surname_from_name("Иван"), "Иванов")
        self.assertEqual(surname_from_name("Сергей"), "Сергеев")
        self.assertEqual(surname_from_name("Юрий"), "Юрьев")
        self.assertEqual(patronymic_from_name("Иван"), ("Иванович", "Ивановна"))
        self.assertEqual(patronymic_from_name("Дмитрий"), ("Дмитриевич", "Дмитриевна"))
        self.assertEqual(patronymic_from_name("Илья"), ("Ильич", "Ильинична"))

class TestNames(unittest.TestCase):
    def setUp(self):
        self.p = P()

    def test_type_and_voltage_preserved(self):
        for src, prefix in (("ПС 110 кВ Северная", "ПС 110 кВ "), ("ТП-1234", "ТП-"), ("ВЛ-10 кВ", "ВЛ-10 кВ"),
                            ("КТПН 10/0,4 кВ №567", "КТПН 10/0,4 кВ №"), ("Кыштымский РЭС", "")):
            out = self.p.name(src)
            self.assertTrue(out.startswith(prefix), (src, out))
        self.assertTrue(self.p.name("Кыштымский РЭС").endswith(" РЭС"))
        self.assertNotIn("Северная", self.p.name("ПС 110 кВ Северная"))

    def test_value_based_determinism(self):
        a = P().name("ПС 35 кВ Шершни")
        b = P().name("ПС 35 кВ Шершни")
        self.assertEqual(a, b, "одинаковый вход -> одинаковый выход между запусками")
        self.assertNotEqual(a, P(seed="other").name("ПС 35 кВ Шершни"), "seed влияет на результат")

    def test_consistency_between_fields_and_text(self):
        name = self.p.name("ПС Северная")
        text = self.p.text("Отключена ПС Северная, бригада выехала.")
        self.assertIn(name, text)
        self.assertEqual(self.p.name("ТП-1234"), "ТП-" + self.p.numbers.number("1234"))

    def test_uniqueness(self):
        src = [f"ТП-{i}" for i in range(100, 2100)] + [f"ПС {w}" for w in
               ("Северная", "Южная", "Северный", "Заводская", "Шершни", "Смолино", "Исеть")]
        out = [self.p.name(s) for s in src]
        self.assertEqual(len(set(out)), len(out))

    def test_person_rules(self):
        out = self.p.person("Иванова Анна Петровна")
        s, f, pt = out.split()
        self.assertTrue(s.endswith("а"), "женская фамилия")
        self.assertTrue(pt.endswith("вна") or pt.endswith("чна"), "женское отчество")
        self.assertIn(f, self.p.female)
        self.assertNotIn("Иванова", out)

        self.assertTrue(any(s.startswith(m[:-1]) for m in self.p.male))

        self.assertEqual(self.p.person("Иванова", "S"), s)
        self.assertEqual(self.p.person("Петровна", "P"), pt)

    def test_person_injective(self):
        people = [f"{s} {f} {p}" for s in ("Иванов", "Петров", "Сидоров") for f in ("Иван", "Сергей", "Олег")
                  for p in ("Иванович", "Петрович", "Сергеевич")]
        out = {self.p.person(x) for x in people}
        self.assertEqual(len(out), len(people))

    def test_free_text_pii(self):
        src = ("Мастер Петров И.И., тел. +7 (351) 234-56-78, ИНН 7451234567, "
               "e-mail ivanov@chelenergo.ru, л/с 123456789, ПС Северная")
        out = self.p.text(src)
        for leak in ("Петров", "234-56-78", "7451234567", "ivanov", "chelenergo", "123456789", "Северная"):
            self.assertNotIn(leak, out)
        self.assertIn("ПС ", out)

    def test_urls(self):
        out = self.p.url("https://portal.energo.ru/docs/ПС_Северная.pdf")
        self.assertNotIn("energo", out)
        self.assertNotIn("Северная", out)
        self.assertTrue(out.endswith(".pdf"))
        vocab = "http://iec.ch/TC57/2013/CIM-schema-cim16#CustomerKind.residential"
        self.assertEqual(self.p.url(vocab), vocab)

    def test_translation_en(self):
        pe = P("en")
        self.assertRegex(pe.name("ПС 110 кВ Северная"), r"^SS 110 kV [A-Z][a-z]+$")
        self.assertRegex(pe.person("Иванов Иван Иванович"), r"^[A-Z][a-z]+son [A-Z][a-z]+ [A-Z][a-z]+$")

class TestAttachments(unittest.TestCase):
    def test_docx_text_and_png(self):
        p = P()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("word/document.xml", "<w:document><w:t>Абонент Сидоров Иван Петрович, ПС Северная</w:t></w:document>")
        out, mt, act = anonymize_base64(base64.b64encode(buf.getvalue()).decode(), p.text)
        self.assertIn("wordprocessingml", mt)
        doc = zipfile.ZipFile(io.BytesIO(base64.b64decode(out))).read("word/document.xml").decode()
        self.assertNotIn("Сидоров", doc)
        self.assertNotIn("Северная", doc)
        png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"secret" * 100).decode()
        out, mt, act = anonymize_base64(png, p.text)
        self.assertEqual(mt, "image/png")
        self.assertEqual(act, "replaced-with-placeholder")
        self.assertTrue(base64.b64decode(out).startswith(b"\x89PNG"))

class TestEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.src = cls.dir / "model.xml"
        subprocess.run([sys.executable, str(ROOT / "tools" / "make_test_model.py"), str(cls.src), "--tp", "150"],
                       check=True, capture_output=True)
        cls.cfg = load_config(None, SEED)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_verify_all_checks(self):
        dst = self.dir / "out1.xml"
        run_parallel(self.cfg, self.src, dst, 1)
        res = verify(self.src, dst, self.cfg)
        self.assertTrue(res["ok"], res["checks"])

    def test_deterministic_and_parallel_identical(self):
        a, b = self.dir / "a.xml", self.dir / "b.xml"
        run_parallel(self.cfg, self.src, a, 1)
        run_parallel(self.cfg, self.src, b, 2)
        self.assertEqual(a.read_bytes(), b.read_bytes())

    def test_structure_lines_preserved(self):
        dst = self.dir / "out3.xml"
        run_parallel(self.cfg, self.src, dst, 2)
        src_lines = self.src.read_text(encoding="utf-8").splitlines()
        dst_lines = dst.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(src_lines), len(dst_lines))
        strip = lambda s: "<!---->" if s.strip().startswith("<!--") else\
            re.sub(r">[^<]*<", "><", re.sub(r'"[^"]*"', '""', s))
        self.assertEqual([strip(x) for x in src_lines], [strip(y) for y in dst_lines], "теги и атрибуты те же")

    def test_rejects_doctype(self):
        bad = self.dir / "bad.xml"
        bad.write_text('<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "x">]><r>&a;</r>', encoding="utf-8")
        with self.assertRaises(Exception):
            Anonymizer(self.cfg).run(bad, self.dir / "bad_out.xml")

    def test_cli(self):
        dst = self.dir / "cli.xml"
        r = subprocess.run([sys.executable, str(ROOT / "anonymize.py"), str(self.src), str(dst), "--seed", SEED,
                            "--verify", "--sqlite", str(self.dir / "m.db"), "--quiet", "--workers", "2"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.dir / "cli.xml.report.json").is_file())
        import sqlite3
        con = sqlite3.connect(str(self.dir / "m.db"))
        self.assertGreater(con.execute("select count(*) from objects where class='Substation'").fetchone()[0], 0)
        con.close()

class TestRealModelRegressions(unittest.TestCase):

    def setUp(self):
        self.p = P()

    def test_unicode_superscript_digits(self):

        for v in ("АС-70/11 мм²", "кабель 3х95²", "ТП-12³"):
            self.p.name(v)
            self.p.text(v)
            self.p.digits(v)

    def test_voltage_class_without_unit(self):
        self.assertEqual(self.p.name("OHL 35 Line"), "OHL 35 Line")
        self.assertTrue(self.p.name("Sub Koulikoro-220").endswith("-220"))
        self.assertTrue(self.p.digits("PS110-000677-14").startswith("PS110-"))

    def test_number_with_letter_suffix_changes(self):
        self.assertNotIn("755030", self.p.name("Load Sub - 755030A C 0,4 kV"))
        self.assertEqual(self.p.name("Warning Limit Set P-250A"), "Warning Limit Set P-250A")

    def test_english_service_words_kept(self):
        for v in ("Equivalent of Global Objects", "Backup GRID CONTROL CENTER", "Surge arrester 110 kV T-2",
                  "RV 10 kV", "CT OHL 35 kV"):
            self.assertEqual(self.p.name(v).split()[0], v.split()[0], v)

    def test_lowercase_proper_name_glued_to_number(self):
        out = self.p.name("CT OHL 35 N.seldereevy2-Lukovy4")
        self.assertNotIn("seldereevy", out.lower())
        self.assertNotIn("салатный", self.p.name("ПК Новые салатный2"))

    def test_scan_fields_are_not_attachments(self):
        an = Anonymizer(load_config(None, SEED))
        self.assertNotEqual(an.classify("me:RemoteElement.scanEnabled", "X")[0], "binary")
        self.assertEqual(an.classify("me:MonitelDiagram.image", "SubstationSLD")[0], "binary")
        self.assertEqual(an.classify("me:Equipment.nameplate", "X")[0], "keep")

    def test_diagram_attributes_and_guid_links(self):
        an = Anonymizer(load_config(None, SEED))
        guid = "99886507-40e8-4daa-8804-7107740c13a5"
        xml = (f'<Diagram Description="КТП - 1618"><E ElementUID="{{{guid}}}" '
               'Text="АВ-0,4 кВ &#xD;&#xA;Л.1 160А"/><L Text="ПС Северная"/></Diagram>')
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("diogen/diagram.xml", xml)
        out, _, _ = anonymize_base64(base64.b64encode(buf.getvalue()).decode(), an.p.text)
        x = zipfile.ZipFile(io.BytesIO(base64.b64decode(out))).read("diogen/diagram.xml").decode()
        self.assertIn(an.p.name("КТП-1618").split("-")[1], x, "номер на схеме = номер в модели")
        self.assertIn(an.map_id("#_" + guid)[2:], x, "GUID схемы = новый mRID объекта")
        self.assertIn("&#xD;&#xA;", x)
        self.assertNotIn("Северная", x)
        import xml.dom.minidom
        xml.dom.minidom.parseString(x)

RDF_HEAD = ('<?xml version="1.0" encoding="utf-8"?>\n<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
            'xmlns:cim="http://iec.ch/TC57/2013/CIM-schema-cim16#">\n')

class TestCopilotReview(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.cfg = load_config(None, SEED)

    def tearDown(self):
        self.tmp.cleanup()

    def test_sqlite_never_overwrites_input(self):
        src = self.d / "in.xml"
        src.write_text(RDF_HEAD + '  <cim:Substation rdf:about="#_1"><cim:IdentifiedObject.name>ПС Северная'
                       '</cim:IdentifiedObject.name></cim:Substation>\n</rdf:RDF>\n', encoding="utf-8")
        before = src.read_bytes()
        r = subprocess.run([sys.executable, str(ROOT / "anonymize.py"), str(src), str(self.d / "o.xml"),
                            "--seed", SEED, "--sqlite", str(src), "--quiet"], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(src.read_bytes(), before, "исходный XML не тронут")
        other = self.d / "notes.txt"
        other.write_text("важное", encoding="utf-8")
        from cimanon.sqlite_export import export
        with self.assertRaises(ValueError):
            export(src, other)
        self.assertEqual(other.read_text(encoding="utf-8"), "важное")

    def test_absolute_uri_subject_and_reference_match(self):
        u = "http://example.org/model#_aaaa1111"
        src = self.d / "abs.xml"
        src.write_text(RDF_HEAD + f'  <cim:Substation rdf:about="{u}"><cim:IdentifiedObject.name>ПС Южная'
                       '</cim:IdentifiedObject.name></cim:Substation>\n'
                       f'  <cim:Bay rdf:about="#_b1"><cim:Bay.Substation rdf:resource="{u}"/></cim:Bay>\n'
                       '</rdf:RDF>\n', encoding="utf-8")
        dst = self.d / "abs_out.xml"
        run_parallel(self.cfg, src, dst, 1)
        out = dst.read_text(encoding="utf-8")
        about = re.search(r'Substation rdf:about="([^"]+)"', out).group(1)
        ref = re.search(r'Bay.Substation rdf:resource="([^"]+)"', out).group(1)
        self.assertEqual(about, ref, "объект и ссылка на него получают один и тот же новый URI")
        self.assertNotIn("aaaa1111", out)
        self.assertTrue(verify(src, dst, self.cfg)["ok"])

    def test_nested_objects_fall_back_to_sequential(self):
        lines = [RDF_HEAD]
        for i in range(400):
            lines.append(f'  <cim:Substation rdf:about="#_s{i}">\n    <cim:IdentifiedObject.name>ПС Номер{i}'
                         '</cim:IdentifiedObject.name>\n    <cim:Substation.Location>\n'
                         f'  <cim:Location rdf:about="#_l{i}">\n    <cim:IdentifiedObject.name>Площадка {i}'
                         '</cim:IdentifiedObject.name>\n  </cim:Location>\n    </cim:Substation.Location>\n'
                         '  </cim:Substation>\n')
        lines.append("</rdf:RDF>\n")
        src = self.d / "nested.xml"
        src.write_text("".join(lines), encoding="utf-8")
        a, b = self.d / "n1.xml", self.d / "n4.xml"
        run_parallel(self.cfg, src, a, 1)
        rep = run_parallel(self.cfg, src, b, 4)
        self.assertEqual(a.read_bytes(), b.read_bytes())
        self.assertTrue(verify(src, b, self.cfg)["ok"])
        self.assertIn("workers", rep)

    def test_late_keys_are_unique(self):
        from cimanon.names import InjectiveRegistry
        p = P()
        reg = InjectiveRegistry(p._h, "t", p.words.singles, lambda x, y: x + "-" + y)
        reg.preload([f"k{i}" for i in range(50)])
        late = [reg.get(f"late{i}") for i in range(500)]
        self.assertEqual(len(set(late)), 500)
        self.assertFalse(set(late) & {reg.get(f"k{i}") for i in range(50)})

    def test_inn_all_digits_random_by_default(self):
        outs = {P().digits(f"74{i:08d}", "inn")[:2] for i in range(200)}
        self.assertGreater(len(outs), 1, "код региона ИНН по умолчанию тоже меняется")

if __name__ == "__main__":
    unittest.main()
