/**
 * Atoms go back to the agent as prose, not JSON.
 *
 * §10.3 of the architecture doc asks whether agents actually *use* pulled
 * context. A wall of JSON is something a model has to decode before it can
 * reason; grouped markdown it can just read. Conflicts lead, because an agent
 * about to act on a disputed decision needs to know that first.
 */
import type { Atom, Conflict, PullResult } from "./types.js";

const HEADINGS: Record<string, string> = {
  decision: "Decisions",
  constraint: "Constraints",
  interface: "Interfaces",
  assumption: "Assumptions (unconfirmed)",
  task_state: "Task state",
  open_question: "Open questions",
};

const ORDER = ["decision", "constraint", "interface", "assumption", "task_state", "open_question"];

function confidenceMark(atom: Atom): string {
  if (atom.confidence === "team_agreed") return " *(team agreed)*";
  if (atom.confidence === "human_confirmed") return " *(human confirmed)*";
  return "";
}

export function renderConflicts(conflicts: Conflict[]): string {
  if (conflicts.length === 0) return "";
  const lines = [`## ⚠️ ${conflicts.length} unresolved conflict(s) — treat these subjects as undecided\n`];
  for (const c of conflicts) {
    lines.push(`**${c.subject}**`);
    lines.push(`- A (${c.atom_a.author}, currently standing): ${c.atom_a.value}`);
    lines.push(`- B (${c.atom_b.author}, proposed): ${c.atom_b.value}`);
    if (c.reason) lines.push(`- detector: ${c.reason}`);
    lines.push(`- resolve with: context_resolve conflict_id="${c.id}"`);
    lines.push("");
  }
  return lines.join("\n");
}

export function renderPull(result: PullResult, scope: string): string {
  const parts: string[] = [`# Shared context for \`${scope}\`\n`];

  const conflicts = renderConflicts(result.open_conflicts);
  if (conflicts) parts.push(conflicts);

  if (result.atoms.length === 0) {
    parts.push("_No atoms yet for this scope. You are the first one here._");
    return parts.join("\n");
  }

  const grouped = new Map<string, Atom[]>();
  for (const atom of result.atoms) {
    const list = grouped.get(atom.type) ?? [];
    list.push(atom);
    grouped.set(atom.type, list);
  }

  for (const type of ORDER) {
    const atoms = grouped.get(type);
    if (!atoms?.length) continue;
    parts.push(`## ${HEADINGS[type] ?? type}\n`);
    for (const atom of atoms) {
      parts.push(`- **${atom.subject}** — ${atom.value}${confidenceMark(atom)}  \n  <sub>${atom.author}, v${atom.version}</sub>`);
    }
    parts.push("");
  }

  parts.push(`---\n_${result.atoms.length} atoms. Base commit \`${result.last_commit ?? "none"}\` — pass it as base_commit when you propose, so a concurrent push doesn't get silently overwritten._`);
  return parts.join("\n");
}

export function renderPropose(result: ProposeResult, scope: string): string {
  const parts = [`# Proposed to \`${scope}\` — commit \`${result.commit_id}\`\n`, `${result.message}\n`];

  if (result.merged.length) {
    parts.push("## Merged");
    for (const a of result.merged) parts.push(`- ${a.type} **${a.subject}** — ${a.value}`);
    parts.push("");
  }
  if (result.superseded.length) {
    parts.push("## Superseded");
    for (const a of result.superseded) parts.push(`- **${a.subject}** — ${a.value}`);
    parts.push("");
  }
  if (result.unchanged.length) {
    parts.push(`_${result.unchanged.length} atom(s) already matched the shared context._\n`);
  }
  if (result.conflicts.length) {
    parts.push(renderConflicts(result.conflicts));
    parts.push("**Your proposals on these subjects are NOT in effect.** The existing values still stand until someone resolves each conflict.");
  }
  return parts.join("\n");
}
