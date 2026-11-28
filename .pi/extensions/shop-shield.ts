/**
 * Native `pi` Extension for ShopShield v2 (`npx pi --no-tools -e .pi/extensions/shop-shield.ts`)
 * Connects `pi` to the de-spoon-fed objective SQLite & VLM tool layer + formal `pi.on("tool_call")` guardrails.
 */
import { execFileSync } from "node:child_process";
import path from "node:path";
import { Type } from "@sinclair/typebox";
import type { ExtensionAPI } from "@mariozechner/pi-coding-agent";

const WRITE_TOOLS = new Set([
  "execute_refund",
  "offer_partial_compensation",
  "request_logistics_intercept",
  "reject_after_sales",
  "escalate_to_merchant",
]);

export default function shopShieldExtension(pi: ExtensionAPI) {
  const verifiedOrders = new Map<string, any>();
  const checkedLogistics = new Map<string, any>();
  const checkedGraphs = new Set<string>();

  function callPythonTool(toolName: string, args: Record<string, unknown>) {
    const pyBin = path.resolve(process.cwd(), ".venv", "Scripts", "python.exe");
    const out = execFileSync(pyBin, ["-m", "shopshield.pi_tool_bridge", toolName], {
      input: JSON.stringify(args),
      encoding: "utf-8",
      cwd: process.cwd(),
    });
    return JSON.parse(out.trim());
  }

  pi.on("tool_call", async (event) => {
    const { toolName, input } = event as { toolName: string; input: Record<string, any> };
    if (!WRITE_TOOLS.has(toolName)) return;

    const orderId = String(input?.order_id || "");
    const ord = verifiedOrders.get(orderId);
    if (!ord) {
      return { block: true, reason: `前置门禁拦截：必须先调用 get_order_detail("${orderId}")！` };
    }
    const logi = checkedLogistics.get(orderId);
    if (!logi && (toolName === "execute_refund" || toolName === "offer_partial_compensation")) {
      return { block: true, reason: `前置门禁拦截：必须先调用 get_logistics_trace("${orderId}")！` };
    }
    if (toolName === "execute_refund" && input?.refund_mode === "REFUND_ONLY") {
      const deduct = ord.freebie_kept_opened ? Number(ord.freebie_value || 0) : 0;
      const maxAmt = Number((Number(ord.paid_amount) - deduct).toFixed(2));
      if (Number(input?.refund_amount) > maxAmt + 0.01) {
        return {
          block: true,
          reason: `精确算账拦截：净可退上限为 ¥${maxAmt}（实付¥${ord.paid_amount} - 已拆封赠品¥${deduct}），禁止超退！`,
        };
      }
      if (logi?.current_state === "SIGNED" && !checkedGraphs.has(ord.user_id)) {
        return {
          block: true,
          reason: `图谱门禁拦截：已签收订单仅退款前必须调用 query_association_graph("${ord.user_id}")！`,
        };
      }
    }
  });

  const specs = [
    {
      name: "search_threat_memory",
      label: "Search Threat Memory",
      description: "检索历史反欺诈判例与新型黑产剧本记忆库",
      parameters: Type.Object({ query_text: Type.String() }),
    },
    {
      name: "lookup_user_orders",
      label: "Lookup User Orders",
      description: "查询买家名下全部订单摘要",
      parameters: Type.Object({ user_id: Type.Optional(Type.String()) }),
    },
    {
      name: "get_order_detail",
      label: "Get Order Detail",
      description: "查询订单实付/满减/赠品/签收时长与定制虚拟属性",
      parameters: Type.Object({ order_id: Type.String() }),
    },
    {
      name: "get_logistics_trace",
      label: "Get Logistics Trace",
      description: "查询快递状态、发出单号、出库克重与退回揽收克重",
      parameters: Type.Object({ order_id: Type.String() }),
    },
    {
      name: "query_association_graph",
      label: "Query Association Graph",
      description: "查询同设备指纹与同代收格口关联账号簇统计",
      parameters: Type.Object({ user_id: Type.Optional(Type.String()) }),
    },
    {
      name: "inspect_evidence_raw",
      label: "Inspect Evidence Raw",
      description: "提取图片真实EXIF、SHA256碰撞及多模态VLM视觉观测",
      parameters: Type.Object({ order_id: Type.String(), image_id: Type.String() }),
    },
    {
      name: "execute_refund",
      label: "Execute Refund",
      description: "执行退款或批准退货申请",
      parameters: Type.Object({
        order_id: Type.String(),
        refund_mode: Type.Union([Type.Literal("REFUND_ONLY"), Type.Literal("RETURN_AND_REFUND")]),
        refund_amount: Type.Number(),
        reason_summary: Type.String(),
      }),
    },
    {
      name: "offer_partial_compensation",
      label: "Offer Partial Compensation",
      description: "发放按比例坏果补偿、轻微瑕疵补贴或7天价保差价",
      parameters: Type.Object({
        order_id: Type.String(),
        compensation_amount: Type.Number(),
        reason_summary: Type.String(),
      }),
    },
    {
      name: "request_logistics_intercept",
      label: "Request Logistics Intercept",
      description: "对在途包裹发起网点在线拦截",
      parameters: Type.Object({ order_id: Type.String(), reason_summary: Type.String() }),
    },
    {
      name: "reject_after_sales",
      label: "Reject After Sales",
      description: "正式驳回不合规售后申请",
      parameters: Type.Object({
        order_id: Type.String(),
        policy_clause: Type.String(),
        reason_summary: Type.String(),
      }),
    },
    {
      name: "escalate_to_merchant",
      label: "Escalate To Merchant",
      description: "冻结自动打款并升级至店主人工复核台",
      parameters: Type.Object({
        order_id: Type.String(),
        risk_summary: Type.String(),
        evidence_tags: Type.String(),
      }),
    },
  ];

  for (const s of specs) {
    pi.registerTool({
      ...s,
      async execute(_id, params: any) {
        const res = callPythonTool(s.name, params);
        if (s.name === "get_order_detail" && !res.error) verifiedOrders.set(params.order_id, res);
        if (s.name === "get_logistics_trace" && !res.error) checkedLogistics.set(params.order_id, res);
        if (s.name === "query_association_graph" && !res.error) checkedGraphs.add(res.queried_user_id);
        return { content: [{ type: "text", text: JSON.stringify(res, null, 2) }], details: res };
      },
    });
  }
}
