"""The three-tier merge.

Tier 1  no active atom for (scope, subject), or values identical -> auto-merge
Tier 2  values disagree, but a deterministic rule picks a winner
Tier 3  values disagree and no rule applies -> ask a model whether they really
        contradict; if they do, open a conflict for a human

A cleanly merged atom becomes `active`. A losing atom is written as
`superseded` so the history survives. An atom in a tier-3 conflict is written
as `proposed` and the incumbent stays `active` — the shared context always has
exactly one current answer per subject, even while a conflict is open. The
partial unique index enforces that.
"""

import json
import logging
from dataclasses import dataclass, field

import asyncpg

from ..config import settings
from ..llm import LLMError, complete
from ..models import ProposedAtom

log = logging.getLogger(__name__)

CONFIDENCE_RANK = {"agent_asserted": 0, "human_confirmed": 1, "team_agreed": 2}


@dataclass
class MergeResult:
    merged: list[asyncpg.Record] = field(default_factory=list)
    superseded: list[asyncpg.Record] = field(default_factory=list)
    unchanged: list[asyncpg.Record] = field(default_factory=list)
    conflicts: list[asyncpg.Record] = field(default_factory=list)


def scope_authority(scope: str) -> int:
    """repo-level statements outrank feature-level, which outrank branch-level."""
    prefix = scope.split(":", 1)[0] if ":" in scope else ""
    return {"repo": 3, "feature": 2, "branch": 1}.get(prefix, 0)


def try_auto_resolve(existing: asyncpg.Record, incoming: ProposedAtom, scope: str) -> str | None:
    """Tier 2. Returns 'incoming', 'existing', or None if no rule applies."""

    a_conf = CONFIDENCE_RANK[existing["confidence"]]
    b_conf = CONFIDENCE_RANK[incoming.confidence]
    if a_conf != b_conf:
        return "existing" if a_conf > b_conf else "incoming"

    a_scope = scope_authority(existing["scope"])
    b_scope = scope_authority(scope)
    if a_scope != b_scope:
        return "existing" if a_scope > b_scope else "incoming"

    # task_state is a progress report, not a claim about the world. The newest
    # report is simply the truth; two of them are never in conflict.
    if existing["type"] == "task_state" and incoming.type == "task_state":
        return "incoming"

    return None


CLASSIFIER_PROMPT = """Two developers each answered the same question — "{subject}" — and gave different text.

Answer A: {a}

Answer B: {b}

Is B the SAME answer as A, merely worded differently? Or is it a DIFFERENT answer?

- Rewording, extra detail, a different level of specificity, or added rationale
  for the same underlying choice -> SAME
- Any difference in the actual choice — a different tool, provider, library,
  storage engine, format, threshold, or approach — is DIFFERENT, even if the
  two could in principle coexist. Two people building different things is
  exactly what we need to catch.
- If you are unsure, answer DIFFERENT.

Respond with exactly "SAME" or "DIFFERENT" followed by a one-sentence reason."""


async def semantic_conflict_check(subject: str, a: str, b: str) -> tuple[bool, str]:
    """Tier 3. Returns (is_conflict, reason)."""
    prompt = CLASSIFIER_PROMPT.format(subject=subject, a=a, b=b)
    try:
        raw = (await complete(prompt, settings.classifier_model, max_tokens=200)).strip()
    except LLMError as exc:
        # Fail closed: an unreachable classifier must not silently overwrite
        # someone's decision. Surface it as a conflict for a human instead.
        log.warning("classifier unavailable, defaulting to CONFLICT: %s", exc)
        return True, f"classifier unavailable ({exc})"

    # Default to conflict. A false positive costs a human five seconds; a false
    # negative silently destroys a teammate's decision. The burden of proof is
    # on "these are the same answer", not on "these disagree".
    is_same = raw.upper().lstrip("*# ").startswith("SAME")
    return (not is_same), raw


# ── persistence helpers ────────────────────────────────────────────────────


async def _insert_atom(
    conn: asyncpg.Connection,
    atom: ProposedAtom,
    *,
    scope: str,
    author: str,
    status: str,
    commit_id,
    source_ref: str | None,
    version: int = 1,
    parent_id=None,
) -> asyncpg.Record:
    return await conn.fetchrow(
        """
        INSERT INTO context_atoms
            (type, subject, value, status, confidence, author, scope,
             source_ref, version, parent_id, commit_id)
        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)
        RETURNING *
        """,
        atom.type, atom.subject, atom.value, status, atom.confidence,
        author, scope, source_ref, version, parent_id, commit_id,
    )


async def _retire(conn: asyncpg.Connection, atom_id, status: str = "superseded") -> asyncpg.Record:
    return await conn.fetchrow(
        "UPDATE context_atoms SET status=$2, updated_at=now() WHERE id=$1 RETURNING *",
        atom_id, status,
    )


async def known_subjects(conn: asyncpg.Connection, scope: str) -> list[str]:
    rows = await conn.fetch(
        "SELECT DISTINCT subject FROM context_atoms WHERE scope=$1 AND status='active'", scope
    )
    return [r["subject"] for r in rows]


