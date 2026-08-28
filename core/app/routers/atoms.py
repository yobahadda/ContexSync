import json
from datetime import datetime
from uuid import UUID

import asyncpg
from fastapi import APIRouter, HTTPException, Query

from ..db import pool
from ..models import (
    Atom, Conflict, ExtractRequest, ProposeRequest, ProposeResponse, ProposedAtom,
)
from ..services import merge_engine
from ..services.extraction import extract_atoms, normalize_subject

router = APIRouter(prefix="/api/atoms", tags=["atoms"])


def _atom(row: asyncpg.Record) -> Atom:
    return Atom(**dict(row))


async def hydrate_conflict(conn, row) -> Conflict:
    a = await conn.fetchrow("SELECT * FROM context_atoms WHERE id=$1", row["atom_a_id"])
    b = await conn.fetchrow("SELECT * FROM context_atoms WHERE id=$1", row["atom_b_id"])
    res = row["resolution"]
    if isinstance(res, str):
        res = json.loads(res)
    return Conflict(
        id=row["id"], subject=row["subject"], scope=row["scope"],
        atom_a=_atom(a), atom_b=_atom(b), tier=row["tier"], status=row["status"],
        reason=(res or {}).get("detection_reason"), detected_at=row["detected_at"],
    )


@router.post("/extract")
async def extract(req: ExtractRequest) -> list[ProposedAtom]:
    """Session log -> atoms, without touching the shared store. Lets you eyeball
    extraction quality before you trust it to merge."""
    async with pool().acquire() as conn:
        known = await merge_engine.known_subjects(conn, req.scope)
    return await extract_atoms(req.scope, req.author, req.session_log, known)


@router.post("/propose", response_model=ProposeResponse)
async def propose(req: ProposeRequest) -> ProposeResponse:
    if not req.atoms and not req.session_log:
        raise HTTPException(400, "provide either `atoms` or `session_log`")

    async with pool().acquire() as conn:
        async with conn.transaction():
            if req.base_commit is not None:
                head = await conn.fetchrow(
                    "SELECT id FROM context_commits WHERE scope=$1 ORDER BY created_at DESC LIMIT 1",
                    req.scope,
                )
                if head and head["id"] != req.base_commit:
                    raise HTTPException(
                        409,
                        f"scope moved on: head is {head['id']}, you based on "
                        f"{req.base_commit}. Pull and retry.",
                    )

            atoms = req.atoms
            if atoms is None:
                known = await merge_engine.known_subjects(conn, req.scope)
                atoms = await extract_atoms(req.scope, req.author, req.session_log, known)
            else:
                for a in atoms:
                    a.subject = normalize_subject(a.subject)
                    a.depends_on_subjects = [normalize_subject(d) for d in a.depends_on_subjects]

            commit, result = await merge_engine.process_propose(
                conn, scope=req.scope, author=req.author, atoms=atoms,
                source_ref=req.source_ref, message=req.message,
            )
            conflicts = [await hydrate_conflict(conn, c) for c in result.conflicts]

    return ProposeResponse(
        commit_id=commit["id"],
        message=commit["message"],
        merged=[_atom(r) for r in result.merged],
        superseded=[_atom(r) for r in result.superseded],
        unchanged=[_atom(r) for r in result.unchanged],
        conflicts=conflicts,
    )


def _topo_sort(atoms: list[dict], edges: list[tuple]) -> list[dict]:
    """Dependencies first, ties broken by creation order.

    The DAG is shallow by design (§8 of the architecture doc), so Kahn's
    algorithm over the in-memory result set is plenty. A cycle can't stall the
    response: whatever is left unvisited is appended in creation order.
    """
    by_id = {a["id"]: a for a in atoms}
    indeg = {i: 0 for i in by_id}
    children: dict = {i: [] for i in by_id}

    for atom_id, dep_id in edges:
        if atom_id in by_id and dep_id in by_id:
            children[dep_id].append(atom_id)
            indeg[atom_id] += 1

    ready = sorted([i for i, d in indeg.items() if d == 0], key=lambda i: by_id[i]["created_at"])
    out = []
    while ready:
        current = ready.pop(0)
        out.append(by_id[current])
        for child in children[current]:
            indeg[child] -= 1
            if indeg[child] == 0:
                ready.append(child)
        ready.sort(key=lambda i: by_id[i]["created_at"])

    seen = {a["id"] for a in out}
    out.extend(a for a in atoms if a["id"] not in seen)
    return out


@router.get("")
async def list_atoms(
    scope: str,
    types: list[str] | None = Query(None),
    related_to: str | None = None,
    status: str = "active",
    since: datetime | None = None,
    include_deps: bool = True,
) -> dict:
    clauses = ["scope = $1"]
    params: list = [scope]

    if status != "all":
        params.append(status)
        clauses.append(f"status = ${len(params)}")
    if types:
        params.append(types)
        clauses.append(f"type = ANY(${len(params)})")
    if related_to:
        params.append(normalize_subject(related_to.rstrip("*.")) + "%")
        clauses.append(f"subject LIKE ${len(params)}")
    if since:
        params.append(since)
        clauses.append(f"created_at > ${len(params)}")

    sql = f"SELECT * FROM context_atoms WHERE {' AND '.join(clauses)} ORDER BY created_at"

    async with pool().acquire() as conn:
        rows = [dict(r) for r in await conn.fetch(sql, *params)]

        if include_deps and rows:
            ids = [r["id"] for r in rows]
            edges = await conn.fetch(
                "SELECT atom_id, depends_on_id FROM atom_dependencies WHERE atom_id = ANY($1)", ids
            )
            rows = _topo_sort(rows, [(e["atom_id"], e["depends_on_id"]) for e in edges])

        open_rows = await conn.fetch(
            "SELECT * FROM conflicts WHERE scope=$1 AND status='open' ORDER BY detected_at", scope
        )
        conflicts = [await hydrate_conflict(conn, c) for c in open_rows]
        head = await conn.fetchrow(
            "SELECT id FROM context_commits WHERE scope=$1 ORDER BY created_at DESC LIMIT 1", scope
        )

    return {
        "atoms": [Atom(**r) for r in rows],
        "open_conflicts": conflicts,
        "last_commit": head["id"] if head else None,
    }


@router.get("/{atom_id}")
async def get_atom(atom_id: UUID) -> dict:
    async with pool().acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM context_atoms WHERE id=$1", atom_id)
        if row is None:
            raise HTTPException(404, "no such atom")

        history = await conn.fetch(
            """WITH RECURSIVE chain AS (
                   SELECT * FROM context_atoms WHERE id = $1
                   UNION ALL
                   SELECT a.* FROM context_atoms a JOIN chain c ON a.id = c.parent_id
               ) SELECT * FROM chain ORDER BY version""",
            atom_id,
        )
        deps = await conn.fetch(
            """SELECT a.*, d.relation FROM atom_dependencies d
               JOIN context_atoms a ON a.id = d.depends_on_id WHERE d.atom_id = $1""",
            atom_id,
        )

    return {
        "atom": _atom(row),
        "history": [_atom(h) for h in history],
        "depends_on": [
            {
                "relation": d["relation"],
                "atom": Atom(**{k: v for k, v in d.items() if k != "relation"}),
            }
            for d in deps
        ],
    }
