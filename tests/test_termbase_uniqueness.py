import pytest

from backend.enums import ApplicableDirection as AD
from backend.enums import TranslationDirection as TD
from backend.termbase import (
    TermConflictError,
    TermDraft,
    create_term,
    find_conflicts,
    normalize_key,
    update_term,
)


def d(zh, en, direction, ref=None, note=None):
    return TermDraft(zh=zh, en=en, applicable_direction=direction, ref=ref, note=note)


@pytest.mark.parametrize(
    ("draft", "existing", "expected"),
    [
        pytest.param(
            d("受试者编号", "Subject ID", AD.en2zh),
            d("受试者号", "Subject ID", AD.both, ref=1),
            [(TD.en2zh, "Subject ID")],
            id="双向与仅英译中同英文冲突",
        ),
        pytest.param(
            d("不良事件", "AE", AD.zh2en),
            d("不良事件", "Adverse Event", AD.both, ref=1),
            [(TD.zh2en, "不良事件")],
            id="双向与仅中译英同中文冲突",
        ),
        pytest.param(
            d("不良事件", "AE", AD.zh2en),
            d("不良事件", "Adverse Event", AD.en2zh, ref=1),
            [],
            id="仅英译中与仅中译英同中文不冲突",
        ),
        pytest.param(
            d("受试者 ID", "Adverse", AD.zh2en),
            d("受试者 ID", "Subject ID", AD.zh2en, ref=1),
            [(TD.zh2en, "受试者 ID")],
            id="仅中译英之间同中文冲突",
        ),
        pytest.param(
            d("受试者编号", "Subject  ID ", AD.en2zh),
            d("受试者号", "subject id", AD.en2zh, ref=1),
            [(TD.en2zh, "Subject  ID")],
            id="大小写与多余空白视为相同",
        ),
        pytest.param(
            d("受试者编号", "Subject ID", AD.both),
            d("受试者编号", "Subject ID", AD.both, ref=1),
            [(TD.en2zh, "Subject ID"), (TD.zh2en, "受试者编号")],
            id="双向与双向两侧都冲突",
        ),
        pytest.param(
            d("受试者编号", "Subject Number", AD.en2zh),
            d("受试者编号", "Subject ID", AD.en2zh, ref=1),
            [],
            id="仅英译中之间只比较英文",
        ),
    ],
)
def test_find_conflicts_against_existing(draft, existing, expected):
    conflicts = find_conflicts([draft], [existing])
    assert [(c.direction, c.source_text) for c in conflicts] == expected
    for c in conflicts:
        assert c.other_is_term
        assert c.other_ref == 1
        assert (c.other_zh, c.other_en) == (existing.zh, existing.en)


def test_normalize_key():
    assert normalize_key("  Subject \t ID\n") == "subject id"
    assert normalize_key("Subject  ID ") == normalize_key("subject id")


def test_conflicts_between_drafts_in_same_batch():
    drafts = [
        d("不良事件", "Adverse Event", AD.both, ref=2),
        d("受试者编号", "Subject ID", AD.both, ref=3),
        d("不良反应", "adverse  event", AD.en2zh, ref=4),
        d("不良事件", "AE", AD.zh2en, ref=5),
    ]
    conflicts = find_conflicts(drafts, [])
    assert [(c.ref, c.direction, c.other_ref, c.other_is_term) for c in conflicts] == [
        (4, TD.en2zh, 2, False),
        (5, TD.zh2en, 2, False),
    ]


def test_update_excludes_self(session):
    term = create_term(session, None, d("受试者编号", "Subject ID", AD.both))
    other = create_term(session, None, d("访视日期", "Visit Date", AD.both))

    updated = update_term(session, None, term.id, d("受试者编号", "subject  id", AD.both, note="改大小写"))
    assert updated.en == "subject  id"
    assert updated.note == "改大小写"

    with pytest.raises(TermConflictError) as exc_info:
        update_term(session, None, other.id, d("受试者编号", "Visit Date", AD.both))
    (conflict,) = exc_info.value.conflicts
    assert conflict.direction is TD.zh2en
    assert conflict.other_ref == term.id
