"""Сборка и проверка образца на Windows. Порядок запуска описан в SAMPLE.md."""

import argparse
import csv
import ctypes
import gzip
import hashlib
import json
import re
import subprocess
import tarfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from shutil import copyfile, copytree

from xgen import cli, paths, versioning
from xgen.model import platform, versions

VERSION = "8.3.27.2214"


def version():
    return versioning.sample_profile().get("platform_version", VERSION)


def profile_for(build):
    profile = json.loads((paths.DATA / "sample.json").read_text(encoding="utf-8"))
    if build != profile["platform_version"]:
        name = profile["profiles"].get(build)
        if not name:
            raise ValueError(f"Нет профиля образца для {build}")
        profile = json.loads((paths.DATA / name).read_text(encoding="utf-8"))
    if profile["platform_version"] != build or profile["xml_version"] != versions.xml_version(build):
        raise ValueError(f"Профиль не соответствует сборке {build}")
    return profile


def run(*args):
    if cli.main(list(map(str, args))):
        raise RuntimeError("Ошибка команды " + str(args[0]))


def generate(dst, kind, *flags):
    run("gen", "matrix", "--version", version(), "--xml-version", versioning.current(),
        "--xdto-source", "platform", "--kind", kind, "--all-values", "--platform-cases",
        "--dst", dst, *flags)


def native(folder, db, data, action, target=None, extension=None):
    args = [platform.ibcmd(version()), "infobase"]
    if action == "create":
        args += ["create", "--create-database", "--locale=ru_RU"]
    else:
        args += ["config", action, target]
    if extension:
        args.append("--extension=" + extension)
    args += ["--data=" + str(data), "--db-path=" + str(db)]
    log = folder / (action + "-" + db.name + ".log")
    start = time.monotonic()
    with log.open("xb") as out:
        with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=out,
                              stderr=subprocess.STDOUT) as process:
            try:
                if not ctypes.windll.kernel32.SetProcessAffinityMask(
                        ctypes.c_void_p(int(process._handle)), 1):
                    raise ctypes.WinError()
                code = process.wait(timeout=600)
            except BaseException:
                process.kill()
                raise
    with (folder / "proof.csv").open("a", encoding="utf-8", newline="") as f:
        csv.writer(f, delimiter=";").writerow(
            [action, db.name, process.pid, code, round(time.monotonic() - start, 3)])
    if code:
        raise RuntimeError(f"Ошибка ibcmd ({code}), журнал {log}")


def databases(folder, data):
    pair = folder / "db1", folder / "db2"
    for db in pair:
        native(folder, db, data, "create")
    return pair


def cycle(folder, pair, data, extension=None):
    first, second = pair
    cf = folder / ("sample.cfe" if extension else "sample.cf")
    native(folder, first, data, "import", folder / "src", extension)
    native(folder, first, data, "export", folder / "native", extension)
    native(folder, first, data, "save", cf, extension)
    native(folder, second, data, "load", cf, extension)
    native(folder, second, data, "export", folder / "again", extension)


def digest(folder):
    return {p.relative_to(folder): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob("*") if p.is_file()}


def independent_exports(root, trees, data):
    """Выгрузить каждый CF ещё раз в отдельной базе без импортов XML."""
    db = root / "main/db3"
    native(root / "main", db, data, "create")
    for folder in trees:
        cf = folder / "sample.cf"
        if cf.is_file():
            out = folder / "independent"
            out.mkdir()
            native(out, db, data, "load", cf)
            native(out, db, data, "export", out / "again")


def compare_exports(folder):
    files = digest(folder / "native")
    again = digest(folder / "again")
    if not files or files.keys() != again.keys():
        raise RuntimeError(f"Выгрузки различаются в {folder}")
    changed = {path for path in files if files[path] != again[path]}
    if versioning.sample_profile().get("zero_config_version_suffix") and (folder / "sample.cf").is_file():
        if again != digest(folder / "independent/again"):
            raise RuntimeError(f"Выгрузки из двух загрузок CF различаются в {folder}")
        info = Path("ConfigDumpInfo.xml")
        if changed == {info}:
            direct = (folder / "native" / info).read_bytes()
            expected = re.sub(rb'( configVersion="[0-9a-f]{32})[0-9a-f]{8}"', rb'\g<1>00000000"', direct)
            if expected == (folder / "again" / info).read_bytes():
                with (folder / "differences.tsv").open("x", encoding="utf-8") as report:
                    print(info, files[info], again[info], sep="\t", file=report)
                return files
    if changed:
        raise RuntimeError(f"Выгрузки различаются в {folder}")
    return files


