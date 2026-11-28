import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import http from "node:http";
import { test } from "node:test";
import {
  business,
  runAgent,
  runDemo,
  dropSession,
  getSession,
} from "../app/agent.mjs";

const temp = fs.mkdtempSync(path.join(os.tmpdir(), "shopshield-test-"));
process.env.SHOPSHIELD_DB = path.join(temp, "state.sqlite3");

test("actual Pi session progressively enables tools and retains skills", async () => {
  const steps = [
    null, // First model reply omits all tools; runtime must visibly ask it to finish.
    ["get_case", {}],
    ["load_skill", { name: "intake" }],
    ["assess_request", {}],
    ["load_skill", { name: "refund" }],
    ["calculate_refund", {}],
    ["load_skill", { name: "execution" }],
    [
      "record_decision",
      {
        decision: "APPROVE_RETURN_REFUND",
        rule_ids: ["R-020", "R-034"],
        reason_summary: "商品完好且在期内，验收后退90元。",
      },
    ],
    ["execute_plan", {}],
  ];
  let index = 0;
  const observed = [];
  const mock = http.createServer(async (req, res) => {
    let raw = "";
    for await (const chunk of req) raw += chunk;
    const body = JSON.parse(raw);
    const allowed = body.tools.map((tool) => tool.function.name);
    observed.push(allowed);
    const step = steps[index++];
    if (step && !allowed.includes(step[0])) {
      res.writeHead(400, { "Content-Type": "application/json" });
      res.end(
        JSON.stringify({ error: { message: "Tool not enabled: " + step[0] } }),
      );
      return;
    }
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    const chunk = (delta) => ({
      id: "test",
      object: "chat.completion.chunk",
      created: 1,
      model: "pi-test",
      choices: [{ index: 0, delta, finish_reason: null }],
    });
    if (step) {
      assert(
        allowed.includes(step[0]),
        "tool must be active before calling " + step[0],
      );
      res.write(
        "data: " +
          JSON.stringify(
            chunk({
              role: "assistant",
              tool_calls: [
                {
                  index: 0,
                  id: "call-" + index,
                  type: "function",
                  function: {
                    name: step[0],
                    arguments: JSON.stringify(step[1]),
                  },
                },
              ],
            }),
          ) +
          "\n\n",
      );
    } else {
      res.write(
        "data: " +
          JSON.stringify(
            chunk({
              role: "assistant",
              content: "依据 R-020、R-034，核定90元，等待验收。",
            }),
          ) +
          "\n\n",
      );
    }
    const finish = chunk({});
    finish.choices[0].finish_reason = step ? "tool_calls" : "stop";
    res.end("data: " + JSON.stringify(finish) + "\n\ndata: [DONE]\n\n");
  });
  await new Promise((resolve) => mock.listen(0, "127.0.0.1", resolve));
  const old = {
    key: process.env.OPENAI_API_KEY,
    url: process.env.OPENAI_BASE_URL,
    model: process.env.AGENT_MODEL,
  };
  process.env.OPENAI_API_KEY = "local-test-key";
  process.env.OPENAI_BASE_URL =
    "http://127.0.0.1:" + mock.address().port + "/v1";
  process.env.AGENT_MODEL = "pi-test";
  try {
    const events = [];
    const reply = await runAgent("NORMAL", "请处理退货申请。", (event) =>
      events.push(event),
    );
    assert.match(reply, /90/);
    assert(events.some((event) => event.type === "recovery"));
    assert.deepEqual(observed[0].sort(), ["get_case", "load_skill"]);
    assert(!observed[2].includes("execute_plan"));
    assert(observed.at(-1).includes("execute_plan"));
    assert(
      events.some((e) => e.type === "tool" && e.name === "calculate_refund"),
    );
    const record = await business({ operation: "read", case_id: "NORMAL" });
    assert.equal(record.quote.refund_yuan, 90);
    assert.equal(record.status, "待退货／待验收");
    const priorLoads = record.loaded_skills.length;
    await runAgent("NORMAL", "查询进度。", () => {});
    const after = await business({ operation: "read", case_id: "NORMAL" });
    assert.equal(after.loaded_skills.length, priorLoads);
  } finally {
    dropSession("NORMAL");
    for (const [key, value] of Object.entries({
      OPENAI_API_KEY: old.key,
      OPENAI_BASE_URL: old.url,
      AGENT_MODEL: old.model,
    })) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
    await new Promise((resolve) => mock.close(resolve));
  }
});

test("rule demonstration reaches all ten expected business paths", async () => {
  const expected = {
    NORMAL: "待退货／待验收",
    ZERO: "待用户确认方案",
    HISTORY: "待退货／待验收",
    CANCEL: "待退款",
    EXPIRED: "已驳回",
    QUALITY: "待人工复核",
    RISK: "待人工复核",
    EVIDENCE: "待补充凭证",
    UNKNOWN: "结果待核实",
    RESEND: "待补发／待换货",
  };
  for (const [caseId, status] of Object.entries(expected)) {
    await business({ operation: "reset", case_id: caseId });
    await runDemo(caseId, () => {});
    const record = await business({ operation: "read", case_id: caseId });
    assert.equal(record.status, status, caseId);
  }
  await business({ operation: "demo", case_id: "NORMAL", action: "inspect" });
  await runDemo("NORMAL", () => {});
  const record = await business({ operation: "read", case_id: "NORMAL" });
  assert.equal(record.payments.length, 1);
  assert.equal(record.case.order_record.total_refunded_amount, 90);
  fs.rmSync(temp, { recursive: true, force: true });
});

test("model switches rebuild the session and preserve business skills", async () => {
  const folder = fs.mkdtempSync(
    path.join(os.tmpdir(), "shopshield-model-switch-"),
  );
  const old = {
    key: process.env.OPENAI_API_KEY,
    model: process.env.AGENT_MODEL,
    db: process.env.SHOPSHIELD_DB,
  };
  process.env.SHOPSHIELD_DB = path.join(folder, "state.sqlite3");
  process.env.OPENAI_API_KEY = "local-test-key";
  process.env.AGENT_MODEL = "local-model-a";
  try {
    const first = await getSession("NORMAL", () => {}, "local-model-a");
    assert.equal(await getSession("NORMAL", () => {}, "local-model-a"), first);
    await business({
      operation: "tool",
      case_id: "NORMAL",
      tool: "load_skill",
      args: { name: "intake" },
    });
    process.env.AGENT_MODEL = "local-model-b";
    const second = await getSession("NORMAL", () => {}, "local-model-b");
    assert.notEqual(second, first);
    assert.equal(second.session.model.id, "local-model-b");
    assert(second.loaded.includes("intake"));
    await assert.rejects(
      getSession("NORMAL", () => {}, "unconfigured-model"),
      /未配置|不在可用列表/,
    );
  } finally {
    dropSession("NORMAL");
    for (const [key, value] of Object.entries({
      OPENAI_API_KEY: old.key,
      AGENT_MODEL: old.model,
      SHOPSHIELD_DB: old.db,
    })) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
    fs.rmSync(folder, { recursive: true, force: true });
  }
});
