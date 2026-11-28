import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { handleLab } from "./lab.mjs";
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
  let value = "";
  for await (const chunk of req) {
    value += chunk;
    if (Buffer.byteLength(value) > 1048576) throw new Error("请求超过 1 MB");
  }
  return value ? JSON.parse(value) : {};
}
export const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, "http://localhost");
    if (await handleLab(req, res, url)) return;
    if (req.method === "GET" && url.pathname === "/api/meta") {
      return send(res, 200, {
        runtime: runtimeInfo(),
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
    }
    if (req.method === "GET" && url.pathname === "/api/cases")
      return send(res, 200, await business({ operation: "list" }));
    const match = url.pathname.match(
      /^\/api\/cases\/([A-Za-z0-9_-]+)(?:\/(run|reset|edit|demo|query|supplement))?$/,
    );
    if (match) {
      const [, caseId, action] = match;
      if (req.method === "GET" && !action)
        return send(
          res,
          200,
          await business({ operation: "read", case_id: caseId }),
        );
      if (req.method !== "POST" || !action)
        return send(res, 405, { error: "请求方法不支持" });
      if (busy.has(caseId))
        return send(res, 409, {
          error: "本工单正在处理中，请等待当前操作完成",
        });
      const data = await body(req);
      busy.add(caseId);
      try {
        if (action === "run") {
          if (!["agent", "demo"].includes(data.mode))
            throw new Error("请选择 pi agent 或规则演示");
          if (
            data.message !== undefined &&
            (typeof data.message !== "string" ||
              data.message.trim().length < 1 ||
              data.message.length > 500)
          )
            throw new Error("申请说明须为 1–500 字符");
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
            if (
              data.model !== undefined &&
              (typeof data.model !== "string" || data.model.length > 100)
            )
              throw new Error("模型名称无效");
            const run =
              data.mode === "agent"
                ? runAgent
                : async (id, _message, sendEvent) => runDemo(id, sendEvent);
            await run(
              caseId,
              data.message || record.case.request.description,
              emit,
              data.model,
            );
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
          return res.end();
        }
        dropSession(caseId);
        if (action === "query") {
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
      "/lab.js": ["lab.js", "text/javascript"],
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
server.listen(port, process.env.HOST || "127.0.0.1", () => {
  console.log("ShopShield Basic http://127.0.0.1:" + port);
});
