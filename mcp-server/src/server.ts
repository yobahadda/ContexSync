import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";

import { api, qs } from "./api-client.js";
import { renderPropose, renderPull } from "./render.js";
import type { ProposeResult, PullResult } from "./types.js";

const ATOM_TYPES = [
  "decision",
  "assumption",
  "constraint",
  "interface",
  "task_state",
  "open_question",
] as const;

// Underscores, not dots. MCP clients namespace tool names into identifiers
// (Claude Code exposes this as mcp__contextsync__context_pull), and a dot in
// the name doesn't survive that intact everywhere.
export function buildServer(): McpServer {
  const server = new McpServer({ name: "contextsync", version: "0.1.0" });

  server.registerTool(
    "context_pull",
    {
      title: "Pull shared context",
      description:
        "Get the team's current shared context for a scope before you start work: " +
        "decisions, constraints, interfaces, assumptions, open questions, and any " +
        "unresolved conflicts. Call this at the START of a task.",
      inputSchema: {
        scope: z.string().describe('e.g. "feature:checkout", "branch:feature/auth", "repo:myapp"'),
        types: z.array(z.enum(ATOM_TYPES)).optional().describe("filter to these atom types"),
        related_to: z.string().optional().describe('subject prefix, e.g. "auth" or "checkout.*"'),
        since: z.string().optional().describe("ISO timestamp — only atoms newer than this"),
        include_deps: z.boolean().optional().default(true).describe("topologically sort by dependency"),
      },
    },
    async ({ scope, types, related_to, since, include_deps }) => {
      const result = await api.get<PullResult>(
        `/api/atoms${qs({ scope, types, related_to, since, include_deps })}`
      );
      return { content: [{ type: "text", text: renderPull(result, scope) }] };
    }
  );

  server.registerTool(
    "context_propose",
    {
      title: "Propose context from this session",
      description:
        "Push what you learned back to the team's shared context. Pass `atoms` if you " +
        "can structure them yourself (preferred — it's cheaper and more accurate), or " +
        "`session_log` to have the server extract them. Call this when you FINISH a task. " +
        "Pass base_commit from your last context_pull so a concurrent push is caught.",
      inputSchema: {
        scope: z.string(),
        author: z.string().describe('e.g. "alice" or "alice:claude-code"'),
        atoms: z
          .array(
            z.object({
              type: z.enum(ATOM_TYPES),
              subject: z
                .string()
                .describe(
                  "namespaced key, module.component.aspect — REUSE the exact subject " +
                    "from context_pull if one already covers this concern"
                ),
              value: z.string(),
              confidence: z
                .enum(["agent_asserted", "human_confirmed", "team_agreed"])
                .optional()
                .default("agent_asserted"),
              depends_on_subjects: z.array(z.string()).optional().default([]),
            })
          )
          .optional(),
        session_log: z.string().optional().describe("raw transcript; server extracts atoms from it"),
        source_ref: z.string().optional().describe("link back to the session that produced this"),
        base_commit: z.string().optional(),
        message: z.string().optional().describe("commit message; auto-generated if omitted"),
      },
    },
    async (args) => {
      const result = await api.post<ProposeResult>("/api/atoms/propose", args);
      return { content: [{ type: "text", text: renderPropose(result, args.scope) }] };
    }
  );

  server.registerTool(
    "context_status",
    {
      title: "Scope overview",
      description: "Quick health check on a scope: atom counts, open conflicts, last commit.",
      inputSchema: { scope: z.string() },
    },
    async ({ scope }) => {
      const s = await api.get<Record<string, any>>(
        `/api/scopes/${encodeURIComponent(scope)}/status`
      );
      const byType = Object.entries(s.by_type ?? {})
        .map(([k, v]) => `  ${k}: ${v}`)
        .join("\n");
      const text = [
        `# \`${scope}\``,
        `${s.total_atoms} active atoms`,
        byType,
        `open conflicts: ${s.open_conflicts}`,
        `open questions: ${s.open_questions}`,
        `contributors: ${(s.active_contributors ?? []).join(", ") || "none"}`,
        s.last_commit
          ? `last commit: ${s.last_commit.id} by ${s.last_commit.author} — ${s.last_commit.message}`
          : "no commits yet",
      ].join("\n");
      return { content: [{ type: "text", text }] };
    }
  );

  server.registerTool(
    "context_resolve",
    {
      title: "Resolve a conflict",
      description:
        "Settle an open conflict. Ask the human which side wins before calling this — " +
        "a resolution is a decision on the team's behalf, not yours to make alone.",
      inputSchema: {
        conflict_id: z.string(),
        resolution: z.enum(["pick_a", "pick_b", "merge", "dismiss"]),
        merged_value: z.string().optional().describe("required when resolution is 'merge'"),
        reason: z.string().optional(),
        resolved_by: z.string().optional().default("agent"),
      },
    },
    async ({ conflict_id, ...body }) => {
      const result = await api.post<Record<string, any>>(
        `/api/conflicts/${conflict_id}/resolve`,
        body
      );
      const w = result.winner;
      return {
        content: [
          {
            type: "text",
            text: `Resolved via ${result.resolution}.\n**${w.subject}** is now: ${w.value}`,
          },
        ],
      };
    }
  );

  return server;
}
