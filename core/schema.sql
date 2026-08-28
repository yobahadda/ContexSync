-- ContextSync schema. Idempotent: re-applied on every core startup.
-- Order matters: context_atoms carries an FK to context_commits.

CREATE TABLE IF NOT EXISTS context_commits (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    author          TEXT NOT NULL,
    scope           TEXT NOT NULL,
    message         TEXT,
    atom_ids        UUID[] NOT NULL DEFAULT '{}',
    parent_commit   UUID REFERENCES context_commits(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS context_atoms (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    type            TEXT NOT NULL CHECK (type IN (
                        'decision', 'assumption', 'constraint',
                        'interface', 'task_state', 'open_question')),
    subject         TEXT NOT NULL,
    value           TEXT NOT NULL,

    status          TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN (
                        'proposed', 'active', 'superseded', 'deprecated')),
    confidence      TEXT NOT NULL DEFAULT 'agent_asserted' CHECK (confidence IN (
                        'agent_asserted', 'human_confirmed', 'team_agreed')),

    author          TEXT NOT NULL,
    scope           TEXT NOT NULL,
    source_ref      TEXT,

    version         INTEGER NOT NULL DEFAULT 1,
    parent_id       UUID REFERENCES context_atoms(id),
    commit_id       UUID REFERENCES context_commits(id),

    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The load-bearing index. Conflict detection is one lookup against this,
-- and it makes "two active atoms for the same subject" unrepresentable.
CREATE UNIQUE INDEX IF NOT EXISTS idx_atoms_active_subject
    ON context_atoms(scope, subject)
    WHERE status = 'active';

CREATE INDEX IF NOT EXISTS idx_atoms_scope   ON context_atoms(scope);
CREATE INDEX IF NOT EXISTS idx_atoms_type    ON context_atoms(type);
CREATE INDEX IF NOT EXISTS idx_atoms_author  ON context_atoms(author);
CREATE INDEX IF NOT EXISTS idx_atoms_commit  ON context_atoms(commit_id);

CREATE TABLE IF NOT EXISTS atom_dependencies (
    atom_id         UUID NOT NULL REFERENCES context_atoms(id) ON DELETE CASCADE,
    depends_on_id   UUID NOT NULL REFERENCES context_atoms(id) ON DELETE CASCADE,
    relation        TEXT NOT NULL DEFAULT 'requires' CHECK (relation IN (
                        'requires', 'informs', 'supersedes')),
    PRIMARY KEY (atom_id, depends_on_id)
);

CREATE INDEX IF NOT EXISTS idx_deps_depends_on ON atom_dependencies(depends_on_id);

CREATE TABLE IF NOT EXISTS conflicts (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    subject         TEXT NOT NULL,
    scope           TEXT NOT NULL,
    atom_a_id       UUID NOT NULL REFERENCES context_atoms(id),
    atom_b_id       UUID NOT NULL REFERENCES context_atoms(id),
    tier            INTEGER NOT NULL CHECK (tier IN (2, 3)),
    status          TEXT NOT NULL DEFAULT 'open' CHECK (status IN (
                        'open', 'resolved', 'dismissed')),
    resolution      JSONB,
    detected_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at     TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_conflicts_open ON conflicts(scope) WHERE status = 'open';
