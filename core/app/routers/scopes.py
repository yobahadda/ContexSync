from fastapi import APIRouter

from ..db import pool
from ..models import ScopeStatus

router = APIRouter(prefix="/api", tags=["scopes"])


@router.get("/scopes")
async def list_scopes() -> list[dict]:
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            """SELECT scope,
                      count(*) FILTER (WHERE status='active') AS active_atoms,
                      max(updated_at) AS last_activity
               FROM context_atoms GROUP BY scope ORDER BY last_activity DESC"""
        )
    return [dict(r) for r in rows]


@router.get("/scopes/{scope:path}/status", response_model=ScopeStatus)
async def scope_status(scope: str) -> ScopeStatus:
    async with pool().acquire() as conn:
        by_type = await conn.fetch(
            """SELECT type, count(*) AS n FROM context_atoms
               WHERE scope=$1 AND status='active' GROUP BY type""",
            scope,
        )
        total = sum(r["n"] for r in by_type)
        open_conflicts = await conn.fetchval(
            "SELECT count(*) FROM conflicts WHERE scope=$1 AND status='open'", scope
        )
        head = await conn.fetchrow(
            """SELECT id, author, message, created_at FROM context_commits
               WHERE scope=$1 ORDER BY created_at DESC LIMIT 1""",
            scope,
        )
        contributors = await conn.fetch(
            "SELECT DISTINCT author FROM context_atoms WHERE scope=$1", scope
        )

    counts = {r["type"]: r["n"] for r in by_type}
    return ScopeStatus(
        scope=scope,
        total_atoms=total,
        by_type=counts,
        open_conflicts=open_conflicts or 0,
        open_questions=counts.get("open_question", 0),
        last_commit=dict(head) if head else None,
        active_contributors=[r["author"] for r in contributors],
    )
