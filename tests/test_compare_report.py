"""Разбор отчёта `/CompareCfg` и сверка пары с заявленной дельтой."""

import tempfile
import unittest
from pathlib import Path

from xgen.platform import compare_report
from xgen.verify import pair

REPORT = """
\t***- Объект изменен
\t-->- Объект присутствует только в основной конфигурации
\t<--- Объект присутствует только в файле
\t^- Порядок объекта изменен

\t- ***Конфигурация.Конфигурация
\t\t- Вариант встроенного языка - Изменено
\t\t- ***Справочник.CovPair
\t\t\t- Иерархический - Изменено
\t\t- ^Документ.Порядок
\t\t- <---Обработка.ТолькоВФайле
"""


class Parse(unittest.TestCase):
    def test_root_and_objects(self):
        parsed = compare_report.parse(REPORT)
        self.assertEqual(parsed["configuration"]["full_name"],
                         "Конфигурация.Конфигурация")
        names = [item["name"] for item in parsed["objects"]]
        self.assertEqual(names, ["CovPair", "Порядок", "ТолькоВФайле"])

    def test_states(self):
        parsed = compare_report.parse(REPORT)
        states = {item["name"]: item["state"] for item in parsed["objects"]}
        self.assertEqual(states["CovPair"], "changed")
        self.assertEqual(states["Порядок"], "order_changed")
        self.assertEqual(states["ТолькоВФайле"], "only_in_second")

    def test_property_belongs_to_object(self):
        parsed = compare_report.parse(REPORT)
        covpair = parsed["objects"][0]
        self.assertEqual(covpair["properties"],
                         [{"name": "Иерархический", "state": "Изменено",
                           "depth": 3}])
        self.assertEqual(parsed["objects"][1]["properties"], [])

    def test_property_belongs_to_root(self):
        parsed = compare_report.parse(REPORT)
        self.assertEqual(parsed["configuration"]["properties"],
                         [{"name": "Вариант встроенного языка",
                           "state": "Изменено", "depth": 2}])

    def test_class_name_translation(self):
        parsed = compare_report.parse(REPORT)
        self.assertEqual(parsed["objects"][0]["kind"], "Catalog")

    def test_nested_added_child_marker(self):
        text = (
            "\t- ***Конфигурация.Конфигурация\n"
            "\t\t- ***Справочник.Родитель\n"
            "\t\t\t- <--Справочник.Родитель.Реквизит.Атрибут1\n"
        )
        parsed = compare_report.parse(text)
        added = parsed["objects"][1]
        self.assertEqual(added["name"], "Атрибут1")
        self.assertEqual(added["state"], "only_in_second")

    def test_read_utf16_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.txt"
            path.write_bytes(REPORT.encode("utf-16"))
            parsed = compare_report.read_report(path)
        self.assertEqual(len(parsed["objects"]), 3)

    def test_nested_order_marker_and_unmarked_object(self):
        text = (
            "\t- Конфигурация.Конфигурация\n"
            "\t\t- Справочник.Родитель\n"
            "\t\t\t- Справочник.Родитель.Реквизит.Атрибут1\n"
            "\t\t\t\t^Порядок объекта изменен\n"
            "\t\t\t- Справочник.Родитель.Реквизит.Атрибут2\n"
            "\t\t\t\t^Порядок объекта изменен\n"
        )
        parsed = compare_report.parse(text)
        self.assertEqual(parsed["objects"][0]["state"], "unchanged")
        self.assertEqual(parsed["objects"][1]["state"], "order_changed")
        self.assertEqual(parsed["objects"][2]["state"], "order_changed")


