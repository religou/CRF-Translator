import csv

from backend.enums import TranslationDirection
from backend.models import Term
from backend.snapshot import snapshot_rows, write_snapshot_csv


def term(id, zh, en, direction):
    return Term(id=id, zh=zh, en=en, applicable_direction=direction)


TERMS = [
    term(3, "访视日期", "Visit Date", "zh2en"),
    term(1, "受试者编号", "Subject ID", "both"),
    term(2, "不良事件", "Adverse Event", "en2zh"),
]


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.reader(f))


def test_en2zh_rows():
    assert snapshot_rows(TERMS, TranslationDirection.en2zh) == [
        ("Subject ID", "受试者编号", "zh"),
        ("Adverse Event", "不良事件", "zh"),
    ]


def test_zh2en_rows():
    assert snapshot_rows(TERMS, TranslationDirection.zh2en) == [
        ("受试者编号", "Subject ID", "en"),
        ("访视日期", "Visit Date", "en"),
    ]


def test_csv_escapes_commas_and_quotes(tmp_path):
    path = tmp_path / "snap.csv"
    rows = [('Dose, "mg/kg"', "剂量，“毫克/千克”", "zh")]
    write_snapshot_csv(path, rows)
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    assert read_csv(path) == [["source", "target", "tgt_lng"], ['Dose, "mg/kg"', "剂量，“毫克/千克”", "zh"]]


def test_empty_termbase_writes_header_only(tmp_path):
    path = tmp_path / "sub" / "snap.csv"
    write_snapshot_csv(path, snapshot_rows([], TranslationDirection.en2zh))
    assert read_csv(path) == [["source", "target", "tgt_lng"]]
