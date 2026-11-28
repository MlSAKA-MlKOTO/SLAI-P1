import fs from "node:fs";
import path from "node:path";
import { business, runAgent, dropSession } from "../app/agent.mjs";
const cases = JSON.parse(fs.readFileSync("data/cases.json", "utf8")).cases;
cases.unshift(
  ...["abnormal_amount.json", "abnormal_image.json"].map((name) =>
    JSON.parse(fs.readFileSync("data/examples/" + name, "utf8")),
  ),
);
const folder = path.resolve("runtime/case-validation/" + Date.now());
fs.mkdirSync(folder, { recursive: true });
const expected = {
  "ABNORMAL-AMOUNT": ["待用户确认方案"],
  "ABNORMAL-IMAGE": ["待人工复核"],
  NORMAL: ["待退货／待验收"],
  ZERO: ["待用户确认方案"],
  HISTORY: ["待退货／待验收"],
  CANCEL: ["待退款"],
  EXPIRED: ["已驳回"],
  QUALITY: ["待人工复核"],
  RISK: ["待人工复核"],
  EVIDENCE: ["待补充凭证"],
  UNKNOWN: ["结果待核实", "已退款"],
  RESEND: ["待补发／待换货"],
};
const results = [];
const queue = [...cases];
async function worker() {
  while (queue.length) {
    const c = queue.shift(),
      cid = c.case_id,
      context = {
        dbPath: path.join(folder, cid + ".sqlite3"),
        runId: "ordinary-" + cid + "-" + Date.now(),
      };
    const events = [];
    const call = (p) => business({ ...p, case_id: cid }, context);
    console.log("START", cid);
    try {
      await call({ operation: "reset" });
      await runAgent(
        cid,
        c.request.description,
        (e) => events.push(e),
        "qwen3.8-flash",
        context,
      );
      let record = await call({ operation: "read" });
      const initial = record.status;
      let passed = expected[cid].includes(initial) && Boolean(record.plan);
      const demo = (action) => call({ operation: "demo", action });
      if (["NORMAL", "HISTORY"].includes(cid)) await demo("inspect");
      if (cid === "ZERO") {
        await demo("confirm_zero");
        await demo("inspect");
      }
      if (cid === "CANCEL") await demo("cancel");
      if (cid === "RESEND") await demo("fulfill");
      if (cid === "UNKNOWN")
        await call({ operation: "tool", tool: "query_payment", args: {} });
      if (cid === "EVIDENCE") {
        await call({
          operation: "supplement",
          description:
            "课堂模拟仓库核验：问题部位照片及出库记录一致，确认商家责任。",
        });
        await runAgent(
          cid,
          "可信仓库已核验，请继续原申请并完成方案登记。",
          (e) => events.push(e),
          "qwen3.8-flash",
          context,
        );
        await demo("inspect");
      }
      record = await call({ operation: "read" });
      const finalExpected = {
        "ABNORMAL-AMOUNT": "待用户确认方案",
        "ABNORMAL-IMAGE": "待人工复核",
        NORMAL: "已退款",
        HISTORY: "已退款",
        ZERO: "已完成",
        CANCEL: "已退款",
        EXPIRED: "已驳回",
        QUALITY: "待人工复核",
        RISK: "待人工复核",
        EVIDENCE: "已退款",
        UNKNOWN: "已退款",
        RESEND: "已完成",
      };
      passed &&=
        record.status === finalExpected[cid] &&
        record.payments.length <= 1 &&
        record.case.order_record.total_refunded_amount <=
          record.case.order_record.total_paid_amount;
      results.push({
        case_id: cid,
        model: "qwen3.8-flash",
        initial_status: initial,
        final_status: record.status,
        passed,
        events,
        record,
      });
    } catch (error) {
      results.push({
        case_id: cid,
        passed: false,
        error: error.message,
        events,
      });
    } finally {
      dropSession(cid, context);
    }
    fs.writeFileSync(
      "runtime/case-validation/results.json",
      JSON.stringify({ tested_at: new Date().toISOString(), results }, null, 2),
    );
    console.log(
      "DONE",
      cid,
      results.at(-1).passed,
      results.at(-1).error || results.at(-1).final_status,
    );
  }
}
await Promise.all([worker(), worker()]);
