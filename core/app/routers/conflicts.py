import json
from uuid import UUID

from fastapi import APIRouter, HTTPException

from ..db import pool
from ..models import Conflict, ResolveRequest
from .atoms import hydrate_conflict

router = APIRouter(prefix="/api/conflicts", tags=["conflicts"])


@router.get("")
async def list_conflicts(scope: str | None = None, status: str = "open") -> list[Conflict]:
    sql = "SELECT * FROM conflicts WHERE 1=1"
    params: list = []
    if scope:
        params.append(scope)
        sql += f" AND scope = ${len(params)}"
    if status != "all":
        params.append(status)
        sql += f" AND status = ${len(params)}"
    sql += " ORDER BY detected_at DESC"

    async with pool().acquire() as conn:
        rows = await conn.fetch(sql, *params)
        return [await hydrate_conflict(conn, r) for r in rows]


@router.post("/{conflict_id}/resolve")
async def resolve(conflict_id: UUID, req: ResolveRequest) -> dict:
    async with pool().acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow("SELECT * FROM conflicts WHERE id=$1", conflict_id)
            if row is None:
                raise HTTPException(404, "no such conflict")
            if row["status"] != "open":
                raise HTTPException(409, f"conflict already {row['status']}")

            a_id, b_id = row["atom_a_id"], row["atom_b_id"]
            winner_id = None

            if req.resolution == "dismiss":
                # Not a real disagreement. The incumbent keeps standing; the
                # challenger is retired rather than left dangling as 'proposed'.
                await _set_status(conn, b_id, "superseded")
                winner_id = a_id

            elif req.resolution == "pick_a":
                await _set_status(conn, b_id, "superseded")
                winner_id = a_id

            elif req.resolution == "pick_b":
                # Retire the incumbent BEFORE promoting the challenger, or the
                # partial unique index rejects the second active row.
                await _set_status(conn, a_id, "superseded")
                await _set_status(conn, b_id, "active")
                winner_id = b_id

            elif req.resolution == "merge":
                if not req.merged_value:
                    raise HTTPException(400, "resolution=merge requires merged_value")
                a = await conn.fetchrow("SELECT * FROM context_atoms WHERE id=$1", a_id)
                await _set_status(conn, a_id, "superseded")
                await _set_status(conn, b_id, "superseded")
                merged = await conn.fetchrow(
                    """INSERT INTO context_atoms
                           (type, subject, value, status, confidence, author, scope,
                            source_ref, version, parent_id)
                       VALUES ($1,$2,$3,'active','human_confirmed',$4,$5,$6,$7,$8)
                       RETURNING *""",
                    a["type"], a["subject"], req.merged_value, req.resolved_by,
                    a["scope"], a["source_ref"], a["version"] + 1, a_id,
                )
                winner_id = merged["id"]

            await conn.execute(
                """UPDATE conflicts
                   SET status = $2, resolved_at = now(),
                       resolution = COALESCE(resolution, '{}'::jsonb) || $3::jsonb
                   WHERE id = $1""",
                conflict_id,
                "dismissed" if req.resolution == "dismiss" else "resolved",
                json.dumps(
                    {
                        "winner_id": str(winner_id),
                        "choice": req.resolution,
                        "reason": req.reason,
                        "resolved_by": req.resolved_by,
                    }
                ),
            )

            winner = await conn.fetchrow("SELECT * FROM context_atoms WHERE id=$1", winner_id)

    return {"conflict_id": str(conflict_id), "resolution": req.resolution, "winner": dict(winner)}


async def _set_status(conn, atom_id, status: str) -> None:
    await conn.execute(
        "UPDATE context_atoms SET status=$2, updated_at=now() WHERE id=$1", atom_id, status
    )
