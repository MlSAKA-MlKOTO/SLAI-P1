import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { handleAssets, listAssets } from "./assets.mjs";
import {
  ROOT,
  business,
  skills,
  runtimeInfo,
  runAgent,
  runDemo,
  dropSession,
  toolCatalog,
} from "./agent.mjs";
const busy = new Set();
function send(res, status, data) {
  res.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
  });
  res.end(JSON.stringify(data));
}
async function body(req) {
  let raw = "";
  for await (const chunk of req) {
    raw += chunk;
    if (Buffer.byteLength(raw) > 1048576) throw Error("请求超过1MB");
  }
  return raw ? JSON.parse(raw) : {};
}
function keys(value, allowed) {
  if (
    !value ||
    typeof value !== "object" ||
    Array.isArray(value) ||
    Object.keys(value).some((key) => !allowed.includes(key))
  )
    throw Error("请求包含不支持的字段");
}
export const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, "http://localhost");
    if (await handleAssets(req, res, url)) return;
    if (req.method === "GET" && url.pathname === "/api/meta")
      return send(res, 200, {
        runtime: runtimeInfo(),
        builtin_case_ids: (await business({ operation: "validate_seeds" }))
          .case_ids,
        abnormal_case_ids: ["ABNORMAL-AMOUNT", "ABNORMAL-IMAGE"],
        assets: listAssets(),
        example: JSON.parse(
          fs.readFileSync(path.join(ROOT, "agent_input.example.json"), "utf8"),
        ),
        skills,
        tools: toolCatalog,
        policy: fs.readFileSync(path.join(ROOT, "data/shop_policy.md"), "utf8"),
        system_prompt: fs.readFileSync(
          path.join(ROOT, ".pi/SYSTEM.md"),
          "utf8",
        ),
        schema: JSON.parse(
          fs.readFileSync(path.join(ROOT, "data/case.schema.json"), "utf8"),
        ),
      });
    if (req.method === "GET" && url.pathname === "/api/cases")
      return send(res, 200, await business({ operation: "list" }));
    if (req.method === "POST" && url.pathname === "/api/cases")
      return send(
        res,
        201,
        await business({ operation: "create", case: await body(req) }),
      );
    const match = url.pathname.match(
      /^\/api\/cases\/([^/]+)(?:\/(run|reset|edit|demo|query|supplement))?$/,
    );
    if (match) {
      const caseId = decodeURIComponent(match[1]),
        action = match[2];
      if (req.method === "GET" && !action)
        return send(
          res,
          200,
          await business({ operation: "read", case_id: caseId }),
        );
      if (req.method !== "POST" || !action)
        return send(res, 405, { error: "请求方法不支持" });
      if (busy.has(caseId))
        return send(res, 409, { error: "工单正在处理中，请等待当前操作完成" });
      const data = await body(req);
      busy.add(caseId);
      try {
        if (action === "run") {
          keys(data, ["mode", "model"]);
          if (!["agent", "demo"].includes(data.mode))
            throw Error("请选择 pi agent 或规则演示");
          if (
            data.model !== undefined &&
            (typeof data.model !== "string" || data.model.length > 100)
          )
            throw Error("模型名称无效");
          const record = await business({ operation: "read", case_id: caseId });
          res.writeHead(200, {
            "Content-Type": "text/event-stream; charset=utf-8",
            "Cache-Control": "no-cache",
            Connection: "keep-alive",
          });
          const emit = (event) => {
            if (!res.destroyed)
              res.write("data: " + JSON.stringify(event) + "\n\n");
          };
          emit({ type: "start", mode: data.mode });
          try {
            if (data.mode === "agent")
              await runAgent(
                caseId,
                record.case.request.description,
                emit,
                data.model,
              );
            else await runDemo(caseId, emit);
            emit({
              type: "done",
              record: await business({ operation: "read", case_id: caseId }),
            });
          } catch (error) {
            emit({
              type: "error",
              message: error.message,
              record: await business({ operation: "read", case_id: caseId }),
            });
          }
          res.end();
          return;
        }
        dropSession(caseId);
        if (action === "edit")
          return send(
            res,
            200,
            await business({ operation: "edit", case_id: caseId, case: data }),
          );
        if (action === "query") {
          keys(data, []);
          await business({
            operation: "tool",
            case_id: caseId,
            tool: "query_payment",
            args: {},
          });
          return send(
            res,
            200,
            await business({ operation: "read", case_id: caseId }),
          );
        }
        keys(
          data,
          action === "demo"
            ? ["action"]
            : action === "supplement"
              ? ["description"]
              : [],
        );
        return send(
          res,
          200,
          await business({ ...data, operation: action, case_id: caseId }),
        );
      } finally {
        busy.delete(caseId);
      }
    }
    const files = {
      "/": ["index.html", "text/html"],
      "/app.js": ["app.js", "text/javascript"],
      "/style.css": ["style.css", "text/css"],
    };
    if (req.method === "GET" && files[url.pathname]) {
      const [filename, type] = files[url.pathname];
      res.writeHead(200, {
        "Content-Type": type + "; charset=utf-8",
        "X-Content-Type-Options": "nosniff",
      });
      return res.end(fs.readFileSync(path.join(ROOT, "web", filename)));
    }
    send(res, 404, { error: "资源不存在" });
  } catch (error) {
    if (!res.headersSent) send(res, 400, { error: error.message });
    else res.end();
  }
});
const port = Number(process.env.PORT || 8812);
server.listen(port, process.env.HOST || "127.0.0.1", () =>
  console.log("ShopShield Basic http://127.0.0.1:" + port),
);
