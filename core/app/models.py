from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

AtomType = Literal[
    "decision", "assumption", "constraint", "interface", "task_state", "open_question"
]
AtomStatus = Literal["proposed", "active", "superseded", "deprecated"]
Confidence = Literal["agent_asserted", "human_confirmed", "team_agreed"]
Relation = Literal["requires", "informs", "supersedes"]


class ProposedAtom(BaseModel):
    """An atom as it arrives from an agent or the extractor — no identity yet."""

    type: AtomType
    subject: str
    value: str
    confidence: Confidence = "agent_asserted"
    depends_on_subjects: list[str] = Field(default_factory=list)


class Atom(BaseModel):
    id: UUID
    type: AtomType
    subject: str
    value: str
    status: AtomStatus
    confidence: Confidence
    author: str
    scope: str
    source_ref: str | None = None
    version: int
    parent_id: UUID | None = None
    commit_id: UUID | None = None
    created_at: datetime
    updated_at: datetime


class Conflict(BaseModel):
    id: UUID
    subject: str
    scope: str
    atom_a: Atom
    atom_b: Atom
    tier: int
    status: str
    reason: str | None = None
    detected_at: datetime


class ExtractRequest(BaseModel):
    scope: str
    author: str
    session_log: str


class ProposeRequest(BaseModel):
    scope: str
    author: str
    atoms: list[ProposedAtom] | None = None
    session_log: str | None = None
    source_ref: str | None = None
    base_commit: UUID | None = None
    message: str | None = None


class ProposeResponse(BaseModel):
    commit_id: UUID
    message: str
    merged: list[Atom]
    superseded: list[Atom]
    unchanged: list[Atom]
    conflicts: list[Conflict]


class ResolveRequest(BaseModel):
    resolution: Literal["pick_a", "pick_b", "merge", "dismiss"]
    merged_value: str | None = None
    reason: str | None = None
    resolved_by: str = "human"


class ScopeStatus(BaseModel):
    scope: str
    total_atoms: int
    by_type: dict[str, int]
    open_conflicts: int
    open_questions: int
    last_commit: dict | None
    active_contributors: list[str]
