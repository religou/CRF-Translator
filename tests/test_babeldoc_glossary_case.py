"""用 babeldoc 自己的 Glossary 读取我们生成的术语快照，验证英文术语匹配不区分大小写。"""

from babeldoc.glossary import Glossary

from backend.enums import TranslationDirection
from backend.models import Term
from backend.snapshot import snapshot_rows, write_snapshot_csv

TERMS = [
    Term(id=1, zh="知情同意签署日期", en="Informed Consent Date", applicable_direction="both"),
    Term(id=2, zh="受试者识别号", en="subject id", applicable_direction="en2zh"),
]


def test_en2zh_match_is_case_insensitive(tmp_path):
    path = tmp_path / "job-1.csv"
    write_snapshot_csv(path, snapshot_rows(TERMS, [], TranslationDirection.en2zh))
    glossary = Glossary.from_csv(path, target_lang_out="zh")

    assert glossary.get_active_entries_for_text("INFORMED CONSENT DATE") == [
        ("Informed Consent Date", "知情同意签署日期")
    ]
    assert glossary.get_active_entries_for_text("informed consent date") == [
        ("Informed Consent Date", "知情同意签署日期")
    ]
    assert glossary.get_active_entries_for_text("Subject ID: ____") == [("subject id", "受试者识别号")]


def test_zh2en_chinese_source_matches(tmp_path):
    path = tmp_path / "job-2.csv"
    write_snapshot_csv(path, snapshot_rows(TERMS, [], TranslationDirection.zh2en))
    glossary = Glossary.from_csv(path, target_lang_out="en")

    assert glossary.get_active_entries_for_text("请填写知情同意签署日期：") == [
        ("知情同意签署日期", "Informed Consent Date")
    ]
    assert glossary.get_active_entries_for_text("受试者识别号") == []
