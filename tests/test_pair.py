"""Режим pair: одна identity, ровно одна заявленная дельта."""

import json
import tempfile
import unittest
from pathlib import Path

from xgen import values
from xgen.pair import build


class Model:
    def properties(self, kind):
        return []


def make(property_name="Hierarchical", left="false", right="true", name=None):
    directory = tempfile.mkdtemp()
    document = build.build(
        "Catalog", name, property_name,
        values.text(left), values.text(right), directory, model=Model())
    return Path(directory), document


class Build(unittest.TestCase):
    def test_name_from_marker(self):
        _, document = make()
        self.assertRegex(document["object"]["name"], r"^Catalog_[0-9a-f]{32}$")

    def test_synonym_contains_pair_marker(self):
        root, document = make()
        name = document["object"]["name"]
        text = (root / "left/Catalogs" / ("%s.xml" % name)).read_text(encoding="utf-8-sig")
        self.assertIn('{"kind":"Catalog","property":"Hierarchical",'
                      '"value":"false-&gt;true","role":"pair"}', text)

    def test_both_sides_exist(self):
        root, document = make()
        name = document["object"]["name"]
        self.assertTrue((root / "left/Catalogs" / ("%s.xml" % name)).is_file())
        self.assertTrue((root / "right/Catalogs" / ("%s.xml" % name)).is_file())
        self.assertTrue((root / "left/Configuration.xml").is_file())
        self.assertTrue((root / "right/Languages/Русский.xml").is_file())

    def test_identity_is_shared(self):
        root, document = make()
        uuid = document["object"]["uuid"]
        self.assertTrue(uuid)
        left = (root / "left/Catalogs" / (document["object"]["name"] + ".xml")).read_text(encoding="utf-8-sig")
        right = (root / "right/Catalogs" / (document["object"]["name"] + ".xml")).read_text(encoding="utf-8-sig")
        self.assertIn('uuid="%s"' % uuid, left)
        self.assertIn('uuid="%s"' % uuid, right)

    def test_delta_is_declared(self):
        _, document = make()
        delta = document["delta"][0]
        self.assertEqual(delta["xml_path"], "Catalog/Properties/Hierarchical")
        self.assertEqual(delta["left"], "false")
        self.assertEqual(delta["right"], "true")

    def test_pair_json_written(self):
        root, document = make()
        stored = json.loads((root / "pair.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["case"], "same-uuid/same-name/property")
        self.assertEqual(stored["sides"]["left"]["tree"], "left")
        self.assertIn("inputs_sha256", stored["sides"]["right"])

    def test_check_accepts_valid_pair(self):
        root, document = make()
        left = (root / "left/Catalogs" / (document["object"]["name"] + ".xml")).read_text(encoding="utf-8-sig")
        right = (root / "right/Catalogs" / (document["object"]["name"] + ".xml")).read_text(encoding="utf-8-sig")
        build.check(document, left, right)

    def test_check_rejects_tampered_side(self):
        root, document = make()
        left = (root / "left/Catalogs" / (document["object"]["name"] + ".xml")).read_text(encoding="utf-8-sig")
        right = (root / "right/Catalogs" / (document["object"]["name"] + ".xml")).read_text(encoding="utf-8-sig")
        right = right.replace("<Hierarchical>true</Hierarchical>",
                              "<Hierarchical>false</Hierarchical>")
        with self.assertRaises(build.PairError):
            build.check(document, left, right)

    def test_empty_delta_is_error(self):
        with self.assertRaises(build.PairError):
            make(left="false", right="false")

    def test_missing_property_is_error(self):
        with self.assertRaises(build.PairError):
            make(property_name="NoSuchProperty")


class VerifyPairMerge(unittest.TestCase):
    def test_cli_verify_pair_merge_uses_expected_side(self):
        from unittest import mock

        from xgen import cli
        from xgen.pair import merge
        from xgen.verify import pair as pair_verify

        with tempfile.TemporaryDirectory() as tmp:
            pair_dir = Path(tmp) / "pair"
            pair_dir.mkdir()
            (pair_dir / "left").mkdir()
            (pair_dir / "right").mkdir()
            (pair_dir / "pair.json").write_text(
                json.dumps({
                    "case": "structural/collision",
                    "object": {"name": "Catalog_X"},
                    "delta": [],
                    "expected_merge": {
                        "expected_side": "left",
                        "objects": ["Catalog.Catalog_X"],
                    },
                }),
                encoding="utf-8")
            seen = {}

            def fake_verify(*_args, **_kwargs):
                return {
                    "evidence": {"status": "platform_proven"},
                    "compare": {"object": "Catalog.Catalog_X",
                                "properties": []},
                }

            def fake_merge(_ib, _designer, left, _right, _work, **kwargs):
                seen["left"] = Path(left)
                seen["expected_tree"] = (
                    Path(kwargs["expected_tree"])
                    if kwargs.get("expected_tree") else None)
                return {"schema_version": 1, "invariant": "I10",
                        "status": "platform_proven"}

            with mock.patch.object(
                    pair_verify, "verify", side_effect=fake_verify), \
                 mock.patch.object(
                    merge, "verify_merge", side_effect=fake_merge):
                rc = cli.main([
                    "verify", "pair", "--set", str(pair_dir),
                    "--version", "8.3.27.2214",
                    "--work", str(Path(tmp) / "work"),
                    "--ibcmd", "ibcmd", "--designer", "1cv8", "--merge",
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(seen["left"], pair_dir / "left")
            self.assertEqual(seen["expected_tree"], pair_dir / "left")

    def test_cli_verify_pair_merge_updates_compare_status(self):
        import contextlib
        import io
        from unittest import mock

        from xgen import cli
        from xgen.pair import merge
        from xgen.verify import pair as pair_verify

        with tempfile.TemporaryDirectory() as tmp:
            pair_dir = Path(tmp) / "pair"
            pair_dir.mkdir()
            (pair_dir / "left").mkdir()
            (pair_dir / "right").mkdir()
            (pair_dir / "pair.json").write_text(
                json.dumps({
                    "case": "same-uuid/same-name/property",
                    "object": {"name": "Catalog_X"},
                    "delta": [],
                    "expected_merge": {},
                }),
                encoding="utf-8")

            def fake_verify(*_args, **_kwargs):
                result = {
                    "evidence": {"status": "platform_proven"},
                    "compare": {"object": "Catalog.Catalog_X",
                                "properties": []},
                }
                (pair_dir / "compare.json").write_text(
                    json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
                return result

            def fake_merge(*_args, **_kwargs):
                return {"schema_version": 1, "invariant": "I10",
                        "status": "merge_mismatch"}

            with mock.patch.object(
                    pair_verify, "verify", side_effect=fake_verify), \
                 mock.patch.object(
                    merge, "verify_merge", side_effect=fake_merge), \
                 contextlib.redirect_stdout(io.StringIO()), \
                 contextlib.redirect_stderr(io.StringIO()):
                rc = cli.main([
                    "verify", "pair", "--set", str(pair_dir),
                    "--version", "8.3.27.2214",
                    "--work", str(Path(tmp) / "work"),
                    "--ibcmd", "ibcmd", "--designer", "1cv8", "--merge",
                ])
            self.assertEqual(rc, 2)
            stored = json.loads((pair_dir / "compare.json").read_text(
                encoding="utf-8"))
            self.assertEqual(stored["evidence"]["status"], "merge_mismatch")
            self.assertEqual(stored["merge"]["status"], "merge_mismatch")
            self.assertTrue((pair_dir / "merge.json").is_file())


if __name__ == "__main__":
    unittest.main()
