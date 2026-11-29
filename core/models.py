from typing import Literal
from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict

Category = Literal['technical','billing','connection','equipment','commercial','operator','other']
Action = Literal['clarify','collect','answer','answer_general','friendly_redirect','refuse_sensitive','handoff','unknown']

class Fact(BaseModel):
    model_config = ConfigDict(extra='forbid')
    category: Category
    key: str = Field(max_length=40)
    value: str = Field(min_length=1,max_length=500)
    evidence: str = Field(min_length=1,max_length=1000)
class Correction(BaseModel):
    model_config = ConfigDict(extra='forbid')
    category: Category
    key: str = Field(max_length=40)
    value: str = Field(min_length=1,max_length=500)
    evidence: str = Field(min_length=1,max_length=1000)
class Need(BaseModel):
    model_config = ConfigDict(extra='forbid')
    category: Category
    summary: str = Field(min_length=1,max_length=500)
    evidence: str = Field(min_length=1,max_length=1000)

class Analysis(BaseModel):
    model_config = ConfigDict(extra='forbid')
    intents: list[Category] = Field(default_factory=list,max_length=7)
    confidence: float = Field(ge=0,le=1)
    action_confidence: float = Field(default=0,ge=0,le=1)
    action: Action = 'unknown'
    selected_category: Category | None = None
    facts: list[Fact] = Field(default_factory=list,max_length=25)
    corrections: list[Correction] = Field(default_factory=list,max_length=10)
    new_needs: list[Need] = Field(default_factory=list,max_length=7)
    problem_status: Literal['unknown','collecting','diagnosing','resolved','unresolved','needs_handoff','cancelled'] = 'unknown'
    answer_id: str | None = None
    # Informational only: Core never speaks arbitrary model output.
    suggested_reply: str | None = Field(default=None,max_length=1000)
    source_ids: list[str] = Field(default_factory=list,max_length=10)

class VoiceEvent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    event_id: str = Field(min_length=1,max_length=128)
    call_id: str = Field(min_length=1,max_length=128)
    type: Literal['call.started','speech.final','speech.interrupted','call.ended','handoff.connected','handoff.failed']
    text: str | None = Field(default=None,max_length=4000)
    request_id: str | None = Field(default=None,max_length=128)
    caller_phone: str | None = Field(default=None,max_length=40)

class StatusUpdate(BaseModel):
    status: Literal['in_progress','waiting_callback','waiting_resolution','resolved','failed','cancelled']
    note: str = Field(min_length=1,max_length=4000)

class Review(BaseModel):
    target: Literal['ai','employee']
    comment: str = Field(min_length=1,max_length=2000)
    turn_id: str | None = None

class RuleDraft(BaseModel):
    category: Category
    required_fact: str
    reason: str = Field(min_length=1,max_length=1000)
    review_id: str | None = None

class DemoVerification(BaseModel):
    model_config = ConfigDict(extra='forbid')
    contract_id: str = Field(min_length=1,max_length=80)

class CallbackSchedule(BaseModel):
    model_config = ConfigDict(extra='forbid')
    scheduled_at: datetime
    note: str = Field(min_length=1,max_length=1000)

class EmployeeTurn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    event_id: str = Field(min_length=1,max_length=128)
    speaker: Literal['employee','client']
    text: str = Field(min_length=1,max_length=4000)