# ── the pipeline ───────────────────────────────────────────────────────────


async def process_propose(
    conn: asyncpg.Connection,
    *,
    scope: str,
    author: str,
    atoms: list[ProposedAtom],
    source_ref: str | None = None,
    message: str | None = None,
) -> tuple[asyncpg.Record, MergeResult]:

    result = MergeResult()

    parent = await conn.fetchrow(
        "SELECT id FROM context_commits WHERE scope=$1 ORDER BY created_at DESC LIMIT 1", scope
    )
    commit = await conn.fetchrow(
        """INSERT INTO context_commits (author, scope, message, parent_commit)
           VALUES ($1,$2,$3,$4) RETURNING *""",
        author, scope, message, parent["id"] if parent else None,
    )

    subject_to_id: dict[str, object] = {}

    for atom in atoms:
        existing = await conn.fetchrow(
            "SELECT * FROM context_atoms WHERE scope=$1 AND subject=$2 AND status='active'",
            scope, atom.subject,
        )

        # ── Tier 1 ──────────────────────────────────────────────────────
        if existing is None:
            row = await _insert_atom(
                conn, atom, scope=scope, author=author, status="active",
                commit_id=commit["id"], source_ref=source_ref,
            )
            result.merged.append(row)
            subject_to_id[atom.subject] = row["id"]
            continue

        if existing["value"].strip() == atom.value.strip():
            result.unchanged.append(existing)
            subject_to_id[atom.subject] = existing["id"]
            continue

        # ── Tier 2 ──────────────────────────────────────────────────────
        winner = try_auto_resolve(existing, atom, scope)

        if winner == "existing":
            row = await _insert_atom(
                conn, atom, scope=scope, author=author, status="superseded",
                commit_id=commit["id"], source_ref=source_ref,
            )
            result.superseded.append(row)
            subject_to_id[atom.subject] = existing["id"]
            continue

        if winner == "incoming":
            old = await _retire(conn, existing["id"])
            row = await _insert_atom(
                conn, atom, scope=scope, author=author, status="active",
                commit_id=commit["id"], source_ref=source_ref,
                version=existing["version"] + 1, parent_id=existing["id"],
            )
            result.superseded.append(old)
            result.merged.append(row)
            subject_to_id[atom.subject] = row["id"]
            continue

        # ── Tier 3 ──────────────────────────────────────────────────────
        is_conflict, reason = await semantic_conflict_check(
            atom.subject, existing["value"], atom.value
        )

        if not is_conflict:
            # Same claim, different wording. Take the newer phrasing.
            old = await _retire(conn, existing["id"])
            row = await _insert_atom(
                conn, atom, scope=scope, author=author, status="active",
                commit_id=commit["id"], source_ref=source_ref,
                version=existing["version"] + 1, parent_id=existing["id"],
            )
            result.superseded.append(old)
            result.merged.append(row)
            subject_to_id[atom.subject] = row["id"]
            continue

        row = await _insert_atom(
            conn, atom, scope=scope, author=author, status="proposed",
            commit_id=commit["id"], source_ref=source_ref,
        )
        conflict = await conn.fetchrow(
            """INSERT INTO conflicts (subject, scope, atom_a_id, atom_b_id, tier, resolution)
               VALUES ($1,$2,$3,$4,3,$5) RETURNING *""",
            atom.subject, scope, existing["id"], row["id"],
            json.dumps({"detection_reason": reason}),
        )
        result.conflicts.append(conflict)
        subject_to_id[atom.subject] = existing["id"]

    await _link_dependencies(conn, scope, atoms, subject_to_id)

    touched = [r["id"] for r in result.merged + result.superseded]
    commit = await conn.fetchrow(
        "UPDATE context_commits SET atom_ids=$2, message=COALESCE(message,$3) WHERE id=$1 RETURNING *",
        commit["id"], touched, _autogen_message(result),
    )

    return commit, result


async def _link_dependencies(conn, scope, atoms, subject_to_id) -> None:
    for atom in atoms:
        src = subject_to_id.get(atom.subject)
        if src is None:
            continue
        for dep_subject in atom.depends_on_subjects:
            target = subject_to_id.get(dep_subject)
            if target is None:
                row = await conn.fetchrow(
                    "SELECT id FROM context_atoms WHERE scope=$1 AND subject=$2 AND status='active'",
                    scope, dep_subject,
                )
                target = row["id"] if row else None
            if target is None or target == src:
                continue
            await conn.execute(
                """INSERT INTO atom_dependencies (atom_id, depends_on_id, relation)
                   VALUES ($1,$2,'requires') ON CONFLICT DO NOTHING""",
                src, target,
            )


def _autogen_message(result: MergeResult) -> str:
    bits = []
    if result.merged:
        bits.append(f"{len(result.merged)} merged")
    if result.superseded:
        bits.append(f"{len(result.superseded)} superseded")
    if result.conflicts:
        bits.append(f"{len(result.conflicts)} conflicts")
    if result.unchanged:
        bits.append(f"{len(result.unchanged)} unchanged")
    return ", ".join(bits) or "no changes"
