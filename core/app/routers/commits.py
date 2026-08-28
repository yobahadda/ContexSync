from uuid import UUID

from fastapi import APIRouter, HTTPException

from ..db import pool

router = APIRouter(prefix="/api/commits", tags=["commits"])


@router.get("")
async def list_commits(scope: str, limit: int = 50) -> list[dict]:
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            """SELECT c.*, cardinality(c.atom_ids) AS atom_count
               FROM context_commits c WHERE scope=$1
               ORDER BY created_at DESC LIMIT $2""",
            scope, limit,
        )
    return [dict(r) for r in rows]


@router.get("/{commit_id}")
async def get_commit(commit_id: UUID) -> dict:
    async with pool().acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM context_commits WHERE id=$1", commit_id)
        if row is None:
            raise HTTPException(404, "no such commit")
        atoms = await conn.fetch(
            "SELECT * FROM context_atoms WHERE commit_id=$1 ORDER BY created_at", commit_id
        )
    return {"commit": dict(row), "atoms": [dict(a) for a in atoms]}