class CheckReport(unittest.TestCase):
    DOCUMENT = {"object": {"name": "CovPair", "uuid": "u"},
                "delta": [{"xml_path": "Catalog/Properties/Hierarchical"}]}

    def report(self, objects):
        return {"configuration": {"full_name": "Конфигурация.Конфигурация"},
                "objects": objects, "summary": {}}

    def test_accepts_exact_delta(self):
        result = pair.check_report(self.DOCUMENT, self.report([
            {"full_name": "Справочник.CovPair", "kind": "Catalog",
             "name": "CovPair", "state": "changed",
             "properties": [{"name": "Иерархический", "state": "Изменено"}]},
        ]))
        self.assertEqual(result["object"], "Справочник.CovPair")

    def test_rejects_extra_objects(self):
        with self.assertRaises(pair.PairVerifyError):
            pair.check_report(self.DOCUMENT, self.report([
                {"full_name": "Справочник.CovPair", "kind": "Catalog",
                 "name": "CovPair", "state": "changed",
                 "properties": [{"name": "X", "state": "Изменено"}]},
                {"full_name": "Справочник.Лишний", "kind": "Catalog",
                 "name": "Лишний", "state": "changed", "properties": []},
            ]))

    def test_rejects_without_properties(self):
        with self.assertRaises(pair.PairVerifyError):
            pair.check_report(self.DOCUMENT, self.report([
                {"full_name": "Справочник.CovPair", "kind": "Catalog",
                 "name": "CovPair", "state": "changed", "properties": []},
            ]))

    def test_rejects_missing_object(self):
        with self.assertRaises(pair.PairVerifyError):
            pair.check_report(self.DOCUMENT, self.report([]))

    def structural(self, case):
        return {
            "case": "structural/%s" % case,
            "kind": "Catalog",
            "object": {"name": "Catalog_X"},
            "expected_compare": {
                "objects": 1,
                "changed": 1 if case in ("rename", "child-add",
                                         "child-remove") else 0,
                "added": 1 if case == "child-add" else 0,
                "deleted": 1 if case == "child-remove" else 0,
                "order_only": 1 if case == "child-reorder" else 0,
            },
        }

    def test_structural_expected_compare_child_add(self):
        text = (
            "\t- ***Конфигурация.Конфигурация\n"
            "\t\t- ***Справочник.Catalog_X\n"
            "\t\t\t- <--Справочник.Catalog_X.Реквизит.Attribute2\n"
        )
        checked = pair.check_report(
            self.structural("child-add"), compare_report.parse(text))
        self.assertEqual(checked["object"], "Справочник.Catalog_X")
        self.assertEqual(checked["properties"], [])

    def test_structural_expected_compare_child_remove(self):
        text = (
            "\t- ***Конфигурация.Конфигурация\n"
            "\t\t- ***Справочник.Catalog_X\n"
            "\t\t\t- -->Справочник.Catalog_X.Реквизит.Attribute2\n"
        )
        checked = pair.check_report(
            self.structural("child-remove"), compare_report.parse(text))
        self.assertEqual(checked["object"], "Справочник.Catalog_X")

    def test_structural_expected_compare_child_reorder(self):
        text = (
            "\t- Конфигурация.Конфигурация\n"
            "\t\t- Справочник.Catalog_X\n"
            "\t\t\t- Справочник.Catalog_X.Реквизит.Attribute1\n"
            "\t\t\t\t^Порядок объекта изменен\n"
            "\t\t\t- Справочник.Catalog_X.Реквизит.Attribute2\n"
            "\t\t\t\t^Порядок объекта изменен\n"
        )
        checked = pair.check_report(
            self.structural("child-reorder"), compare_report.parse(text))
        self.assertEqual(checked["object"], "Справочник.Catalog_X")

    def test_structural_expected_compare_rejects_mismatch(self):
        text = (
            "\t- ***Конфигурация.Конфигурация\n"
            "\t\t- ***Справочник.Catalog_X\n"
            "\t\t\t- <--Справочник.Catalog_X.Реквизит.Attribute2\n"
        )
        doc = self.structural("child-add")
        doc["expected_compare"]["added"] = 0
        with self.assertRaises(pair.PairVerifyError):
            pair.check_report(doc, compare_report.parse(text))


if __name__ == "__main__":
    unittest.main()
