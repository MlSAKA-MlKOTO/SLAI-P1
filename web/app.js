const $ = (id) => document.getElementById(id);
const state = {
  meta: null,
  cases: [],
  record: null,
  id: null,
  busy: false,
  reply: "",
};
const names = {
  get_case: "读取工单事实",
  load_skill: "加载业务技能",
  assess_request: "核验申请与规则",
  check_history: "核查历史仅退款",
  calculate_refund: "计算退款金额",
  record_decision: "记录处理方案",
  execute_plan: "执行并确认条件",
  query_payment: "查询原支付结果",
  demo_inspect: "仓库验收通过",
  demo_confirm_zero: "用户确认零元方案",
  demo_cancel: "确认取消并停止发货",
  demo_fulfill: "仓库完成履约",
  demo_supplement: "补充凭证并核验",
};
const decisions = {
  APPROVE_RETURN_REFUND: "同意退货退款",
  APPROVE_REFUND_ONLY: "同意整单取消 / 退款",
  APPROVE_WARRANTY_SERVICE: "安排补发或换货",
  REQUEST_SUPPLEMENT_EVIDENCE: "需要补充凭证",
  REJECT_APPLICATION: "本次申请驳回",
  ESCALATE_TO_MANAGER: "转人工复核",
};
const services = {
  RETURN_REFUND: "退货退款",
  REFUND_ONLY: "仅退款",
  RESEND: "补发",
  EXCHANGE: "换货",
};
const reasons = {
  PERSONAL_NO_REASON: "个人原因",
  QUALITY_ISSUE: "质量问题",
  MISSING_ITEM: "少件 / 漏发",
  WRONG_ITEM: "错发",
  NOT_RECEIVED: "未收到货",
};
const yuan = (value) =>
  Number(value).toLocaleString("zh-CN", { style: "currency", currency: "CNY" });
