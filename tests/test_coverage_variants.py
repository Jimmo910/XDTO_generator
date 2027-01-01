"""Сверка с выгрузкой на маленькой модели без установленной платформы."""

import csv
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from xgen import cli, form_model
from xgen.model.xdto import Property, XDToModel


def prop(name, typ):
    return Property(name, typ, "", False, False, None, 1)


def model():
    result = XDToModel({"Mode": ["One", "Two"]}, {
        "Configuration": [prop("Mode", "Mode"), prop("Help", "ExternalProperty")],
        "Attribute": [prop("Flag", "boolean"), prop("ObjectBelonging", "Mode")],
        "MDObjectBase": [prop("uuid", "string")],
        "CommonModule": [prop("Client", "boolean")],
        "Form": [prop("Title", "string")],
    }, set(), [])
    types = {
        "Form": {"base": None, "props": [("Title", "string", None)]},
        "InputField": {"base": None, "props": [
            ("Visible", "boolean", "true"), ("DisplayImportance", "boolean", None)]},
        "UsualGroup": {"base": None, "props": [
            ("Group", "GroupType", "Vertical"), ("Mode", "ModeType", None)]},
    }
    enums = {"GroupType": ["Vertical", "Horizontal", "Auto"],
             "ModeType": ["A", "B", "C"]}
    result.form_model = form_model._build_form_model(
        "model", types, enums, [], form_model.profile())
    result.form_model["platform_version"] = "8.3.27.2214"
    return result


def form(items):
    return ('<Form xmlns="http://v8.1c.ru/8.3/xcf/logform">'
            '<ChildItems>' + items + '</ChildItems></Form>')


def config(value, child=""):
    return ('<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses">'
            '<Configuration uuid="abc"><Properties><Mode>' + value +
            '</Mode></Properties><ChildObjects>' + child +
            '</ChildObjects></Configuration></MetaDataObject>')