def refusal_args(root):
    rows = versioning.sample_profile().get("variant_refusals", [])
    if not rows:
        return []
    path = root / "refusals.csv"
    with path.open("x", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, ["platform_version", "area", "type", "property", "value", "message"],
                                delimiter=";")
        writer.writeheader()
        for row in rows:
            writer.writerow(dict(row, platform_version=version()))
    return ["--refusals", path]


def check(root, trees):
    with (root / "files.tsv").open("x", encoding="utf-8") as report:
        for folder in trees:
            files = compare_exports(folder)
            with (folder / "native/Configuration.xml").open("rb") as stream:
                _, element = next(ET.iterparse(stream, events=("start",)))
                if element.get("version") != versioning.current():
                    raise RuntimeError(f"Неожиданный формат выгрузки в {folder}")
            for path, sha in sorted(files.items()):
                print((folder.relative_to(root) / path).as_posix(), sha, sep="\t", file=report)
    refusals = refusal_args(root)
    for export in ("native", "again"):
        pairs = [arg for folder in trees for arg in ("--pair", folder / "src", folder / export)]
        run("coverage-variants", "--version", version(), "--dst", root / "check" / export, *refusals, *pairs)
    for name in ("variants.csv", "summary.md"):
        if (root / "check/native" / name).read_bytes() != (root / "check/again" / name).read_bytes():
            raise RuntimeError(f"Различаются отчёты {name}")
    with (root / "check/native/variants.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f, delimiter=";"))
    if len(rows) != versioning.sample_profile()["variants"] or any(
            row["platform_version"] != version() or row["verdict"] == "not in the source"
            for row in rows):
        raise RuntimeError("Неполный набор исходных вариантов")

    def key(row):
        return tuple(row[k] for k in ("area", "type", "property", "value"))

    expected = {key(row) for row in versioning.sample_profile().get("variant_refusals", ())}
    if expected != {key(row) for row in rows if row["verdict"] == "refused"}:
        raise RuntimeError("Список отказов не совпал с отчётом")
    copyfile(root / "check/native/variants.csv", root / "variants.csv")
    return rows


def pack(root, trees):
    """Сжать все деревья каждой стороны одним потоком, без дат и имён владельцев."""
    for side in ("src", "native"):
        with (root / (side + ".tar.gz")).open("xb") as out, \
                gzip.GzipFile(filename="", fileobj=out, mode="wb", mtime=0) as gz, \
                tarfile.open(fileobj=gz, mode="w|") as archive:
            for folder in trees:
                for path in sorted((folder / side).rglob("*")):
                    if path.is_file() and path.name != "_manifest.json":
                        info = tarfile.TarInfo(path.relative_to(root).as_posix())
                        info.size = path.stat().st_size
                        with path.open("rb") as source:
                            archive.addfile(info, source)


def fill_examples(root):
    """Непустые комментарии по типам и связи с существующей константой."""
    from xgen import textio, values, xmlwrite

    seen = set()
    comment_xml = xmlwrite.element("Comment", values.text("Образец"))
    for path in sorted(root.rglob("*.xml")):
        if "Ext" in path.relative_to(root).parts:
            continue
        body = path.read_text(encoding="utf-8-sig")
        if "<Comment/>" not in body:
            continue
        changed = body
        for owner in ET.fromstring(body).iter():
            props = owner.find("{*}Properties")
            if props is None:
                continue
            kind = owner.tag.split("}")[-1]
            comment = props.find("{*}Comment")
            if comment is None or comment.text or kind in seen:
                continue
            seen.add(kind)
            changed = changed.replace("<Comment/>", comment_xml)
        if changed != body:
            # Повторная нормализация убрала бы явные значения двоичного хранения.
            path.write_bytes(textio.encode_xml(changed))

    ref = "Constant.Константа_UpdateDBCfg"
    link = dict(inner=values.fragment("choice_parameter_link", name="Отбор.Владелец",
                                      path=ref, change="Clear"))
    by_type = dict(inner=values.fragment("type_link", path=ref, item="0"))
    for kind in ("Constant", "CommonAttribute"):
        path = root / (kind + "s") / (kind + "_Base.xml")
        text = xmlwrite.write_in_properties(path.read_text(encoding="utf-8-sig"),
                                           "ChoiceParameterLinks", link)
        textio.write_xml(path, xmlwrite.write_in_properties(text, "LinkByType", by_type))
    field = min(root.glob("ExternalDataSources/*/Cubes/*/DimensionTables/*.xml"))
    text = field.read_text(encoding="utf-8-sig")
    if "<ChoiceParameterLinks/>" not in text:
        raise ValueError(field)
    textio.write_xml(field, text.replace("<ChoiceParameterLinks/>",
                                         xmlwrite.element("ChoiceParameterLinks", link), 1))
    form = min(root.glob("DataProcessors/*/Forms/*.xml"))
    textio.write_xml(form, xmlwrite.write_in_properties(
        form.read_text(encoding="utf-8-sig"), "ExtendedPresentation", values.local("Образец")))


def root_specs():
    from xgen import values
    from xgen.cases import configuration
    from xgen.model.xdto import XDToModel

    model = XDToModel.from_source(version())
    with values.use_all_values(True), versioning.use_model(model):
        return {c["name"]: c["overrides"] for c in configuration.specs(model, limit=None, bodies=False)}


def filled_root(src, cases, specs, indices, profile=None, rename=None):
    """Общие адресаты позволяют проверить несколько разных свойств в одном корне."""
    from xgen import textio, values
    from xgen.cases import variants

    changes = [item for i in indices for item in specs[cases[i]["name"]]]
    if profile:
        changes.extend([
            {"property": "Synonym", "value": values.local("Образец")},
            {"property": "Content", "value": values.item("Constant.Константа_Конфигурация")},
            {"property": "RequiredMobileApplicationPermissions", "value": {"inner": profile["permission"]}},
        ])
    path = src / "Configuration.xml"
    text = values.apply_overrides(path.read_text(encoding="utf-8-sig"), changes)
    for source, target in (rename or {}).items():
        text = variants.use_alias(text, target, {target: source})
    textio.write_xml(path, text)


def prepare_small(roots, root):
    doc = json.loads((roots / "_manifest.json").read_text(encoding="utf-8"))
    profile = versioning.sample_profile()
    cases = doc["cases"]
    if [len(cases), len(doc["extensions"])] != profile["root_counts"]:
        raise ValueError("Изменился состав вариантов корня")
    selected = [cases[i] for i in profile["cases"]]
    specs = root_specs()
    small = root / "small"
    refused = {(r["property"], r["value"]) for r in profile.get("variant_refusals", ())
               if r["area"] == "md" and r["type"] == "Configuration"}
    batch = selected + doc["extensions"] + [cases[profile["standalone"]]]
    for index, case in enumerate(batch):
        # Сохраняем номер пробы и при отказе в середине списка.
        if (case["property"], case["value"]) in refused:
            continue
        src = small / f"{index:02}" / "src"
        copytree(roots / case["name"], src)
        if index == len(selected) + len(doc["extensions"]):
            filled_root(src, cases, specs, profile["filled"], profile)
        elif index < len(selected):
            key = str(profile["cases"][index])
            group = profile.get("groups", {}).get(key)
            rename = profile.get("rename", {}).get(key)
            if group or rename:
                filled_root(src, cases, specs, group or [], rename=rename)

    if profile.get("resilience"):
        from xgen.cases import sample_extensions
        from xgen.model.xdto import XDToModel

        sample_extensions.build(small, XDToModel.from_source(version()), profile["resilience"], len(batch))


def run_small(root, data):
    work = root / "small-db"
    work.mkdir()
    pair = databases(work, data)
    for folder in sorted((root / "small").iterdir()):
        xml = ET.parse(folder / "src/Configuration.xml")
        props = xml.find("./{*}Configuration/{*}Properties")
        extension = None
        if props.find("{*}ConfigurationExtensionPurpose") is not None:
            extension = props.findtext("{*}Name")
        cycle(folder, pair, data, extension)


def form_controls(root, rows, mode):
    """Одинаковые владельцы и UUID форм. Меняем только проверяемое свойство."""
    from xgen import textio, values, xmlwrite
    from xgen.commands import combine
    from xgen.model.xdto import XDToModel

    dst = root / mode / "src"
    objects, probes = [], []
    for row in rows:
        if row["area"] != "form" or row["verdict"] not in (
                "lost", "omitted, default not in the model"):
            continue
        kind, prop = row["type"], row["property"]
        pair, relative = row["place"].split("/", 1)
        path = Path(relative)
        if pair != "1" or path.parts[0] != "Catalogs":
            raise ValueError(row["place"])
        owner = Path(*path.parts[:2])
        objects.append(("Catalog", owner.name))
        copytree(root / "src" / owner, dst / owner)
        copyfile(root / "src" / owner.with_suffix(".xml"), dst / owner.with_suffix(".xml"))
        form = (dst / path).parents[1].with_suffix(".xml")
        uid = ET.parse(form).find("{*}Form").get("uuid")
        other = next((item["value"] for item in rows if item["type"] == kind
                      and item["area"] == "form" and item["property"] == prop
                      and item["value"] and item["verdict"] == "written"), "")
        probes.append((kind, prop, row["value"], other, uid + ".0"))
        if mode != "full":
            text = (dst / path).read_text(encoding="utf-8-sig")
            (start, end), = xmlwrite.blocks(text, prop)
            value = xmlwrite.element(prop, values.text(other)) if other and mode == "other" else ""
            textio.write_xml(dst / path, text[:start] + value + text[end:])
    combine._configuration(dst, objects, XDToModel.from_source(version()), versioning.current())
    return probes


def prove(root, data, rows):
    """Записать SHA-256 распакованных тел форм, без служебных записей контейнера."""
    from xgen import cf
    from xgen.cf import container

    db = root / "controls"
    native(root, db, data, "create")
    bodies = []
    for mode in ("full", "bare", "other"):
        probes = form_controls(root, rows, mode)
        folder = root / mode
        native(folder, db, data, "import", folder / "src")
        native(folder, db, data, "save", folder / "sample.cf")
        bodies.append(cf.parse_file(str(folder / "sample.cf")))
    # В большом CF оглавление занимает несколько страниц. Ссылки на следующую
    # страницу отсчитываются от начала контейнера после префикса.
    raw = (root / "sample.cf").read_bytes()
    fmt, offset = cf.detect_format(raw)
    main = container._parse_container(raw[offset:], fmt, 0)
    with (root / "controls.csv").open("x", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(["type", "property", "value", "control", "body", "full", "bare", "other"])
        for probe in probes:
            if main[probe[-1]] != bodies[0][probe[-1]]:
                raise RuntimeError("Контроль отличается от основной формы " + probe[-1])
            full, bare, other = (tree[probe[-1]] for tree in bodies)
            writer.writerow([*probe, *(hashlib.sha256(body).hexdigest() for body in (full, bare, other))])
            if full != bare or (probe[3] and full == other):
                raise RuntimeError(f"Не подтвердилась проверка тела формы для {probe[0]}.{probe[1]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dst", type=Path)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--version", default=VERSION, help="Сборка платформы")
    args = parser.parse_args()
    try:
        profile = profile_for(args.version)
    except ValueError as error:
        parser.error(str(error))
    with versioning.use_sample(profile):
        build(args.dst.resolve(), args.data.resolve())


def build(root, data):
    platform.ibcmd(version())
    root.mkdir(parents=True)
    generate(root / "src", "all", "--include-default", "--bodies")
    fill_examples(root / "src")
    generate(root / "roots", "Configuration")
    prepare_small(root / "roots", root)
    work = root / "main"
    work.mkdir()
    cycle(root, databases(work, data), data)
    run_small(root, data)
    trees = [root, *sorted((root / "small").iterdir())]
    if versioning.sample_profile().get("zero_config_version_suffix"):
        independent_exports(root, trees, data)
    rows = check(root, trees)
    pack(root, trees)
    prove(root, data, rows)


if __name__ == "__main__":
    main()