function text(id, value) {
  $(id).textContent = value ?? "";
}
function el(tag, className, value) {
  const node = document.createElement(tag);
  node.className = className;
  if (value !== undefined) node.textContent = value;
  return node;
}
function toast(message) {
  text("toast", message);
  $("toast").hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => {
    $("toast").hidden = true;
  }, 6000);
}
async function api(url, data) {
  const res = await fetch(
    url,
    data === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(data),
        },
  );
  const result = await res.json();
  if (!res.ok) throw new Error(result.error || "请求失败");
  return result;
}
function showDocument(title, content) {
  text("dialogTitle", title);
  $("dialogBody").replaceChildren(el("div", "document", content));
  $("dialogFooter").replaceChildren();
  $("dialog").showModal();
}
function showPolicy(rule) {
  const policy = state.meta.policy;
  if (!rule) return showDocument("店铺规则 V3.0", policy);
  const start = policy.indexOf("### " + rule);
  const next = policy.indexOf("\n### ", start + 1);
  showDocument(
    rule + " · 规则依据",
    start >= 0
      ? policy.slice(start, next < 0 ? undefined : next).split("\n## ")[0]
      : policy,
  );
}
function renderList() {
  const search = $("search").value.trim().toLowerCase();
  $("caseList").replaceChildren();
  for (const item of state.cases.filter((c) =>
    (c.title + c.case_id).toLowerCase().includes(search),
  )) {
    const button = el(
      "button",
      "case-item" + (item.case_id === state.id ? " active" : ""),
    );
    button.disabled = state.busy;
    const top = el("div", "case-item-top");
    top.append(
      el("span", "case-item-id", item.case_id),
      el("span", "mini-status", item.status),
    );
    button.append(top, el("span", "case-item-title", item.title));
    button.onclick = () => select(item.case_id);
    $("caseList").append(button);
  }
  text("caseCount", state.cases.length);
}
function renderEvents() {
  const events = state.record.events;
  text("traceCount", events.length);
  $("trace").replaceChildren();
  if (!events.length)
    $("trace").append(
      el(
        "div",
        "trace-empty",
        "读取事实、规则判定、工具核算和执行回执会记录在这里。",
      ),
    );
  for (const item of events) {
    const detail = el(
      "details",
      "trace-event" + (item.result.error ? " error" : ""),
    );
    const summary = el("summary", "", names[item.tool] || item.tool);
    summary.append(
      el(
        "small",
        "",
        item.tool === "load_skill"
          ? item.args.name
          : item.result.error ||
              item.result.message ||
              item.result.decision ||
              item.tool,
      ),
    );
    detail.append(summary);
    if (item.before_status !== item.after_status)
      detail.append(
        el(
          "div",
          "trace-change",
          item.before_status + " → " + item.after_status,
        ),
      );
    detail.append(
      el(
        "pre",
        "",
        JSON.stringify({ input: item.args, result: item.result }, null, 2),
      ),
    );
    $("trace").append(detail);
  }
  $("loadedSkills").replaceChildren();
  if (!state.record.loaded_skills.length)
    $("loadedSkills").append(el("span", "subtle", "按业务阶段逐步加载"));
  for (const name of state.record.loaded_skills) {
    const button = el(
      "button",
      "skill-chip",
      state.meta.skills.find((skill) => skill.name === name)?.title || name,
    );
    button.onclick = () => {
      const event = events.find(
        (e) => e.tool === "load_skill" && e.args.name === name,
      );
      showDocument(
        name + " · 已保留技能",
        event?.result.content || "加载记录将在执行时出现。",
      );
    };
    $("loadedSkills").append(button);
  }
}
function calcRow(label, value, className = "") {
  const row = el("div", "calc-row " + className);
  row.append(el("span", "", label), el("span", "", yuan(value)));
  return row;
}
function render() {
  const record = state.record;
  if (!record) return;
  const c = record.case,
    order = c.order_record;
  $("empty").hidden = true;
  $("caseContent").hidden = Boolean(
    document.body.dataset.view && document.body.dataset.view !== "ordinary",
  );
  text("caseTitle", c.title);
  text("caseId", c.case_id);
  text("orderId", order.order_id);
  text("status", record.status);
  $("status").className =
    "status" +
    (record.status.includes("待") || record.status.includes("处理中")
      ? " warning"
      : record.status === "已驳回"
        ? " error"
        : "");
  text("buyerName", c.buyer_profile.nickname);
  text("submittedAt", c.request.submitted_at);
  text("description", c.request.description);
  text("serviceType", services[c.request.service_type]);
  text("reasonType", reasons[c.request.reason_type]);
  text("paid", yuan(order.total_paid_amount));
  text("refunded", yuan(order.total_refunded_amount));
  text(
    "remaining",
    yuan(order.total_paid_amount - order.total_refunded_amount),
  );
  $("items").replaceChildren();
  for (const item of order.items) {
    const tr = el("tr", ""),
      first = el("td", "", item.name);
    first.append(el("small", "", item.sku_id + " · " + item.item_id));
    const requested =
      c.request.items.find((x) => x.item_id === item.item_id)?.qty || 0;
    tr.append(
      first,
      el("td", "", yuan(item.unit_price)),
      el("td", "", item.qty + " / " + item.processed_qty),
      el(
        "td",
        requested ? "requested" : "",
        requested ? requested + " 件" : "—",
      ),
    );
    $("items").append(tr);
  }
  $("orderFacts").replaceChildren();
  for (const fact of [
    "签收 " + (order.delivered_at || "尚未签收"),
    "优惠 " +
      (order.coupon_applied
        ? "满 " +
          order.coupon_applied.threshold_cny +
          " 减 " +
          order.coupon_applied.discount_cny
        : "无"),
    "规则 " + order.rules_version,
  ])
    $("orderFacts").append(el("span", "", fact));
  $("evidence").replaceChildren();
  for (const evidence of c.evidence_catalog)
    $("evidence").append(
      el(
        "div",
        "evidence-line",
        (evidence.verified ? "已核验" : "待核验") +
          " · " +
          evidence.description,
      ),
    );
  if (!c.evidence_catalog.length)
    $("evidence").append(el("div", "", "当前未提供相关凭证。"));
  $("evidence").append(
    el(
      "div",
      "evidence-line",
      "本店历史订单 " +
        c.buyer_profile.historical_orders.length +
        " 笔 · 历史售后 " +
        c.buyer_profile.after_sales.length +
        " 条",
    ),
  );
  const quote = record.quote;
  $("quoteSection").hidden = !quote;
  $("calculation").replaceChildren();
  if (quote?.status === "calculated") {
    const d = quote.display || {};
    const rows = [
      ["原实付", d.goods_paid_yuan],
      ["累计成功退款", d.goods_refunded_yuan],
      ["剩余实付", d.remaining_paid_yuan],
      ["本次退货商品额", d.return_goods_yuan],
      ["保留商品总额", d.retained_goods_yuan],
      ["退货后有效优惠", d.effective_discount_yuan],
      ["退货后剩余应付", d.remaining_due_yuan],
      ["重算差额", d.raw_difference_yuan],
    ];
    for (const [label, value] of rows)
      if (value !== undefined)
        $("calculation").append(
          calcRow(label, value, value < 0 ? "negative" : ""),
        );
    $("calculation").append(
      calcRow("本次核定退款", quote.refund_yuan, "total"),
    );
  } else if (quote)
    $("calculation").append(
      el("div", "subtle", quote.message || "核算需要补充信息"),
    );
  $("decisionSection").hidden = !record.plan;
  $("executionActions").replaceChildren();
  $("task").replaceChildren();
  $("receipts").replaceChildren();
  if (record.plan) {
    const plan = record.plan;
    text("decisionTitle", decisions[plan.decision]);
    text("decisionReason", plan.reason_summary);
    $("ruleRefs").replaceChildren();
    for (const ref of plan.rule_ids) {
      const button = el("button", "rule-link", ref);
      button.onclick = () => showPolicy(ref);
      $("ruleRefs").append(button);
    }
    if (record.task)
      $("task").append(
        el(
          "div",
          "task-card",
          "任务 " +
            record.task.task_id +
            "\n" +
            record.task.detail +
            "\n查询入口 " +
            record.task.query_path,
        ),
      );
    function action(label, endpoint, data) {
      const button = el("button", "button secondary", label);
      button.disabled = state.busy;
      button.onclick = () => perform(endpoint, data);
      $("executionActions").append(button);
    }
    if (!plan.completed && plan.decision === "APPROVE_RETURN_REFUND") {
      if (plan.refund_fen === 0 && !c.fulfillment.zero_refund_confirmed)
        action("确认零元方案", "demo", { action: "confirm_zero" });
      else if (!c.fulfillment.inspection_passed)
        action("模拟退回并验收通过", "demo", { action: "inspect" });
    }
    if (
      !plan.completed &&
      plan.decision === "APPROVE_REFUND_ONLY" &&
      !c.fulfillment.cancellation_confirmed
    )
      action("确认取消成功并停止发货", "demo", { action: "cancel" });
    if (!plan.completed && plan.decision === "APPROVE_WARRANTY_SERVICE")
      action("模拟仓库完成履约", "demo", { action: "fulfill" });
    if (record.status === "待补充凭证") {
      const button = el("button", "button secondary", "模拟补充并核验凭证");
      button.disabled = state.busy;
      button.onclick = () => {
        text("dialogTitle", "补充凭证 · 模拟仓库核验");
        const input = el("textarea", "json-editor");
        input.maxLength = 500;
        input.value =
          "仓库结合商品照片与发货记录核验，确认到货破损，商家责任。";
        input.setAttribute("aria-label", "补充凭证说明");
        $("dialogBody").replaceChildren(input);
        const save = el("button", "button primary", "登记核验结果并继续原单");
        save.onclick = async () => {
          $("dialog").close();
          await perform("supplement", { description: input.value });
        };
        $("dialogFooter").replaceChildren(save);
        $("dialog").showModal();
      };
      $("executionActions").append(button);
    }
    if (record.status === "结果待核实") action("查询原支付结果", "query", {});
    for (const payment of record.payments)
      $("receipts").append(
        el(
          "div",
          "receipt",
          "模拟支付 " +
            payment.payment_id +
            " · " +
            payment.status +
            " · " +
            yuan(payment.amount_yuan) +
            (payment.receipt ? "\n回执 " + payment.receipt : ""),
        ),
      );
    if (
      plan.completed &&
      plan.refund_fen === 0 &&
      plan.decision === "APPROVE_RETURN_REFUND"
    )
      $("receipts").append(
        el("div", "receipt", "退货完成，退款零元 · 未发起支付"),
      );
  }
  renderEvents();
  $("runButton").disabled = state.busy || !state.meta.runtime.configured;
  $("modelSelect").disabled = state.busy || !state.meta.runtime.configured;
  $("demoButton").disabled = state.busy;
  $("resetButton").disabled = state.busy;
  $("editButton").disabled = state.busy;
  text("runButton", state.busy ? "正在处理" : "运行 pi agent");
  text(
    "modelHint",
    state.meta.runtime.configured
      ? "模型 " +
          ($("modelSelect").value || state.meta.runtime.model) +
          " · 支付与仓库使用模拟执行"
      : "pi 尚未配置模型凭据。规则演示可验证同一套业务工具与执行流程。",
  );
}
async function refresh() {
  state.record = await api("/api/cases/" + state.id);
  state.cases = await api("/api/cases");
  renderList();
  render();
}
async function select(id) {
  if (state.busy) return;
  state.id = id;
  state.reply = "";
  text("reply", "运行智能体后，查看本次判断与下一步动作。");
  $("message").value = "";
  await refresh();
}
async function perform(endpoint, data) {
  state.busy = true;
  render();
  try {
    state.record = await api("/api/cases/" + state.id + "/" + endpoint, data);
    await refresh();
  } catch (error) {
    toast(error.message);
  } finally {
    state.busy = false;
    render();
    renderList();
  }
}
async function run(mode) {
  if (state.busy) return;
  state.busy = true;
  state.reply = "";
  text("reply", "正在读取工单与加载规则…");
  text("runMode", mode === "agent" ? "pi agent" : "规则演示");
  render();
  renderList();
  try {
    const message =
      $("message").value.trim() || state.record.case.request.description;
    const response = await fetch("/api/cases/" + state.id + "/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode,
        message,
        model: $("modelSelect").value || undefined,
      }),
    });
    if (!response.ok) throw new Error((await response.json()).error);
    const reader = response.body.getReader(),
      decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let end;
      while ((end = buffer.indexOf("\n\n")) >= 0) {
        const line = buffer.slice(0, end);
        buffer = buffer.slice(end + 2);
        if (!line.startsWith("data: ")) continue;
        const event = JSON.parse(line.slice(6));
        if (event.type === "text") {
          state.reply += event.delta;
          text("reply", state.reply);
        }
        if (event.type === "tool") await refresh();
        if (event.type === "done" || event.type === "error") {
          state.record = event.record;
          render();
        }
        if (event.type === "error") toast(event.message);
      }
    }
    await refresh();
  } catch (error) {
    toast(error.message);
    text("reply", state.reply || "本次运行未完成，请查看工作记录。");
  } finally {
    state.busy = false;
    render();
    renderList();
  }
}
$("search").oninput = renderList;
$("runButton").onclick = () => run("agent");
$("demoButton").onclick = () => run("demo");
$("resetButton").onclick = async () => {
  await perform("reset", {});
  state.reply = "";
  text("reply", "工单已重置，可重新运行。");
};
$("closeDialog").onclick = () => $("dialog").close();
$("policyButton").onclick = () => {
  showDocument(
    "规则、系统提示词与技能目录",
    state.meta.system_prompt +
      "\n\n技能目录\n" +
      JSON.stringify(state.meta.skills, null, 2) +
      "\n\n" +
      state.meta.policy,
  );
};
$("schemaButton").onclick = () =>
  showDocument(
    "字段规范 · JSON Schema",
    JSON.stringify(state.meta.schema, null, 2),
  );
