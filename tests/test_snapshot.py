import csv

from backend.enums import TranslationDirection
from backend.models import Term
from backend.snapshot import snapshot_rows, write_snapshot_csv


def term(id, zh, en, direction, project_id=None):
    return Term(id=id, zh=zh, en=en, applicable_direction=direction, project_id=project_id)


GLOBAL = [
    term(3, "访视日期", "Visit Date", "zh2en"),
    term(1, "受试者编号", "Subject ID", "both"),
    term(2, "不良事件", "Adverse Event", "en2zh"),
]


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.reader(f))


def test_en2zh_rows():
    assert snapshot_rows(GLOBAL, [], TranslationDirection.en2zh) == [
        ("Subject ID", "受试者编号", "zh", "global"),
        ("Adverse Event", "不良事件", "zh", "global"),
    ]


def test_zh2en_rows():
    assert snapshot_rows(GLOBAL, [], TranslationDirection.zh2en) == [
        ("受试者编号", "Subject ID", "en", "global"),
        ("访视日期", "Visit Date", "en", "global"),
    ]


def test_project_terms_override_global_with_same_source():
    project = [
        # 原文大小写、空白不同也算同一原文
        term(10, "受试者识别号", "subject  id", "both", project_id=1),
        # 只在中译英生效，不影响英译中的 Adverse Event
        term(11, "不良事件（AE）", "AE", "zh2en", project_id=1),
    ]
    assert snapshot_rows(GLOBAL, project, TranslationDirection.en2zh) == [
        ("subject  id", "受试者识别号", "zh", "project"),
        ("Adverse Event", "不良事件", "zh", "global"),
    ]
    assert snapshot_rows(GLOBAL, project, TranslationDirection.zh2en) == [
        ("受试者识别号", "subject  id", "en", "project"),
        ("不良事件（AE）", "AE", "en", "project"),
        ("受试者编号", "Subject ID", "en", "global"),
        ("访视日期", "Visit Date", "en", "global"),
    ]


def test_csv_escapes_commas_and_quotes(tmp_path):
    path = tmp_path / "snap.csv"
    rows = [('Dose, "mg/kg"', "剂量，“毫克/千克”", "zh", "global")]
    write_snapshot_csv(path, rows)
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    assert read_csv(path) == [
        ["source", "target", "tgt_lng", "termbase"],
        ['Dose, "mg/kg"', "剂量，“毫克/千克”", "zh", "global"],
    ]


def test_empty_termbase_writes_header_only(tmp_path):
    path = tmp_path / "sub" / "snap.csv"
    write_snapshot_csv(path, snapshot_rows([], [], TranslationDirection.en2zh))
    assert read_csv(path) == [["source", "target", "tgt_lng", "termbase"]]


def test_study_name_comes_first_and_overrides_same_source():
    project = [term(10, "研究（项目）", "a study", "both", project_id=1), term(11, "访视", "Visit", "both", project_id=1)]
    glob = [term(1, "研究（全局）", "A  Study", "both"), term(2, "受试者编号", "Subject ID", "both")]
    assert snapshot_rows(glob, project, TranslationDirection.en2zh, ("A Study", "一项研究")) == [
        ("A Study", "一项研究", "zh", "study_name"),
        ("Visit", "访视", "zh", "project"),
        ("Subject ID", "受试者编号", "zh", "global"),
    ]
