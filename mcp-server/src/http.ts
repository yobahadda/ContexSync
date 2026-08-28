import { StreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/streamableHttp.js";
import express from "express";

import { buildServer } from "./server.js";

const PORT = Number(process.env.PORT ?? 8081);

const app = express();
app.use(express.json({ limit: "10mb" }));

app.get("/health", (_req, res) => {
  res.json({ status: "ok", core: process.env.CORE_API_URL ?? "http://localhost:8000" });
});

/**
 * Stateless transport: a fresh server + transport per request, no session
 * table to keep in sync. ContextSync holds all its state in Postgres, so
 * there is nothing an MCP session would need to remember — and this way any
 * number of agents can hit one container without coordinating.
 */
app.post("/mcp", async (req, res) => {
  const server = buildServer();
  const transport = new StreamableHTTPServerTransport({ sessionIdGenerator: undefined });

  res.on("close", () => {
    transport.close();
    server.close();
  });

  try {
    await server.connect(transport);
    await transport.handleRequest(req, res, req.body);
  } catch (err) {
    console.error("mcp request failed:", err);
    if (!res.headersSent) {
      res.status(500).json({
        jsonrpc: "2.0",
        error: { code: -32603, message: String(err) },
        id: null,
      });
    }
  }
});

// Stateless mode has no server-initiated stream and no session to terminate.
const notAllowed = (_req: express.Request, res: express.Response) =>
  res.status(405).json({
    jsonrpc: "2.0",
    error: { code: -32000, message: "Method not allowed (stateless server)" },
    id: null,
  });

app.get("/mcp", notAllowed);
app.delete("/mcp", notAllowed);

app.listen(PORT, () => {
  console.log(`contextsync MCP (streamable http) on :${PORT}/mcp`);
  console.log(`  core API -> ${process.env.CORE_API_URL ?? "http://localhost:8000"}`);
});