class Variants(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dst = self.root / "out"
        self.model = model()
        self.args = ["coverage-variants", "--dst", str(self.dst)]

    def pair(self, source, native, name="sample.xml"):
        for folder, xml in (("src", source), ("export", native)):
            path = self.root / folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if xml:
                path.write_text(xml, encoding="utf-8")
        self.args.extend(["--pair", str(self.root / "src"), str(self.root / "export")])
        self.root = self.root / "next"

    def count(self, *options, code=0):
        output = io.StringIO()
        with patch.object(XDToModel, "from_source", return_value=self.model), \
                redirect_stdout(output), redirect_stderr(output):
            result = cli.main(self.args + list(options))
        self.assertEqual(result, code, output.getvalue())
        if code == 2:
            return
        with (self.dst / "variants.csv").open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f, delimiter=";"))
        index = {(r["area"], r["type"], r["property"], r["value"]): r for r in rows}
        self.assertEqual(len(index), len(rows))
        return index

    def test_exclusions_keep_values_and_separate_form_areas(self):
        self.pair('<MetaDataObject><Form><Properties><Title/></Properties></Form>'
                  '</MetaDataObject>', '<Form><Title/></Form>')
        rows = self.count("--strict", code=1)
        self.assertEqual(rows["md", "Form", "Title", ""]["verdict"], "lost")
        self.assertEqual(rows["form", "Form", "Title", ""]["verdict"], "not in the source")
        self.assertNotIn(("md", "CommonModule", "Client", ""), rows)
        self.assertIn(("md", "CommonModule", "Client", "false"), rows)
        self.assertFalse({"uuid", "Help", "ObjectBelonging", "DisplayImportance"}
                         & {k[2] for k in rows})
        summary = (self.dst / "summary.md").read_text(encoding="utf-8")
        self.assertIn("ExternalProperty — 1", summary)
        self.assertIn("платформа не выгружает — 1", summary)
        self.assertIn("| Configuration | 1 | 2 |", summary)

    def test_configuration_pairs_and_nested_uuid(self):
        child = '<Attribute uuid="a"><Properties><Flag>true</Flag></Properties></Attribute>'
        self.pair(config("One", child), config("Two", child.replace('"a"', '"b"')))
        self.pair(config("Two"), config("Two"))
        rows = self.count()
        self.assertEqual(rows["md", "Attribute", "Flag", "true"]["verdict"], "lost")
        self.assertEqual(rows["md", "Configuration", "Mode", ""]["verdict"], "written")
        first = rows["md", "Configuration", "Mode", "One"]
        self.assertEqual(first["verdict"], "changed")
        self.assertIn("Two", first["reason"])
        self.assertEqual(rows["md", "Configuration", "Mode", "Two"]["place"], "2/sample.xml")

    def test_default_needs_same_element_and_later_control(self):
        self.pair(form('<InputField name="X" id="1"><Visible>true</Visible></InputField>'),
                  form('<InputField name="X" id="2"/>'))
        key = ("form", "InputField", "Visible", "true")
        self.assertEqual(self.count()[key]["verdict"], "lost")
        control = form('<UsualGroup name="G"><Group>Vertical</Group><ChildItems>'
                       '<InputField name="Y"><Visible>false</Visible></InputField>'
                       '</ChildItems></UsualGroup>')
        self.pair(control, control.replace("false", "<Common>false</Common>"))
        rows = self.count()
        self.assertEqual(rows[key]["verdict"], "default")
        self.assertIn("false", rows[key]["reason"])
        self.assertEqual(rows["form", "UsualGroup", "Group", "Vertical"]["verdict"], "written")

    def test_missing_element_or_file_cannot_establish_default(self):
        source = form('<InputField name="X"><Visible>true</Visible></InputField>')
        self.pair(source, form('<InputField name="Y"><Visible>true</Visible></InputField>'))
        self.pair(source, None)
        control = form('<InputField name="X"><Visible>false</Visible></InputField>')
        self.pair(control, control)
        rows = self.count()
        self.assertEqual(rows["form", "InputField", "Visible", "true"]["verdict"], "lost")

    def test_strict_lost_only_and_later_written_example(self):
        self.model.kinds = {"Configuration": [prop("Mode", "Mode")]}
        self.model.form_model.update(kinds=[], root_properties=[])
        self.pair(config("One"), None)
        self.pair(config("Two"), config("Two"))
        key = ("md", "Configuration", "Mode", "One")
        self.assertEqual(self.count("--strict", code=1)[key]["verdict"], "lost")
        self.pair(config("One"), config("One"), "objects/one.xml")
        self.assertEqual(self.count("--strict")[key]["place"], "3/objects/one.xml")

    def test_ambiguous_omissions_require_declared_default_and_control(self):
        def group(name, group, mode):
            return (f'<UsualGroup name="{name}"><Mode>{mode}</Mode>'
                    f'<Group>{group}</Group></UsualGroup>')
        control = group("x", "Horizontal", "C")
        self.pair(form(group("a", "Vertical", "A") + group("b", "Auto", "B") + control),
                  form(control + '<UsualGroup name="b"/><UsualGroup name="a"/>'))
        rows = self.count()
        self.assertEqual(rows["form", "UsualGroup", "Group", "Vertical"]["verdict"], "default")
        self.assertEqual(rows["form", "UsualGroup", "Group", "Auto"]["verdict"], "lost")
        self.assertEqual(rows["form", "UsualGroup", "Mode", "A"]["verdict"], "lost")

    def test_strict_refusals_and_incomplete_input(self):
        self.model.kinds = {"Configuration": [prop("Mode", "Mode")]}
        self.model.form_model.update(kinds=[], root_properties=[])
        self.pair(config("One"), config("Two"))
        self.count("--strict", code=1)
        path = self.dst / "refused.csv"
        header = "area;type;property;value;message\n"
        path.write_text(header + 'md;Configuration;Mode;Two;"Ошибка; 1"\n', encoding="utf-8")
        rows = self.count("--strict", "--refusals", str(path))
        refused = rows["md", "Configuration", "Mode", "Two"]
        self.assertEqual((refused["verdict"], refused["reason"]), ("refused", "Ошибка; 1"))
        path.write_text(header + "md;Configuration;Mode;Three;Ошибка", encoding="utf-8")
        self.count("--refusals", str(path), code=2)

    def test_invalid_xml_and_missing_model_are_errors(self):
        self.pair(config("One"), "<MetaDataObject>")
        self.count(code=2)
        self.model.form_model = None
        self.count(code=2)
        self.assertFalse(self.dst.exists())
