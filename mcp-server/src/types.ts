export interface Atom {
  id: string;
  type: string;
  subject: string;
  value: string;
  status: string;
  confidence: string;
  author: string;
  scope: string;
  version: number;
  created_at: string;
}

export interface Conflict {
  id: string;
  subject: string;
  scope: string;
  atom_a: Atom;
  atom_b: Atom;
  tier: number;
  status: string;
  reason?: string | null;
  detected_at: string;
}

export interface PullResult {
  atoms: Atom[];
  open_conflicts: Conflict[];
  last_commit: string | null;
}

export interface ProposeResult {
  commit_id: string;
  message: string;
  merged: Atom[];
  superseded: Atom[];
  unchanged: Atom[];
  conflicts: Conflict[];
}
