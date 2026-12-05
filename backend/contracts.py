from typing import Literal

from pydantic import BaseModel, Field


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class TicketInput(BaseModel):
    summary: str = Field(min_length=1, max_length=180)
    description: str = Field(default="", max_length=5000)
    logs: str = Field(default="", max_length=3000)
    service: Literal["storefront", "checkout", "payments", "inventory", "orders"]
    environment: Literal["production", "staging"] = "production"
    impact: int = Field(ge=1, le=3)
    urgency: int = Field(ge=1, le=3)
    tier: int = Field(default=1, ge=1, le=3)


class TicketEdit(TicketInput):
    version: int = Field(ge=1)


class TicketAction(BaseModel):
    version: int = Field(ge=1)
    kind: Literal["start", "resolve", "close", "reopen", "comment", "assign", "escalate"]
    note: str = Field(default="", max_length=3000)
    assignee: int | None = None
    tier: int | None = Field(default=None, ge=1, le=3)


class Revision(BaseModel):
    version: int = Field(ge=1)


class Review(Revision):
    decision: Literal["accept", "edit", "reject", "more_evidence"]
    note: str = Field(default="", max_length=3000)


class Document(BaseModel):
    document_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    version: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=180)
    kind: Literal["runbook", "incident", "change", "log"]
    service: Literal["storefront", "checkout", "payments", "inventory", "orders"]
    environment: Literal["production", "staging"] = "production"
    source: str = Field(min_length=1, max_length=160)
    occurred_at: str = Field(max_length=40)
    content: str = Field(min_length=1, max_length=16000)
    min_tier: int = Field(default=1, ge=1, le=3)
    outage: str | None = Field(default=None, max_length=100)
