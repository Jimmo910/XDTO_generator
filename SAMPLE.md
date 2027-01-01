# Образец для 8.3.27.2214, XML 2.20

В общей конфигурации 48 видов метаданных и 4 425 форм для проверки свойств.
Её исходные XML покрывают 6 486 вариантов из 6 551. Остальные 65 задают
свойства корня. У одной конфигурации, например, может быть только один
режим совместимости.

Платформа приняла все 65 наборов. После загрузки CF и CFE обе выгрузки
совпали по путям и SHA-256 всех 31 026 файлов. Два отчёта `variants.csv`
также совпали побайтово. [Результаты по видам](#результаты) приведены ниже.

## Сборка

Для каждого запуска нужны новые каталоги. Генератор читает XDTO из ресурсов
установленной платформы.

```bat
python -m xgen gen matrix --version 8.3.27.2214 --xml-version 2.20 --kind all --all-values --include-default --bodies --platform-cases --dst out/src
python -m xgen gen matrix --version 8.3.27.2214 --xml-version 2.20 --kind Configuration --all-values --platform-cases --dst roots
```

Вторая команда создаёт отдельные деревья. Для этого замера из
`roots/_manifest.json` взяты по порядку 43 элемента `cases`, которые добавляют
хотя бы одну пару или значение корня, и все 21 элемент `extensions`.
Нумерация начинается с нуля. Этот фрагмент воспроизводит выбор для указанной сборки.

```python
import json
import shutil
from pathlib import Path

m = json.loads(Path("roots/_manifest.json").read_text(encoding="utf-8"))
indices = [0, 3, 5, 8, 19, 21, 23, *range(83, 87), 102, 104, 105, 108,
           109, 111, 112, 114, 115, 117, 118, 119, *range(121, 140), 164]
cases = [m["cases"][i] for i in indices] + m["extensions"]
for i, case in enumerate(cases):
    shutil.copytree(Path("roots") / case["name"], f"out/small/{i:02}/src")
```

## Проверка через ibcmd

В примере для Windows `IBCMD` указывает на программу нужной сборки,
`DATA` — на общий служебный каталог, `DB1` и `DB2` — на две новые файловые базы.
Команды выполняются по очереди. В замере каждый процесс работал на одном
логическом процессоре с тайм-аутом 600 с. В примере ограничение по процессору
задано для [импорта](VARIANTS.md#общая-матрица).

```bat
set "D=%CD%\out"
"%IBCMD%" infobase create --create-database --locale=ru_RU --db-path="%DB1%" --data="%DATA%"
"%IBCMD%" infobase create --create-database --locale=ru_RU --db-path="%DB2%" --data="%DATA%"
start "" /wait /affinity 1 "%IBCMD%" infobase config import "%D%\src" --db-path="%DB1%" --data="%DATA%"
"%IBCMD%" infobase config export "%D%\native" --db-path="%DB1%" --data="%DATA%"
"%IBCMD%" infobase config save "%D%\sample.cf" --db-path="%DB1%" --data="%DATA%"
"%IBCMD%" infobase config load "%D%\sample.cf" --db-path="%DB2%" --data="%DATA%"
"%IBCMD%" infobase config export "%D%\again" --db-path="%DB2%" --data="%DATA%"
```

Для `out/small/00`…`63` цикл из пяти команд `config` повторяется с другим
`D` на отдельной паре баз. Для номеров 43–63 к каждой команде добавляется
`--extension=<имя из Properties/Name в Configuration.xml>`, файл — `sample.cfe`.

Счётчик сравнивает каждую выгрузку с исходниками. В этом замере
`out/refusals.csv` содержит только заголовок `area;type;property;value;message`.
Восемь отказов по составному типу поля внешнего источника перечислены
в `out/src/_manifest.json` в разделе `excluded`. У `Field.Type` проверяется
наличие свойства. Платформа приняла простые типы, поэтому отказа по всей паре нет.

```python
from pathlib import Path
from xgen.cli import main

root = Path("out")
refusals = root / "refusals.csv"
if not refusals.exists():
    refusals.write_text("area;type;property;value;message\n", encoding="utf-8")
trees = [root, *sorted((root / "small").iterdir())]
for export in ("native", "again"):
    args = ["coverage-variants", "--version", "8.3.27.2214",
            "--refusals", "out/refusals.csv", "--dst", f"check/{export}"]
    for tree in trees:
        args.extend(["--pair", str(tree / "src"), str(tree / export)])
    if main(args):
        raise SystemExit(2)

assert Path("check/native/variants.csv").read_bytes() == Path("check/again/variants.csv").read_bytes()
```

## Потери и замены

Ключ `--strict` возвращает код 1 из-за семи строк `lost`.
Счётчик ищет точное имя свойства. Поэтому пять значений со сменой имени
попадают в `lost`. Во всех пяти случаях значение сохранилось.

| Вход | Что вернула платформа | Повторная проверка |
|---|---|---|
| `CommonModule.Client` | `ClientOrdinaryApplication` для `true` и `false` | `ClientManagedApplication` переключили с `false` на `true` |
| `Configuration.SynchronousExtensionAndAddInCallUseMode` | `SynchronousPlatformExtensionAndAddInCallUseMode` для всех трёх значений | `DefaultRunMode` сменили с `ManagedApplication` на `Auto` |
| `InputField.MultipleValuesPicture` | Свойство исчезло | Вместо объекта справочника к полю формы документа привязали список значений и задали `StdPicture.AddListItem` |
| `UsualGroup.Representation=Line` | Свойство исчезло, как и для умолчания `WeakSeparation` | Группу перенесли с формы справочника на форму документа |

В `changed` попадают замены значений при том же имени свойства.

- У конфигурации и расширения режим совместимости `DontUse` вернулся как
  `Version8_3_8`. У `DatabaseTablespacesUseMode` значение `Use` сменилось на `DontUse`.
- У `Form`, `Page` и `UsualGroup` платформа заменила четыре значения `ChildrenAlign`
  у каждого типа. Например, `TitlesLeftDataRight` стало `ItemsRightTitlesLeft`.
- Для `UsualGroup.Representation` значения `GroupBox` и `Margin` стали
  `StrongSeparation` и `NormalSeparation`. У `InputField.MultipleValuePictureShape`
  значение `Square` стало `Rect`. Все замены форм перечислены в
  [профиле](data/forms_profile.json) в разделе `export_observations`.

Для `ActiveDocument` и `AddIn` проверены декларации макетов без тел.
Вердикт `default` означает, что платформа опустила свойство, а другое значение
того же свойства сохранила. Подробности и ограничения описаны в
[правилах подсчёта](README.md#какие-варианты-сохранила-платформа).

## Результаты

| Раздел | Пар | Значений | written | default | changed | lost | refused | not in the source |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Метаданные | 1176 | 1079 | 2243 | 4 | 3 | 5 | 0 | 0 |
| Формы | 1499 | 2797 | 3445 | 834 | 15 | 2 | 0 | 0 |
| Всего | 2675 | 3876 | 5688 | 838 | 18 | 7 | 0 | 0 |

<details>
<summary>Вердикты по видам метаданных и элементам форм</summary>

### Метаданные

| Тип | Пары | Значения | written | default | changed | lost | refused | not in the source |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| AccountingFlag | 26 | 25 | 51 | 0 | 0 | 0 | 0 | 0 |
| AccountingRegister | 17 | 13 | 30 | 0 | 0 | 0 | 0 | 0 |
| AccumulationRegister | 15 | 13 | 28 | 0 | 0 | 0 | 0 | 0 |
| AddressingAttribute | 29 | 30 | 59 | 0 | 0 | 0 | 0 | 0 |
| Attribute | 32 | 35 | 66 | 1 | 0 | 0 | 0 | 0 |
| Bot | 5 | 2 | 7 | 0 | 0 | 0 | 0 | 0 |
| BusinessProcess | 40 | 44 | 84 | 0 | 0 | 0 | 0 | 0 |
| CalculationRegister | 20 | 17 | 37 | 0 | 0 | 0 | 0 | 0 |
| Catalog | 54 | 61 | 115 | 0 | 0 | 0 | 0 | 0 |
| ChartOfAccounts | 46 | 45 | 91 | 0 | 0 | 0 | 0 | 0 |
| ChartOfCalculationTypes | 44 | 48 | 92 | 0 | 0 | 0 | 0 | 0 |
| ChartOfCharacteristicTypes | 50 | 51 | 101 | 0 | 0 | 0 | 0 | 0 |
| Column | 5 | 3 | 8 | 0 | 0 | 0 | 0 | 0 |
| Command | 12 | 11 | 23 | 0 | 0 | 0 | 0 | 0 |
| CommandGroup | 7 | 8 | 15 | 0 | 0 | 0 | 0 | 0 |
| CommonAttribute | 38 | 42 | 80 | 0 | 0 | 0 | 0 | 0 |
| CommonCommand | 13 | 13 | 26 | 0 | 0 | 0 | 0 | 0 |
| CommonForm | 9 | 6 | 15 | 0 | 0 | 0 | 0 | 0 |
| CommonModule | 11 | 19 | 28 | 0 | 0 | 2 | 0 | 0 |
| CommonPicture | 5 | 4 | 9 | 0 | 0 | 0 | 0 | 0 |
| CommonTemplate | 4 | 10 | 14 | 0 | 0 | 0 | 0 | 0 |
| Configuration | 59 | 77 | 128 | 2 | 3 | 3 | 0 | 0 |
| Constant | 30 | 29 | 59 | 0 | 0 | 0 | 0 | 0 |
| Cube | 14 | 4 | 18 | 0 | 0 | 0 | 0 | 0 |
| DataProcessor | 9 | 4 | 13 | 0 | 0 | 0 | 0 | 0 |
| DefinedType | 4 | 0 | 4 | 0 | 0 | 0 | 0 | 0 |
| Dimension | 41 | 45 | 86 | 0 | 0 | 0 | 0 | 0 |
| DimensionTable | 20 | 8 | 28 | 0 | 0 | 0 | 0 | 0 |
| Document | 46 | 54 | 100 | 0 | 0 | 0 | 0 | 0 |
| DocumentJournal | 12 | 4 | 16 | 0 | 0 | 0 | 0 | 0 |
| DocumentNumerator | 8 | 11 | 19 | 0 | 0 | 0 | 0 | 0 |
| Enum | 16 | 9 | 25 | 0 | 0 | 0 | 0 | 0 |
| EnumValue | 3 | 0 | 3 | 0 | 0 | 0 | 0 | 0 |
| EventSubscription | 6 | 0 | 6 | 0 | 0 | 0 | 0 | 0 |
| ExchangePlan | 40 | 42 | 82 | 0 | 0 | 0 | 0 | 0 |
| ExtDimensionAccountingFlag | 26 | 25 | 51 | 0 | 0 | 0 | 0 | 0 |
| ExternalDataSource | 4 | 3 | 7 | 0 | 0 | 0 | 0 | 0 |
| Field | 26 | 24 | 50 | 0 | 0 | 0 | 0 | 0 |
| FilterCriterion | 11 | 2 | 13 | 0 | 0 | 0 | 0 | 0 |
| Form | 7 | 4 | 11 | 0 | 0 | 0 | 0 | 0 |
| Function | 6 | 2 | 8 | 0 | 0 | 0 | 0 | 0 |
| FunctionalOption | 6 | 2 | 8 | 0 | 0 | 0 | 0 | 0 |
| FunctionalOptionsParameter | 4 | 0 | 4 | 0 | 0 | 0 | 0 | 0 |
| HTTPService | 6 | 3 | 9 | 0 | 0 | 0 | 0 | 0 |
| InformationRegister | 26 | 33 | 59 | 0 | 0 | 0 | 0 | 0 |
| IntegrationService | 4 | 0 | 4 | 0 | 0 | 0 | 0 | 0 |
| IntegrationServiceChannel | 7 | 4 | 11 | 0 | 0 | 0 | 0 | 0 |
| Interface | 4 | 2 | 6 | 0 | 0 | 0 | 0 | 0 |
| Language | 4 | 0 | 4 | 0 | 0 | 0 | 0 | 0 |
| Method | 5 | 18 | 23 | 0 | 0 | 0 | 0 | 0 |
| Operation | 8 | 7 | 15 | 0 | 0 | 0 | 0 | 0 |
| Parameter | 6 | 5 | 11 | 0 | 0 | 0 | 0 | 0 |
| Recalculation | 4 | 3 | 7 | 0 | 0 | 0 | 0 | 0 |
| Report | 15 | 4 | 19 | 0 | 0 | 0 | 0 | 0 |
| Resource | 34 | 34 | 67 | 1 | 0 | 0 | 0 | 0 |
| Role | 3 | 0 | 3 | 0 | 0 | 0 | 0 | 0 |
| ScheduledJob | 10 | 4 | 14 | 0 | 0 | 0 | 0 | 0 |
| Sequence | 7 | 5 | 12 | 0 | 0 | 0 | 0 | 0 |
| SessionParameter | 4 | 0 | 4 | 0 | 0 | 0 | 0 | 0 |
| SettingsStorage | 7 | 0 | 7 | 0 | 0 | 0 | 0 | 0 |
| Style | 3 | 0 | 3 | 0 | 0 | 0 | 0 | 0 |
| StyleItem | 5 | 3 | 8 | 0 | 0 | 0 | 0 | 0 |
| Subsystem | 9 | 6 | 15 | 0 | 0 | 0 | 0 | 0 |
| Table | 38 | 32 | 70 | 0 | 0 | 0 | 0 | 0 |
| TabularSection | 8 | 5 | 13 | 0 | 0 | 0 | 0 | 0 |
| Task | 43 | 41 | 84 | 0 | 0 | 0 | 0 | 0 |
| Template | 4 | 10 | 14 | 0 | 0 | 0 | 0 | 0 |
| URLTemplate | 4 | 0 | 4 | 0 | 0 | 0 | 0 | 0 |
| WSReference | 4 | 0 | 4 | 0 | 0 | 0 | 0 | 0 |
| WebService | 8 | 3 | 11 | 0 | 0 | 0 | 0 | 0 |
| WebSocketClient | 12 | 8 | 20 | 0 | 0 | 0 | 0 | 0 |
| XDTOPackage | 4 | 0 | 4 | 0 | 0 | 0 | 0 | 0 |
| Итого | 1176 | 1079 | 2243 | 4 | 3 | 5 | 0 | 0 |

### Элементы форм

| Тип | Пары | Значения | written | default | changed | lost | refused | not in the source |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| AutoCommandBar | 17 | 37 | 43 | 11 | 0 | 0 | 0 | 0 |
| Button | 35 | 69 | 84 | 20 | 0 | 0 | 0 | 0 |
| ButtonGroup | 17 | 38 | 44 | 11 | 0 | 0 | 0 | 0 |
| CalendarField | 55 | 90 | 115 | 30 | 0 | 0 | 0 | 0 |
| ChartField | 45 | 77 | 98 | 24 | 0 | 0 | 0 | 0 |
| CheckBoxField | 47 | 78 | 103 | 22 | 0 | 0 | 0 | 0 |
| ColumnGroup | 24 | 45 | 55 | 14 | 0 | 0 | 0 | 0 |
| CommandBar | 16 | 35 | 41 | 10 | 0 | 0 | 0 | 0 |
| ContextMenu | 16 | 33 | 39 | 10 | 0 | 0 | 0 | 0 |
| DendrogramField | 45 | 77 | 98 | 24 | 0 | 0 | 0 | 0 |
| Form | 40 | 112 | 123 | 25 | 4 | 0 | 0 | 0 |
| FormattedDocumentField | 50 | 80 | 105 | 25 | 0 | 0 | 0 | 0 |
| GanttChartField | 50 | 95 | 116 | 29 | 0 | 0 | 0 | 0 |
| GeographicalSchemaField | 47 | 80 | 102 | 25 | 0 | 0 | 0 | 0 |
| GraphicalSchemaField | 48 | 82 | 104 | 26 | 0 | 0 | 0 | 0 |
| HTMLDocumentField | 47 | 80 | 102 | 25 | 0 | 0 | 0 | 0 |
| InputField | 103 | 222 | 259 | 64 | 1 | 1 | 0 | 0 |
| LabelDecoration | 25 | 47 | 58 | 14 | 0 | 0 | 0 | 0 |
| LabelField | 53 | 87 | 113 | 27 | 0 | 0 | 0 | 0 |
| PDFDocumentField | 47 | 80 | 102 | 25 | 0 | 0 | 0 | 0 |
| Page | 28 | 76 | 82 | 18 | 4 | 0 | 0 | 0 |
| Pages | 17 | 41 | 47 | 11 | 0 | 0 | 0 | 0 |
| PeriodField | 47 | 77 | 100 | 24 | 0 | 0 | 0 | 0 |
| PictureDecoration | 29 | 55 | 67 | 17 | 0 | 0 | 0 | 0 |
| PictureField | 57 | 95 | 122 | 30 | 0 | 0 | 0 | 0 |
| PlannerField | 45 | 83 | 101 | 27 | 0 | 0 | 0 | 0 |
| Popup | 22 | 46 | 55 | 13 | 0 | 0 | 0 | 0 |
| ProgressBarField | 51 | 84 | 108 | 27 | 0 | 0 | 0 | 0 |
| RadioButtonField | 46 | 75 | 100 | 21 | 0 | 0 | 0 | 0 |
| SearchControlAddition | 17 | 30 | 39 | 8 | 0 | 0 | 0 | 0 |
| SearchStringAddition | 17 | 30 | 39 | 8 | 0 | 0 | 0 | 0 |
| SpreadSheetDocumentField | 58 | 107 | 129 | 36 | 0 | 0 | 0 | 0 |
| Table | 78 | 158 | 188 | 48 | 0 | 0 | 0 | 0 |
| TextDocumentField | 50 | 80 | 105 | 25 | 0 | 0 | 0 | 0 |
| TrackBarField | 53 | 83 | 110 | 26 | 0 | 0 | 0 | 0 |
| UsualGroup | 36 | 99 | 103 | 25 | 6 | 1 | 0 | 0 |
| ViewStatusAddition | 21 | 34 | 46 | 9 | 0 | 0 | 0 | 0 |
| Итого | 1499 | 2797 | 3445 | 834 | 15 | 2 | 0 | 0 |

</details>
