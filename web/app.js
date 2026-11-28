const $ = (id) => document.getElementById(id);
const state = {
  meta: null,
  cases: [],
  record: null,
  id: null,
  busy: false,
  reply: "",
  view: "ordinary",
};
const names = {
  get_case: "读取工单事实",
  load_skill: "加载业务技能",
  assess_request: "核验申请与规则",
  inspect_evidence: "读取真实图片凭证",
  store_vision: "记录图片观察",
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
  value == null || !Number.isFinite(Number(value))
    ? "—"
    : Number(value).toLocaleString("zh-CN", {
        style: "currency",
        currency: "CNY",
      });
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
function visibleCases() {
  const builtin = new Set(state.meta?.builtin_case_ids || []),
    abnormal = new Set(state.meta?.abnormal_case_ids || []);
  return state.cases.filter((c) =>
    state.view === "hard"
      ? abnormal.has(c.case_id)
      : state.view === "user"
        ? !builtin.has(c.case_id)
        : builtin.has(c.case_id) && !abnormal.has(c.case_id),
  );
}
async function switchView(view) {
  if (state.busy) return;
  state.view = view;
  for (const button of document.querySelectorAll(".case-tabs button"))
    button.classList.toggle("active", button.dataset.view === view);
  const available = visibleCases();
  renderList();
  if (available.length)
    await select(
      available.some((c) => c.case_id === state.id)
        ? state.id
        : available[0].case_id,
    );
  else {
    state.record = null;
    state.id = null;
    $("caseContent").hidden = true;
    $("empty").hidden = false;
    text("empty", "暂无案例，点击新建案例导入标准工单 JSON。");
    $("trace").replaceChildren();
    $("loadedSkills").replaceChildren();
  }
}
function renderList() {
  const search = $("search").value.trim().toLowerCase();
  $("caseList").replaceChildren();
  for (const item of visibleCases().filter((c) =>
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
    const refund = item.refund_summary;
    if (refund)
      button.append(
        el(
          "small",
          "case-refund",
          refund.refund_yuan == null
            ? refund.label
            : refund.label + " " + yuan(refund.refund_yuan),
        ),
      );

    button.onclick = () => select(item.case_id);
    $("caseList").append(button);
  }
  text("caseCount", visibleCases().length);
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
  $("caseContent").hidden = false;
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
  const refund = record.refund_summary;
  text("refundLabel", refund?.label || "本次退款");
  text(
    "currentRefund",
    refund?.refund_yuan == null
      ? refund?.label || "待核算"
      : yuan(refund.refund_yuan),
  );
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
  const photos = el("div", "evidence-photos");
  for (const evidence of c.evidence_catalog) {
    const asset = state.meta.assets?.find(
      (item) => item.asset_id === evidence.evidence_id,
    );
    if (!asset) continue;
    const link = el("a", "");
    link.href = asset.url;
    link.target = "_blank";
    link.rel = "noopener";
    const image = el("img", "");
    image.src = asset.url;
    image.alt = "买家提交的商品凭证";
    link.append(image);
    photos.append(link);
  }
  $("evidence").append(photos);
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
  const quote = refund ? refund.quote : record.quote;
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
      calcRow(
        refund?.stage === "estimated"
          ? "本次预估退款（以 agent 核定为准）"
          : "本次核定退款",
        quote.refund_yuan,
        "total",
      ),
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
  const hasImages = c.evidence_catalog.some((e) =>
    state.meta.assets?.some((a) => a.asset_id === e.evidence_id),
  );
  $("demoButton").disabled = state.busy || hasImages;
  $("demoButton").title = hasImages ? "图片凭证请运行 pi agent 读取" : "";
  $("resetButton").disabled = state.busy;
  $("editButton").disabled = state.busy;
  $("newCaseButton").disabled = state.busy;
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
  state.record = await api("/api/cases/" + encodeURIComponent(state.id));
  state.cases = await api("/api/cases");
  renderList();
  render();
}
async function select(id) {
  if (state.busy) return;
  state.id = id;
  state.reply = "";
  await refresh();
  state.reply = state.record.reply || "";
  text("reply", state.reply || "运行智能体后，查看本次判断与下一步动作。");
}
async function perform(endpoint, data) {
  state.busy = true;
  render();
  try {
    state.record = await api(
      "/api/cases/" + encodeURIComponent(state.id) + "/" + endpoint,
      data,
    );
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
    const response = await fetch(
      "/api/cases/" + encodeURIComponent(state.id) + "/run",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          mode,
          model: $("modelSelect").value || undefined,
        }),
      },
    );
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
          if (event.record?.reply) {
            state.reply = event.record.reply;
            text("reply", state.reply);
          }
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
function editor(create = false) {
  if (state.busy) return;
  text("dialogTitle", create ? "新建标准工单 JSON" : "工单 JSON");
  const input = structuredClone(state.record?.case || state.meta.example);
  if (create) {
    const suffix = crypto.randomUUID();
    input.case_id = "USER-" + suffix;
    input.order_record.order_id = "ORD-" + suffix;
    input.title = "我的售后案例";
  }
  const area = el("textarea", "json-editor");
  area.value = JSON.stringify(input, null, 2);
  area.setAttribute("aria-label", "标准工单 JSON");
  const hint = el(
    "p",
    "subtle",
    "仅接受字段规范中的工单对象。图片上传后以 evidence_id 关联，不增加输入字段。",
  );
  const imported = el("input", "");
  imported.type = "file";
  imported.accept = "application/json,.json";
  imported.setAttribute("aria-label", "导入工单 JSON");
  imported.onchange = async () => {
    try {
      area.value = JSON.stringify(
        JSON.parse(await imported.files[0].text()),
        null,
        2,
      );
    } catch (error) {
      toast(error.message);
    }
  };
  const uploaded = el("input", "");
  uploaded.type = "file";
  uploaded.accept = "image/jpeg,image/png,image/webp";
  uploaded.setAttribute("aria-label", "上传图片并关联凭证");
  uploaded.onchange = async () => {
    try {
      const value = JSON.parse(area.value),
        file = uploaded.files[0];
      if (!file) return;
      if (file.size > 5 * 1024 * 1024) throw Error("单张图片最多5MB");
      if (!Array.isArray(value.evidence_catalog))
        throw Error("请先填写合法的 evidence_catalog 数组");
      if (value.evidence_catalog.length >= 20) throw Error("凭证最多20条");
      const bytes = new Uint8Array(await file.arrayBuffer());
      let binary = "";
      for (let i = 0; i < bytes.length; i += 32768)
        binary += String.fromCharCode(...bytes.subarray(i, i + 32768));
      const asset = await api("/api/assets", {
        name: file.name,
        data_base64: btoa(binary),
      });
      state.meta.assets.push(asset);
      value.evidence_catalog.push({
        evidence_id: asset.asset_id,
        description: "买家上传的商品凭证，请核验。",
        source: "BUYER",
        verified: false,
      });
      area.value = JSON.stringify(value, null, 2);
      toast("图片已关联到 evidence_catalog，保存 JSON 后生效。");
    } catch (error) {
      toast(error.message);
    }
  };
  const controls = el("div", "json-controls");
  const importLabel = el("label", "", "导入 JSON ");
  importLabel.append(imported);
  const uploadLabel = el("label", "", "关联图片 ");
  uploadLabel.append(uploaded);
  controls.append(importLabel, uploadLabel);
  $("dialogBody").replaceChildren(hint, controls, area);
  const save = el("button", "button primary", "校验并保存");
  save.disabled = !create && Boolean(state.record?.plan);
  save.onclick = async () => {
    try {
      const value = JSON.parse(area.value);
      const record = await api(
        create
          ? "/api/cases"
          : "/api/cases/" + encodeURIComponent(state.id) + "/edit",
        value,
      );
      $("dialog").close();
      state.cases = await api("/api/cases");
      if (create) {
        state.view = "user";
        for (const button of document.querySelectorAll(".case-tabs button"))
          button.classList.toggle("active", button.dataset.view === "user");
      }
      await select(record.case.case_id);
      toast("标准 JSON 校验通过，已保存。");
    } catch (error) {
      toast(error.message);
    }
  };
  const download = el("button", "button secondary", "导出 JSON");
  download.onclick = () => {
    try {
      const value = JSON.parse(area.value);
      const url = URL.createObjectURL(
        new Blob([JSON.stringify(value, null, 2)], {
          type: "application/json",
        }),
      );
      const link = document.createElement("a");
      link.href = url;
      link.download = "case.json";
      link.click();
      URL.revokeObjectURL(url);
    } catch (error) {
      toast(error.message);
    }
  };
  $("dialogFooter").replaceChildren(
    el(
      "span",
      "subtle",
      !create && state.record?.plan
        ? "请先重置再修改初始工单。"
        : "商品名20字符；申请说明500字符；金额为元数值。",
    ),
    download,
    save,
  );
  $("dialog").showModal();
}
$("editButton").onclick = () => editor(false);
$("newCaseButton").onclick = () => editor(true);
for (const button of document.querySelectorAll(".case-tabs button"))
  button.onclick = () => switchView(button.dataset.view);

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
