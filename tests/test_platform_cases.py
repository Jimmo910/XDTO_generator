"""Матрица для нативного импорта. Проверки без установленной платформы."""

import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from xgen import generate, values
from xgen.cases import configuration, eds, variants
from xgen.commands import combine
from xgen.model.xdto import Property


class Model:
    def properties(self, kind):
        props = {
            "CommonModule": ("Client", "boolean"),
            "Command": ("ModifiesData", "boolean"),
            "Attribute": ("BinaryDataStorageLocationUse", "BinaryDataStorageLocationUse"),
            "Template": ("TemplateType", "TemplateType"),
            "CommonTemplate": ("TemplateType", "TemplateType"),
        }
        return [Property(*props[kind], "xs", False, False, None, 1)] if kind in props else []

    def enum_values(self, name):
        return {"TemplateType": ["SpreadsheetDocument", "TextDocument", "ActiveDocument"],
                "BinaryDataStorageLocationUse": ["Use", "DontUse"]}.get(name, [])

    def child_object_order(self, kind):
        return {"Configuration": ["Language", "Catalog", "Document", "Role"],
                "Catalog": ["Command", "Attribute", "Template"],
                "Document": ["Command"]}.get(kind, [])


class PlatformCases(unittest.TestCase):
    def test_command_modules_have_distinct_owners_without_renaming_files(self):
        def commands(rules):
            result = {}
            for kind in ("Catalog", "Document"):
                for case, xml in generate.matrix(Model(), kind, "Base", rules=rules):
                    if case.get("property") == "Command.ModifiesData":
                        command = ET.fromstring(xml).find(".//{*}Command")
                        result[case["name"]] = command.get("uuid")
            return result

        legacy = commands(variants.load_rules())
        scoped = commands(variants.platform_rules(Model()))
        self.assertEqual(len(legacy), 4)
        self.assertEqual(len(set(legacy.values())), 2)
        self.assertEqual(legacy.keys(), scoped.keys())
        self.assertEqual(len(set(scoped.values())), 4)
        self.assertEqual(legacy, commands(variants.load_rules()))

    def test_only_external_fields_refuse_composite_types(self):
        item = dict(kind="ExternalDataSource", name="Источник", eds_property="Type",
                    value={"inner": values.fragment("composite_type", catalog="А", document="Б")})
        for prop in ("Table.Field.Type", "Cube.DimensionTable.Field.Type"):
            record = eds.refusal(dict(item, property=prop))
            self.assertEqual(record["platform_version"], "8.3.27.2214")
            self.assertEqual(record["value"], item["value"]["inner"])
        for prop in ("Cube.Resource.Type", "Function.Type"):
            self.assertIsNone(eds.refusal(dict(item, property=prop)))
        self.assertIsNone(eds.refusal(dict(item, property="Table.Field.Type",
                                           value={"inner": values.fragment("string_type")})))

    def test_alias_and_available_template_types(self):
        rules = variants.platform_rules(Model())
        cases = generate.matrix(Model(), "CommonModule", "Base", rules=rules)
        xml = [ET.fromstring(t) for s, t in cases if s["property"] == "Client"]
        self.assertEqual({e.findtext(".//{*}Client") for e in xml}, {"true", "false"})
        self.assertTrue(all(e.find(".//{*}ClientOrdinaryApplication") is None for e in xml))
        for kind, key in (("Catalog", "Template.TemplateType"), ("CommonTemplate", "TemplateType")):
            cases = generate.matrix(Model(), kind, "Base", rules=rules)
            types = [s["synonym"]["value"] for s, _ in cases if s["property"] == key]
            self.assertIn("ActiveDocument", types)
            self.assertNotIn("GeographicalSchema", types)

    def test_full_matrix_writes_template_bodies_and_section_attributes(self):
        class FullModel(Model):
            def properties(self, kind):
                if kind == "TabularSection":
                    return [Property("StandardAttributes", "StandardAttributes",
                                     "xs", False, False, None, 1)]
                return super().properties(kind)

            def child_object_order(self, kind):
                if kind == "Catalog":
                    return ["Template", "TabularSection"]
                return super().child_object_order(kind)

            def enum_values(self, name):
                if name == "TemplateType":
                    return ["SpreadsheetDocument", "BinaryData", "AddIn"]
                return super().enum_values(name)

        model = FullModel()
        with values.use_all_values(True):
            rules = variants.platform_rules(model)
            cases = [item for kind in ("Catalog", "CommonTemplate")
                     for item in generate.matrix(model, kind, "Base", rules=rules,
                                                 bodies=True)]
        section, = [ET.fromstring(xml) for spec, xml in cases
                    if spec.get("property") == "TabularSection.StandardAttributes"]
        line = section.find(".//{*}TabularSection/{*}Properties/"
                            "{*}StandardAttributes/{*}StandardAttribute")
        self.assertEqual(line.get("name"), "LineNumber")
        self.assertEqual(line.findtext("{*}FillChecking"), "ShowError")
        for key, prefix in (("Template.TemplateType", "Templates/Макет1/"),
                            ("TemplateType", "")):
            files = {s["synonym"]["value"]: s.get("extra_files", {})
                     for s, _ in cases if s.get("property") == key}
            self.assertTrue(files["BinaryData"][prefix + "Ext/Template.bin"])
            self.assertFalse(any("Ext/" in path for path in files["AddIn"]))
            self.assertNotIn("TextDocument", files)

    @patch("xgen.commands.combine.helpers.specs", return_value=[])
    def test_explicit_storage_value_survives_writing(self, _helpers):
        with tempfile.TemporaryDirectory() as tmp:
            doc = combine.build(tmp, model=Model(), kinds=["Catalog"],
                                with_forms=False, platform_cases=True)
            case = next(c for c in doc["entries"] if c["value"] == "Use"
                        and c["property"] == "Attribute.BinaryDataStorageLocationUse")
            path = Path(tmp) / "Catalogs" / (case["name"] + ".xml")
            self.assertEqual(ET.parse(path).findtext(".//{*}BinaryDataStorageLocationUse"), "Use")

    def test_extension_has_its_own_root(self):
        prop = "KeepMappingToExtendedConfigurationObjectsByIDs"
        item = {"property": prop, "described": "false", "name": "Расширение",
                "overrides": [{"property": prop, "value": values.text("false")}]}
        with tempfile.TemporaryDirectory() as tmp:
            configuration._extension_case(Path(tmp), item, "2.20", Model())
            root = ET.parse(Path(tmp) / item["name"] / "Configuration.xml")
            self.assertEqual(root.findtext(".//{*}" + prop), "false")
            self.assertEqual(root.findtext(".//{*}ObjectBelonging"), "Adopted")
            self.assertIsNone(root.find(".//{*}DefaultRunMode"))

    def test_root_groups_and_legacy_compatibility_companion(self):
        def case(key, value):
            return dict(configuration._base_spec(), property=key, described=value,
                        name=key, helpers=[],
                        overrides=[{"property": key, "value": values.text(value)}])

        mode = "ConfigurationExtensionCompatibilityMode"
        storage = "BinaryDataStorageMode"
        legacy = "SynchronousExtensionAndAddInCallUseMode"
        items = [case(mode, "Version8_1"), case(storage, "DontUse"), case(legacy, "Use")]
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                configuration, "specs", return_value=items):
            doc = configuration.build_matrix(tmp, Model(), platform_cases=True)
            self.assertEqual([c["property"] for c in doc["extensions"]], [mode])
            self.assertEqual([c["property"] for c in doc["cases"]], [storage, legacy])
            for key, value in ((mode, "Version8_1"), (storage, "DontUse"), (legacy, "Use")):
                root = ET.parse(Path(tmp) / key / "Configuration.xml")
                self.assertEqual(root.findtext(".//{*}" + key), value)
                if key == mode:
                    self.assertEqual(root.findtext(".//{*}DefaultRunMode"), "OrdinaryApplication")
