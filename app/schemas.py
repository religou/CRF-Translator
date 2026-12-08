"""请求与响应模型。"""

from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.enums import ApplicableDirection
from app.models import Term
from app.termbase import Conflict, TermDraft


class TermIn(BaseModel):
    zh: str = Field(max_length=500)
    en: str = Field(max_length=500)
    applicable_direction: ApplicableDirection = ApplicableDirection.both
    note: str | None = Field(default=None, max_length=1000)

    @field_validator("zh", "en")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("不能为空")
        return value

    def to_draft(self, ref: int | None = None) -> TermDraft:
        return TermDraft(
            zh=self.zh,
            en=self.en,
            applicable_direction=self.applicable_direction,
            ref=ref,
            note=self.note,
        )


class TermOut(BaseModel):
    id: int
    zh: str
    en: str
    applicable_direction: ApplicableDirection
    applicable_direction_label: str
    note: str | None
    updated_at: datetime

    @classmethod
    def from_term(cls, term: Term) -> "TermOut":
        direction = ApplicableDirection(term.applicable_direction)
        return cls(
            id=term.id,
            zh=term.zh,
            en=term.en,
            applicable_direction=direction,
            applicable_direction_label=direction.label,
            note=term.note,
            updated_at=term.updated_at,
        )


class ConflictWith(BaseModel):
    """冲突对象：术语库中的已有术语（term_id）或导入文件中的另一行（row）。"""

    row: int | None = None
    term_id: int | None = None
    zh: str
    en: str


class ConflictOut(BaseModel):
    direction: str
    direction_label: str
    source_text: str
    row: int | None = None
    term_id: int | None = None
    conflict_with: ConflictWith

    @classmethod
    def from_conflict(
        cls, conflict: Conflict, *, row: int | None = None, term_id: int | None = None
    ) -> "ConflictOut":
        if conflict.other_is_term:
            other = ConflictWith(term_id=conflict.other_ref, zh=conflict.other_zh, en=conflict.other_en)
        else:
            other = ConflictWith(row=conflict.other_ref, zh=conflict.other_zh, en=conflict.other_en)
        return cls(
            direction=conflict.direction.value,
            direction_label=conflict.direction.label,
            source_text=conflict.source_text,
            row=row,
            term_id=term_id,
            conflict_with=other,
        )


class Page[T](BaseModel):
    items: list[T]
    total: int