$("editButton").onclick = () => {
  text("dialogTitle", "工单 JSON");
  const editor = el("textarea", "json-editor");
  editor.value = JSON.stringify(state.record.case, null, 2);
  editor.setAttribute("aria-label", "工单 JSON 编辑器");
  $("dialogBody").replaceChildren(editor);
  const button = el("button", "button primary", "校验并保存");
  button.disabled = Boolean(state.record.plan);
  button.onclick = async () => {
    try {
      const data = JSON.parse(editor.value);
      await api("/api/cases/" + state.id + "/edit", { case: data });
      $("dialog").close();
      await refresh();
      toast("数据校验通过，已保存。");
    } catch (error) {
      toast(error.message);
    }
  };
  $("dialogFooter").replaceChildren(
    el(
      "span",
      "subtle",
      state.record.plan
        ? "请先重置案例，再修改初始事实。"
        : "商品名最多 20 字符，申请说明最多 500 字符。",
    ),
    button,
  );
  $("dialog").showModal();
};
try {
  state.meta = await api("/api/meta");
  $("modelSelect").replaceChildren();
  for (const model of state.meta.runtime.models || []) {
    const option = el("option", "", model.name);
    option.value = model.id;
    $("modelSelect").append(option);
  }
  const previousModel = localStorage.getItem("shopshield-model");
  $("modelSelect").value = state.meta.runtime.models?.some(
    (model) => model.id === previousModel,
  )
    ? previousModel
    : state.meta.runtime.model || "";
  $("modelSelect").onchange = () => {
    localStorage.setItem("shopshield-model", $("modelSelect").value);
    render();
  };

  text("runtime", state.meta.runtime.configured ? "pi 已配置" : "pi 待配置");
  state.cases = await api("/api/cases");
  await select(state.cases[0].case_id);
} catch (error) {
  text("empty", "读取失败，请检查服务状态。");
  toast(error.message);
}
