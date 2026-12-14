from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class CollectionRequest(BaseModel):
    conversation_id: str | None = Field(default=None, min_length=1, max_length=36)
    client_turn_id: str | None = Field(default=None, min_length=1, max_length=96)
    topic: str = Field(min_length=2, max_length=200)
    count: int = Field(default=10, ge=1, le=20)
    language: Literal["zh", "en", "all"] = "zh"
    purpose: str = Field(default="", max_length=300)
    time_range: Literal["", "all", "day", "week", "month", "year"] = ""
    material_type: Literal["all", "article", "paper", "technical", "faq"] = "all"
    topic_ids: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("topic", "purpose", mode="before")
    @classmethod
    def trim(cls, value):
        return value.strip() if isinstance(value, str) else value


class ImportRequest(BaseModel):
    material_ids: list[str] = Field(min_length=1, max_length=20)


class ConversationRequest(BaseModel):
    title: str = Field(default="新对话", max_length=200)


class ChatRequest(BaseModel):
    conversation_id: str | None = None
    scope: Literal["all", "topics", "documents"] = "all"
    topic_ids: list[str] = Field(default_factory=list, max_length=30)
    document_ids: list[str] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def valid_scope(self):
        if self.scope == "topics" and not self.topic_ids:
            raise ValueError("请选择问答主题，空选择不会扩大为全部资料")
        if self.scope == "documents" and not self.document_ids:
            raise ValueError("请选择问答文档，空选择不会扩大为全部资料")
        return self
    question: str = Field(min_length=1, max_length=3000)

    @field_validator("question", mode="before")
    @classmethod
    def trim(cls, value):
        return value.strip() if isinstance(value, str) else value


class TopicRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    parent_id: str | None = None
    aliases: list[str] = Field(default_factory=list, max_length=12)

    @field_validator("name", mode="before")
    @classmethod
    def trim_name(cls, value):
        return value.strip() if isinstance(value, str) else value


class MaterialUpdate(BaseModel):
    qa_confirmed: bool = False
    content_type: Literal["article", "paper", "technical", "faq", "table", "unknown"] | None = None
    parser_id: Literal["general", "paper", "manual", "qa"] | None = None
    topic_ids: list[str] | None = Field(default=None, max_length=20)


class DocumentTopicsRequest(BaseModel):
    topic_ids: list[str] = Field(default_factory=list, max_length=30)


class DocumentReviewRequest(BaseModel):
    content_type: Literal["article", "paper", "technical", "faq", "table", "unknown"] | None = None
    published_at: str | None = Field(default=None, max_length=80)

    @field_validator("published_at")
    @classmethod
    def valid_date(cls, value):
        if value is not None:
            from datetime import datetime
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        return value
