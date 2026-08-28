"""Session log -> ContextAtoms, via whatever model .env points at."""

import logging
import re

from ..config import settings
from ..llm import complete, parse_json_block
from ..models import ProposedAtom

log = logging.getLogger(__name__)

EXTRACTION_PROMPT = """You are analyzing a developer's AI agent session to extract structured context.

Session scope: {scope}
Session author: {author}

Extract every decision, assumption, constraint, interface definition, task
completion, and open question from this session.

For each item produce an object with:
- type: decision | assumption | constraint | interface | task_state | open_question
- subject: a namespaced key (e.g. "auth.strategy", "db.schema.users")
- value: the actual content, precise and complete
- confidence: exactly the string "human_confirmed" if the developer explicitly
  confirmed it, otherwise exactly the string "agent_asserted"
- depends_on_subjects: list of subjects this depends on (may be empty)

Rules for `subject` — read these twice, they are the whole system:
- The subject names the QUESTION, never the ANSWER. Write
  "checkout.payment_provider", NOT "checkout.stripe". If you encode the choice
  in the key, a teammate who chose PayPal writes a different key, the two never
  meet, and their disagreement is silently lost. This is the single worst thing
  you can do here.
- Same rule for storage, libraries, hosts, formats: "cart.storage" not
  "cart.redis"; "db.migrations.tool" not "db.alembic".
- Lowercase, dot-separated, module.component.aspect. Prefer the shortest
  obvious name: "auth.strategy", not "authentication.strategy.chosen".
- Two people describing the same concern must land on the same subject.
- One subject per distinct concern. Never bundle two decisions into one atom.

Other rules:
- If the developer explicitly decided something, type=decision.
- If the agent assumed something without confirmation, type=assumption.
- Interfaces should carry the signature, endpoint or schema.
- task_state says what was done and what remains.
- open_question captures unresolved debates and TODOs.

Hard limits on what you may emit:
- Extract ONLY what this transcript actually states. If the transcript is
  silent on something, emit nothing for it. Silence is not a finding.
- NEVER write a value that describes an absence — "not discussed", "not
  implemented", "no X was mentioned", "unknown". Omit the atom instead. An
  absence atom will be read as a contradiction of a teammate's real work.
- `value` is the claim itself. Do not editorialise about who asserted it, how
  confident you are, or whether a human confirmed it — that is what the
  `confidence` field is for.
{vocabulary}
Session transcript:
{session_log}

Respond with JSON only, in the form {{"atoms": [...]}}. No commentary."""

_SUBJECT_OK = re.compile(r"[^a-z0-9._]+")

VALID_CONFIDENCE = {"agent_asserted", "human_confirmed", "team_agreed"}
ATOM_FIELDS = {"type", "subject", "value", "confidence", "depends_on_subjects"}


def normalize_subject(subject: str) -> str:
    s = subject.strip().lower().replace("/", ".").replace(" ", "_").replace("-", "_")
    s = _SUBJECT_OK.sub("", s)
    s = re.sub(r"\.+", ".", s).strip(".")
    return s or "unknown"


def _vocabulary_hint(known_subjects: list[str]) -> str:
    """Feed existing subjects back to the extractor.

    This is the answer to §10.4 of the architecture doc. If every agent invents
    its own key, conflicts are never detected — "auth.method" and
    "authentication.strategy" simply coexist. Showing the extractor what the
    scope already uses makes it converge on the established name.
    """
    if not known_subjects:
        return ""
    listed = "\n".join(f"  - {s}" for s in sorted(known_subjects)[:80])
    return (
        "\nThis scope already uses the subjects below. They are a NAMING GUIDE, "
        "not a checklist. If something you found in the transcript is about one "
        "of these concerns, reuse that exact subject verbatim. If the transcript "
        "says nothing about a listed subject, emit nothing for it — do not "
        "acknowledge it, do not report it as missing.\n" + listed + "\n"
    )


async def extract_atoms(
    scope: str, author: str, session_log: str, known_subjects: list[str] | None = None
) -> list[ProposedAtom]:
    prompt = EXTRACTION_PROMPT.format(
        scope=scope,
        author=author,
        session_log=session_log,
        vocabulary=_vocabulary_hint(known_subjects or []),
    )

    raw = await complete(prompt, settings.extraction_model)
    parsed = parse_json_block(raw)
    items = parsed.get("atoms", []) if isinstance(parsed, dict) else parsed

    atoms: list[ProposedAtom] = []
    seen: set[str] = set()

    for item in items:
        if not isinstance(item, dict):
            continue
        # Weaker models routinely write confidence as a number or an invented
        # label. That is metadata; losing an entire decision over it is a bad
        # trade, so coerce rather than reject.
        if item.get("confidence") not in VALID_CONFIDENCE:
            item["confidence"] = "agent_asserted"
        item.pop("id", None)

        try:
            atom = ProposedAtom(**{k: v for k, v in item.items() if k in ATOM_FIELDS})
        except Exception as exc:  # one malformed atom shouldn't sink the batch
            log.warning("dropping malformed extracted atom %r: %s", item, exc)
            continue

        atom.subject = normalize_subject(atom.subject)
        atom.depends_on_subjects = [
            normalize_subject(d) for d in atom.depends_on_subjects if isinstance(d, str)
        ]

        # Within one session, the last statement about a subject wins.
        if atom.subject in seen:
            atoms = [a for a in atoms if a.subject != atom.subject]
        seen.add(atom.subject)
        atoms.append(atom)

    return atoms
