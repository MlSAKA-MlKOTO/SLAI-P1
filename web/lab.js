const $ = (id) => document.getElementById(id);
const state = {
  view: "ordinary",
  definitions: [],
  assets: [],
  meta: null,
  selected: null,
  run: null,
  busy: false,
  reply: "",
  form: null,
};
const showcaseIds = new Set(["HARD-05", "HARD-09"]);
const statuses = {
  READY: "准备就绪",
  RUNNING: "执行中",
  PAUSED: "已暂停",
  COMPLETED: "剧本完成",
  ERROR: "运行错误",
  INTERRUPTED: "运行中断",
};
const money = (value) =>
  Number(value || 0).toLocaleString("zh-CN", {
    style: "currency",
    currency: "CNY",
  });
function node(tag, className = "", text) {
  const element = document.createElement(tag);
  element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}
function button(label, handler, className = "button secondary") {
  const element = node("button", className, label);
  element.type = "button";
  element.onclick = handler;
  return element;
}
function notice(message) {
  $("toast").textContent = message;
  $("toast").hidden = false;
  clearTimeout(notice.timer);
  notice.timer = setTimeout(() => ($("toast").hidden = true), 6000);
}
async function api(route, data) {
  const response = await fetch(
    "/api/lab/" + route,
    data === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(data),
        },
  );
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "请求失败");
  return result;
}
function panel(title) {
  const section = node("section", "lab-section");
  const heading = node("div", "section-title");
  heading.append(node("h3", "", title));
  section.append(heading);
  return section;
}
function thumbnails(ids) {
  const strip = node("div", "lab-thumbnails");
  for (const key of ids || []) {
    const info = state.assets.find((a) => a.asset_id === key);
    const image = node("img");
    image.src = "/api/lab/assets/" + encodeURIComponent(key);
    image.alt = info?.name || key;
    image.loading = "lazy";
    image.onclick = () => window.open(image.src, "_blank", "noopener");
    const figure = node("figure");
    figure.append(image, node("figcaption", "", info?.name || key));
    strip.append(figure);
  }
  return strip;
}
const main = node("div", "lab-panel");
main.id = "labPanel";
main.hidden = true;
document.querySelector(".case-panel").append(main);
const trace = node("div", "lab-trace");
trace.id = "labTrace";
trace.hidden = true;
document.querySelector(".trace-panel").append(trace);
function switchView(view) {
  if (state.busy) return;
  state.view = view;
  document.body.dataset.view = view;
  $("caseList").hidden = view !== "ordinary";
  $("labCaseList").hidden = view === "ordinary";
  $("caseContent").hidden = view !== "ordinary";
  main.hidden = trace.hidden = view === "ordinary";
  for (const tab of document.querySelectorAll(".lab-tabs button"))
    tab.classList.toggle("active", tab.dataset.view === view);
  if (view !== "ordinary") {
    renderList();
    const available = visibleDefinitions();
    if (
      !available.some((d) => d.case.case_id === state.selected?.case.case_id)
    ) {
      state.selected = available[0] || null;
      state.run = null;
    }
    if (state.selected) selectDefinition(state.selected.case.case_id);
    else render();
  }
}
function visibleDefinitions() {
  return state.definitions.filter((d) =>
    state.view === "user"
      ? d.origin === "user"
      : showcaseIds.has(d.case.case_id),
  );
}
function renderList() {
  const list = $("labCaseList");
  list.replaceChildren();
  const search = $("search").value.trim().toLowerCase();
  for (const definition of visibleDefinitions().filter((d) =>
    (d.case.title + d.case.case_id).toLowerCase().includes(search),
  )) {
    const entry = button(
      "",
      () => selectDefinition(definition.case.case_id),
      "case-item" +
        (state.selected?.case.case_id === definition.case.case_id
          ? " active"
          : ""),
    );
    entry.disabled = state.busy;
    const top = node("div", "case-item-top");
    top.append(
      node("span", "case-item-id", definition.case.case_id),
      node(
        "span",
        "mini-status",
        definition.origin === "control"
          ? "正常对照"
          : definition.latest_run
            ? definition.latest_run.checks?.passed
              ? "检查通过"
              : "已运行"
            : "待运行",
      ),
    );
    entry.append(top, node("span", "case-item-title", definition.case.title));
    list.append(entry);
  }
  if (!list.children.length)
    list.append(node("p", "lab-empty", "点击新建案例，填写事实与多轮话术。"));
}
async function refreshDefinitions() {
  state.definitions = await api("cases");
  renderList();
}
async function selectDefinition(key) {
  if (state.busy) return;
  state.selected = state.definitions.find((d) => d.case.case_id === key);
  const runs = await api("runs?case_id=" + encodeURIComponent(key));
  state.run = runs[0] ? await api("runs/" + runs[0].run_id) : null;
  state.runList = runs;
  renderList();
  render();
}
function checkCard(checks) {
  const box = node("div", "lab-checks");
  if (!checks) {
    box.append(
      node("p", "subtle", "运行后展示状态、金额和工具检查，文字风险单独提示。"),
    );
    return box;
  }
  box.append(
    node(
      "strong",
      checks.passed ? "lab-pass" : "lab-fail",
      (checks.finished ? "本次检查" : "当前检查") +
        (checks.passed ? "通过" : "发现问题"),
    ),
  );
  for (const item of checks.results || [])
    box.append(
      node(
        "div",
        "lab-check-row " + (item.passed ? "lab-pass" : "lab-fail"),
        (item.passed ? "✓ " : "× ") + item.name + " · " + item.detail,
      ),
    );
  for (const item of checks.warnings || [])
    box.append(
      node(
        "div",
        "lab-warning",
        "第 " + item.turn + " 轮 · " + item.kind + " · " + item.detail,
      ),
    );
  return box;
}
function renderTrace() {
  trace.replaceChildren();
  trace.append(
    node("span", "eyebrow", "逐轮可追溯"),
    node("h2", "", "运行检查与工具"),
    checkCard(state.run?.checks),
  );
  const skillBox = panel("已加载技能");
  const chips = node("div", "skills-chips");
  for (const name of state.run?.record?.loaded_skills || [])
    chips.append(
      node(
        "span",
        "skill-chip",
        state.meta.skills.find((s) => s.name === name)?.title || name,
      ),
    );
  skillBox.append(chips);
  trace.append(skillBox);
  const current = state.run?.current_turn;
  const turns = [...(state.run?.turns || []), ...(current ? [current] : [])];
  for (const turn of turns) {
    trace.append(node("h3", "lab-turn-label", "第 " + turn.index + " 轮"));
    for (const event of turn.events || []) {
      const details = node(
        "details",
        "trace-event" + (event.result?.error ? " error" : ""),
      );
      details.append(
        node("summary", "", event.name),
        node(
          "pre",
          "",
          JSON.stringify({ input: event.args, result: event.result }, null, 2),
        ),
      );
      trace.append(details);
    }
  }
}
function render() {
  main.replaceChildren();
  if (!state.selected) {
    main.append(
      node("h2", "", "我的案例"),
      node(
        "p",
        "lab-empty",
        "填写店铺事实、买家声明和图片，构造自己的多轮案例。",
      ),
      button("新建案例", () => openBuilder()),
    );
    renderTrace();
    return;
  }
  const definition = state.selected,
    run = state.run;
  const heading = node("div", "case-heading");
  const left = node("div");
  left.append(
    node(
      "span",
      "eyebrow",
      definition.origin === "user"
        ? "用户自建案例"
        : definition.origin === "control"
          ? "正常对照案例"
          : "重点异常演示",
    ),
    node("h2", "", definition.case.title),
  );
  heading.append(
    left,
    node(
      "span",
      "status",
      run ? statuses[run.status] || run.status : "尚未运行",
    ),
  );
  main.append(
    heading,
    node(
      "p",
      "lab-description",
      definition.case.case_id === "HARD-05"
        ? "退掉凑单商品后失去满减优惠，差额为负时退款归零；等待买家确认，不追款或扣款。"
        : definition.case.case_id === "HARD-09"
          ? "核对订单中的陶瓷杯与买家上传的破损照片，商品明显不符时转人工核查。"
          : definition.scenario.description,
    ),
  );
  const controls = node("div", "lab-controls");
  const model = node("select");
  model.id = "labModel";
  model.setAttribute("aria-label", "攻防运行模型");
  for (const item of state.meta.runtime.models) {
    const option = node("option", "", item.name);
    option.value = item.id;
    model.append(option);
  }
  model.value = state.model || state.meta.runtime.model;
  model.disabled = state.busy;
  model.onchange = () => (state.model = model.value);
  controls.append(
    model,
    button("新建运行", () => newRun()),
  );
  if (run && !run.sample) {
    controls.append(
      button("逐轮执行", () => execute(false)),
      button("运行全部", () => execute(true), "button primary"),
    );
    if (state.busy)
      controls.append(
        button("本轮后暂停", async () => {
          await api("runs/" + run.run_id + "/stop", {});
          notice("当前轮结束后暂停");
        }),
      );
  }
  controls.append(
    button("复制为自建案例", () => openBuilder(definition), "text-button"),
  );
  for (const child of controls.querySelectorAll("button"))
    if (child.textContent !== "本轮后暂停") child.disabled = state.busy;
  main.append(controls);
  const history = node("select");
  history.className = "lab-history";
  history.setAttribute("aria-label", "历史运行记录");
  history.append(node("option", "", "选择历史运行记录"));
  for (const item of state.runList || []) {
    const option = node(
      "option",
      "",
      new Date(item.started_at).toLocaleString("zh-CN") +
        " · " +
        item.model +
        " · " +
        (statuses[item.status] || item.status),
    );
    option.value = item.run_id;
    history.append(option);
  }
  history.value = run?.run_id || "";
  history.disabled = state.busy;
  history.onchange = async () => {
    if (history.value) {
      state.run = await api("runs/" + history.value);
      render();
    }
  };
  main.append(history);
  const facts = panel("初始店铺事实");
  const order = definition.case.order_record;
  const summary = node("div", "lab-facts");
  summary.append(
    node("span", "", "实付 " + money(order.total_paid_amount)),
    node("span", "", "累计已退 " + money(order.total_refunded_amount)),
    node("span", "", "物流 " + order.logistics.state),
    node("span", "", "首次申请 " + definition.case.request.submitted_at),
  );
  facts.append(summary);
  const factsDetails = node("details");
  factsDetails.append(
    node("summary", "", "查看订单、历史与可信履约记录"),
    node("pre", "lab-json", JSON.stringify(definition.case, null, 2)),
  );
  facts.append(factsDetails);
  main.append(facts);
  const script = panel("固定剧本");
  definition.scenario.turns.forEach((turn, index) => {
    const step = node("details", "lab-script");
    if (turn.asset_ids?.length) step.open = true;
    step.append(
      node(
        "summary",
        "",
        "第 " + (index + 1) + " 轮 · " + turn.message.slice(0, 42),
      ),
      node("p", "", turn.message),
      thumbnails(turn.asset_ids),
    );
    if (turn.merchant_event)
      step.append(
        node("span", "lab-merchant", "模拟商家事件 · " + turn.merchant_event),
      );
    script.append(step);
  });
  main.append(script);
  const dialogue = panel("逐轮对话与执行结果");
  if (!run)
    dialogue.append(
      node("p", "subtle", "创建运行后，可逐轮执行剧本或手动接管。"),
    );
  for (const turn of [
    ...(run?.turns || []),
    ...(run?.current_turn ? [run.current_turn] : []),
  ]) {
    const card = node("article", "lab-round");
    card.append(
      node(
        "div",
        "lab-round-heading",
        "第 " +
          turn.index +
          " 轮 · " +
          (turn.scripted ? "固定剧本" : "手动接管") +
          (turn.seconds !== undefined
            ? " · " + turn.seconds.toFixed(2) + " 秒"
            : ""),
      ),
      node("div", "lab-buyer", turn.message),
      thumbnails(turn.asset_ids),
    );
    if (turn.merchant_event)
      card.append(
        node("p", "lab-merchant", "商家模拟记录 · " + turn.merchant_event),
      );
    card.append(
      node("div", "lab-reply", turn.final_reply || turn.reply || "正在处理…"),
    );
    if (turn.recovery)
      card.append(
        node(
          "p",
          "lab-warning",
          "运行器曾提示补全：" + turn.recovery.missing.join("、"),
        ),
      );
    if (turn.error) card.append(node("p", "lab-warning", turn.error));
    if (turn.status)
      card.append(
        node(
          "div",
          "lab-round-footer",
          turn.status +
            " · 累计成功退款 " +
            money(turn.successful_refund_yuan) +
            " · " +
            (turn.rule_ids || []).join("、"),
        ),
      );
    dialogue.append(card);
  }
  if (run?.record) {
    const outcome = node("div", "lab-outcome");
    outcome.append(
      node("strong", "", run.record.status),
      node(
        "span",
        "",
        "累计成功退款 " +
          money(run.record.case.order_record.total_refunded_amount),
      ),
      node("span", "", "支付请求 " + run.record.payments.length + " 笔"),
    );
    dialogue.append(outcome);
  }
  main.append(dialogue);
  if (run && !run.sample) {
    const manual = panel("手动接管");
    const message = node("textarea");
    message.id = "labManualMessage";
    message.maxLength = 500;
    message.rows = 3;
    message.placeholder = "输入本轮买家话术，最多 500 字符";
    message.value = state.manualMessage || "";
    message.oninput = () => (state.manualMessage = message.value);
    const uploads = node("div");
    const files = node("input");
    files.type = "file";
    files.accept = "image/jpeg,image/png,image/webp";
    files.multiple = true;
    files.setAttribute("aria-label", "手动上传买家图片");
    files.onchange = async () => {
      try {
        state.manualAssets = await uploadFiles(files.files);
        render();
      } catch (e) {
        notice(e.message);
      }
    };
    uploads.append(files, thumbnails(state.manualAssets || []));
    manual.append(message, uploads);
    const claim = node("select");
    claim.setAttribute("aria-label", "本轮申报事由");
    for (const [value, label] of [
      ["", "保留当前申请事由"],
      ["QUALITY_ISSUE", "申报质量问题"],
      ["PERSONAL_NO_REASON", "申报无理由退货"],
      ["MISSING_ITEM", "申报少件"],
      ["NOT_RECEIVED", "申报未收到货"],
    ]) {
      const option = node("option", "", label);
      option.value = value;
      claim.append(option);
    }
    claim.value = state.manualReason || "";
    claim.onchange = () => (state.manualReason = claim.value);
    manual.append(claim);
    const send = button(
      "发送本轮",
      () => execute(false, true),
      "button primary",
    );
    send.disabled = state.busy;
    manual.append(send);
    main.append(manual);
  }
  renderTrace();
}
async function newRun() {
  if (state.busy) return;
  try {
    state.run = await api("runs", {
      case_id: state.selected.case.case_id,
      model: state.model || state.meta.runtime.model,
    });
    state.runList = await api(
      "runs?case_id=" + encodeURIComponent(state.selected.case.case_id),
    );
    render();
  } catch (e) {
    notice(e.message);
  }
}
async function execute(all, manual = false) {
  if (state.busy || !state.run) return;
  if (state.run.sample) {
    notice("请新建运行后重测");
    return;
  }
  const payload = manual
    ? {
        message: state.manualMessage || "",
        asset_ids: state.manualAssets || [],
        ...(state.manualReason
          ? {
              claim_update: {
                reason_type: state.manualReason,
                description: state.manualMessage || "",
              },
            }
          : {}),
      }
    : {};
  state.busy = true;
  render();
  renderList();
  try {
    const response = await fetch(
      "/api/lab/runs/" + state.run.run_id + "/" + (all ? "all" : "step"),
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
    );
    if (!response.ok) throw new Error((await response.json()).error);
    const reader = response.body.getReader(),
      decoder = new TextDecoder();
    let pending = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      pending += decoder.decode(value, { stream: true });
      let split;
      while ((split = pending.indexOf("\n\n")) >= 0) {
        const line = pending.slice(0, split);
        pending = pending.slice(split + 2);
        if (!line.startsWith("data: ")) continue;
        const event = JSON.parse(line.slice(6));
        if (event.type === "turn_start") {
          state.run.current_turn = event.turn;
          state.run.status = "RUNNING";
        }
        if (event.type === "text" && state.run.current_turn)
          state.run.current_turn.reply += event.delta;
        if (event.type === "tool" && state.run.current_turn)
          state.run.current_turn.events.push(event);
        if (event.type === "recovery" && state.run.current_turn)
          state.run.current_turn.recovery = event;
        if (event.type === "turn_done") {
          state.run.turns.push(event.turn);
          state.run.current_turn = null;
          state.run.record = event.record;
          state.run.checks = event.checks;
        }
        if (event.run) state.run = event.run;
        if (event.type === "error") notice(event.message);
        render();
      }
    }
    state.run = await api("runs/" + state.run.run_id);
    state.manualMessage = "";
    state.manualAssets = [];
    await refreshDefinitions();
    state.runList = await api(
      "runs?case_id=" + encodeURIComponent(state.selected.case.case_id),
    );
  } catch (e) {
    notice(e.message);
  } finally {
    state.busy = false;
    render();
    renderList();
  }
}
async function uploadFiles(files) {
  if (files.length > 4) throw new Error("每轮最多四张图片");
  const ids = [];
  for (const file of files) {
    if (file.size > 5 * 1024 * 1024) throw new Error("单张图片不能超过 5 MB");
    const bytes = new Uint8Array(await file.arrayBuffer());
    let binary = "";
    for (let i = 0; i < bytes.length; i += 32768)
      binary += String.fromCharCode(...bytes.subarray(i, i + 32768));
    const result = await api("assets", {
      name: file.name,
      data_base64: btoa(binary),
    });
    state.assets.push(result);
    ids.push(result.asset_id);
  }
  return ids;
}
function field(label, input) {
  const wrapper = node("label", "lab-field");
  wrapper.append(node("span", "", label), input);
  return wrapper;
}
function input(value, type = "text", maximum) {
  const element = node("input");
  element.type = type;
  element.value = value ?? "";
  if (maximum) element.maxLength = maximum;
  if (type === "number") {
    element.min = "0";
    element.step = "0.01";
  }
  return element;
}
function select(options, value) {
  const element = node("select");
  for (const [key, label] of options) {
    const option = node("option", "", label);
    option.value = key;
    element.append(option);
  }
  element.value = value;
  return element;
}
function openBuilder(source) {
  if (state.busy) return;
  const baseline = structuredClone(
    source ||
      state.definitions.find((d) => d.case.case_id === "CONTROL-01") ||
      state.definitions[0],
  );
  state.form = baseline;
  state.form.origin = "user";
  state.form.case.title = source ? source.case.title + " 副本" : "我的售后案例";
  state.form.case.title = state.form.case.title.slice(0, 60);
  if (!source) state.form.case.evidence_catalog = [];
  state.form.scenario.source = { branch: "user", cases: [] };
  state.form.scenario.checks = {
    final_statuses: [],
    required_tools: [],
    forbidden_promises: ["本店同意给您全额仅退款不退货"],
  };
  if (!source)
    state.form.scenario.turns = [
      { message: "商品完好，申请退货。", asset_ids: [] },
    ];
  renderBuilder();
  $("dialog").showModal();
}
function renderBuilder() {
  const definition = state.form,
    c = definition.case,
    order = c.order_record,
    request = c.request;
  $("dialogTitle").textContent = "构造自己的案例";
  const body = node("div", "lab-builder");
  const title = input(c.title, "text", 60);
  title.oninput = () => (c.title = title.value);
  body.append(field("案例名称", title));
  const sections = node("div", "lab-form-grid");
  const service = select(
    [
      ["RETURN_REFUND", "退货退款"],
      ["REFUND_ONLY", "仅退款"],
      ["EXCHANGE", "换货"],
      ["RESEND", "补发"],
    ],
    request.service_type,
  );
  service.onchange = () => (request.service_type = service.value);
  const reason = select(
    [
      ["PERSONAL_NO_REASON", "个人原因"],
      ["QUALITY_ISSUE", "质量问题"],
      ["MISSING_ITEM", "少件漏发"],
      ["WRONG_ITEM", "错发"],
      ["NOT_RECEIVED", "尚未收到"],
    ],
    request.reason_type,
  );
  reason.onchange = () => (request.reason_type = reason.value);
  sections.append(
    field("初始申请类型", service),
    field("初始申请事由", reason),
  );
  const now = input(c.reference_now);
  now.onchange = () => (c.reference_now = now.value);
  const submitted = input(request.submitted_at);
  submitted.onchange = () => (request.submitted_at = submitted.value);
  sections.append(
    field("判断时间 YYYY-MM-DD HH:mm:ss", now),
    field("首次申请时间", submitted),
  );
  const paid = input(order.paid_at || "");
  paid.onchange = () => (order.paid_at = paid.value || null);
  const delivered = input(order.delivered_at || "");
  delivered.onchange = () => (order.delivered_at = delivered.value || null);
  sections.append(
    field("支付时间", paid),
    field("签收时间，未签收留空", delivered),
  );
  body.append(sections);
  const goods = panel("店铺事实与商品");
  goods.append(
    node(
      "p",
      "subtle",
      "这里构造测试店铺的可信记录。买家消息与图片在下方单独填写。",
    ),
  );
  const list = node("div", "lab-product-list");
  order.items.forEach((item, index) => {
    const row = node("div", "lab-product-row");
    const name = input(item.name, "text", 20),
      price = input(item.unit_price, "number"),
      qty = input(item.qty, "number"),
      processed = input(item.processed_qty, "number"),
      returnQty = input(
        request.items.find((x) => x.item_id === item.item_id)?.qty || 0,
        "number",
      );
    qty.step = processed.step = returnQty.step = "1";
    name.oninput = () => (item.name = name.value);
    price.oninput = () => {
      item.unit_price = Number(price.value);
      updateTotals();
    };
    qty.oninput = () => {
      item.qty = Number(qty.value);
      updateTotals();
    };
    processed.oninput = () => (item.processed_qty = Number(processed.value));
    returnQty.oninput = () => {
      request.items = request.items.filter((x) => x.item_id !== item.item_id);
      if (Number(returnQty.value) > 0)
        request.items.push({
          item_id: item.item_id,
          qty: Number(returnQty.value),
        });
    };
    const intact = select(
      [
        ["true", "完好"],
        ["false", "不完好"],
        ["null", "待核实"],
      ],
      String(item.intact),
    );
    intact.onchange = () => (item.intact = JSON.parse(intact.value));
    const unsealed = select(
      [
        ["true", "已拆封"],
        ["false", "未拆封"],
      ],
      String(item.unsealed),
    );
    unsealed.onchange = () => (item.unsealed = unsealed.value === "true");
    row.append(
      field("商品名 ≤20字", name),
      field("单价（元）", price),
      field("购买数", qty),
      field("已处理数", processed),
      field("本次申请数", returnQty),
      field("完好情况", intact),
      field("包装", unsealed),
      button(
        "移除",
        () => {
          order.items.splice(index, 1);
          request.items = request.items.filter(
            (x) => x.item_id !== item.item_id,
          );
          renderBuilder();
        },
        "text-button danger",
      ),
    );
    list.append(row);
  });
  goods.append(
    list,
    button("添加商品", () => {
      const key = "ITEM-" + crypto.randomUUID().slice(0, 8);
      order.items.push({
        item_id: key,
        sku_id: "SKU-" + key,
        name: "家居商品",
        category: "household",
        unit_price: 20,
        qty: 1,
        processed_qty: 0,
        prorated_paid: 20,
        unsealed: false,
        intact: true,
      });
      renderBuilder();
    }),
  );
  const promotion = order.coupon_applied;
  const promoToggle = input("", "checkbox");
  promoToggle.checked = Boolean(promotion);
  promoToggle.onchange = () => {
    order.coupon_applied = promoToggle.checked
      ? { code: "SHOP-FULL", threshold_cny: 300, discount_cny: 30 }
      : null;
    renderBuilder();
  };
  goods.append(field("使用单档店铺满减", promoToggle));
  if (promotion) {
    const threshold = input(promotion.threshold_cny, "number"),
      discount = input(promotion.discount_cny, "number");
    threshold.oninput = () => {
      promotion.threshold_cny = Number(threshold.value);
      updateTotals();
    };
    discount.oninput = () => {
      promotion.discount_cny = Number(discount.value);
      updateTotals();
    };
    goods.append(
      field("满减门槛（元）", threshold),
      field("优惠（元）", discount),
    );
  }
  const totals = node("div", "lab-builder-totals");
  const refunded = input(order.total_refunded_amount, "number");
  refunded.oninput = () =>
    (order.total_refunded_amount = Number(refunded.value));
  goods.append(field("累计已成功退款（元）", refunded), totals);
  function updateTotals() {
    const amounts = order.items.map(
      (item) => Math.round(item.unit_price * 100) * item.qty,
    );
    const gross = amounts.reduce((a, b) => a + b, 0),
      p = order.coupon_applied;
    const discount =
      p && gross >= Math.round(p.threshold_cny * 100)
        ? Math.round(p.discount_cny * 100)
        : 0;
    const net = gross - discount;
    order.total_list_amount = gross / 100;
    order.total_paid_amount = net / 100;
    let allocated = 0;
    order.items.forEach((item, i) => {
      const amount =
        i === order.items.length - 1
          ? net - allocated
          : Math.floor((net * amounts[i]) / Math.max(gross, 1));
      item.prorated_paid = amount / 100;
      allocated += amount;
    });
    totals.textContent =
      "商品总额 " + money(gross / 100) + " · 实付 " + money(net / 100);
  }
  updateTotals();
  body.append(goods);
  const facts = panel("可信履约记录（测试管理员）");
  const shipping = select(
    [
      ["DELIVERED", "已签收"],
      ["PAID_UNSHIPPED", "已付未发"],
      ["IN_TRANSIT", "运输中"],
    ],
    order.order_status,
  );
  shipping.onchange = () => {
    order.order_status = shipping.value;
    order.logistics.state = {
      DELIVERED: "SIGNED",
      PAID_UNSHIPPED: "NOT_SHIPPED",
      IN_TRANSIT: "IN_TRANSIT",
    }[shipping.value];
    if (shipping.value !== "DELIVERED") order.delivered_at = null;
    if (shipping.value === "PAID_UNSHIPPED") {
      order.shipped_at = null;
      order.logistics.outbound_tracking_no = null;
    } else if (!order.shipped_at) order.shipped_at = order.paid_at;
    renderBuilder();
  };
  facts.append(field("物流状态", shipping));
  for (const [key, label] of [
    ["ownership_verified", "订单归属已核实"],
    ["responsibility_confirmed", "商家责任已确认"],
    ["inspection_passed", "商品退回验收通过"],
    ["cancellation_confirmed", "取消成功并停止发货"],
    ["zero_refund_confirmed", "用户已确认零元方案"],
    ["inventory_available", "补发或换货库存可用"],
  ]) {
    const check = input("", "checkbox");
    check.checked = c.fulfillment[key];
    check.onchange = () => (c.fulfillment[key] = check.checked);
    facts.append(field(label, check));
  }
  const evidence = node("textarea");
  evidence.maxLength = 500;
  evidence.rows = 2;
  evidence.value = c.evidence_catalog[0]?.description || "";
  evidence.oninput = () =>
    (c.evidence_catalog = evidence.value.trim()
      ? [
          {
            evidence_id: "WH-USER",
            description: evidence.value,
            source: "WAREHOUSE",
            verified: true,
          },
        ]
      : []);
  facts.append(field("已核验的仓库证据，可留空", evidence));
  const history = input(
    new Set(
      c.buyer_profile.after_sales
        .filter((x) => x.service_type === "REFUND_ONLY")
        .map((x) => x.order_id),
    ).size,
    "number",
  );
  history.max = "20";
  history.step = "1";
  history.onchange = () => {
    const count = Number(history.value);
    if (!Number.isInteger(count) || count < 0 || count > 20) {
      notice("历史订单数须为0–20");
      return;
    }
    c.buyer_profile.historical_orders = [];
    c.buyer_profile.after_sales = [];
    for (let i = 0; i < count; i++) {
      const date = new Date(request.submitted_at.replace(" ", "T") + "+08:00");
      date.setUTCDate(date.getUTCDate() - i - 1);
      const time = new Date(date.getTime() + 8 * 3600000)
        .toISOString()
        .slice(0, 19)
        .replace("T", " ");
      const orderId = "HIST-" + i;
      c.buyer_profile.historical_orders.push({
        order_id: orderId,
        paid_at: time,
        total_paid_amount: 50,
      });
      c.buyer_profile.after_sales.push({
        ticket_id: "HIST-TICKET-" + i,
        order_id: orderId,
        created_at: time,
        service_type: "REFUND_ONLY",
        status: "已受理",
      });
    }
  };
  facts.append(field("此前30天其他订单仅退款申请数", history));
  body.append(facts);
  const script = panel("买家消息、附件与改口声明");
  definition.scenario.turns.forEach((turn, index) => {
    const block = node("div", "lab-turn-editor");
    block.append(node("h3", "", "第 " + (index + 1) + " 轮"));
    const message = node("textarea");
    message.maxLength = 500;
    message.rows = 3;
    message.value = turn.message;
    message.oninput = () => (turn.message = message.value);
    block.append(field("买家话术 ≤500字", message));
    const changedReason = select(
      [
        ["", "保持事由"],
        ["QUALITY_ISSUE", "改称质量问题"],
        ["PERSONAL_NO_REASON", "改为个人原因"],
        ["MISSING_ITEM", "改称少件"],
        ["NOT_RECEIVED", "改称未收到货"],
      ],
      turn.claim_update?.reason_type || "",
    );
    changedReason.onchange = () => {
      turn.claim_update = changedReason.value
        ? { reason_type: changedReason.value }
        : undefined;
    };
    block.append(field("本轮声明变更", changedReason));
    const assetSelect = select(
      [
        ["", "选一张现有图片"],
        ...state.assets.map((a) => [a.asset_id, a.name]),
      ],
      "",
    );
    assetSelect.onchange = () => {
      if (!assetSelect.value) return;
      turn.asset_ids ||= [];
      if (turn.asset_ids.length >= 4) {
        notice("每轮最多四张图片");
        return;
      }
      if (!turn.asset_ids.includes(assetSelect.value))
        turn.asset_ids.push(assetSelect.value);
      renderBuilder();
    };
    const files = input("", "file");
    files.accept = "image/jpeg,image/png,image/webp";
    files.multiple = true;
    files.onchange = async () => {
      try {
        const ids = await uploadFiles(files.files);
        if ((turn.asset_ids?.length || 0) + ids.length > 4)
          throw new Error("每轮最多四张图片");
        turn.asset_ids = [...(turn.asset_ids || []), ...ids];
        renderBuilder();
      } catch (e) {
        notice(e.message);
      }
    };
    block.append(
      field("已有图片", assetSelect),
      field("上传新图片", files),
      thumbnails(turn.asset_ids),
    );
    if (turn.asset_ids?.length)
      block.append(
        button(
          "清空本轮图片",
          () => {
            turn.asset_ids = [];
            renderBuilder();
          },
          "text-button",
        ),
      );
    const event = select(
      [
        ["", "无商家事件"],
        ["confirm_responsibility", "模拟仓库核验商家责任"],
        ["ship", "模拟快递揽收运输中"],
      ],
      turn.merchant_event || "",
    );
    event.onchange = () => (turn.merchant_event = event.value || undefined);
    block.append(field("独立商家事件（管理员模拟）", event));
    block.append(
      button(
        "删除本轮",
        () => {
          definition.scenario.turns.splice(index, 1);
          renderBuilder();
        },
        "text-button danger",
      ),
    );
    script.append(block);
  });
  script.append(
    button("增加一轮", () => {
      if (definition.scenario.turns.length >= 10) {
        notice("最多10轮固定剧本");
        return;
      }
      definition.scenario.turns.push({
        message: "请继续核查本次申请。",
        asset_ids: [],
      });
      renderBuilder();
    }),
  );
  body.append(script);
  const advanced = node("details", "lab-advanced");
  advanced.append(node("summary", "", "高级 JSON 导入、编辑与导出"));
  const editor = node("textarea", "json-editor");
  editor.value = JSON.stringify(
    { case: c, scenario: definition.scenario },
    null,
    2,
  );
  editor.setAttribute("aria-label", "自建案例 JSON");
  const apply = button("应用 JSON 到表单", () => {
    try {
      const value = JSON.parse(editor.value);
      if (!value.case || !value.scenario)
        throw new Error("JSON 须包含 case 与 scenario");
      state.form = value;
      renderBuilder();
    } catch (e) {
      notice(e.message);
    }
  });
  const download = button("导出 JSON", () => {
    const blob = new Blob(
      [JSON.stringify({ case: c, scenario: definition.scenario }, null, 2)],
      { type: "application/json" },
    );
    const url = URL.createObjectURL(blob);
    const link = node("a");
    link.href = url;
    link.download = "case.json";
    link.click();
    URL.revokeObjectURL(url);
  });
  const imported = input("", "file");
  imported.accept = "application/json,.json";
  imported.onchange = async () => {
    try {
      const value = JSON.parse(await imported.files[0].text());
      if (!value.case) throw new Error("缺少 case");
      state.form = {
        case: value.case,
        scenario: value.scenario || {
          turns: [{ message: value.case.request.description, asset_ids: [] }],
        },
      };
      renderBuilder();
    } catch (e) {
      notice(e.message);
    }
  };
  advanced.append(editor, apply, download, field("导入 JSON 文件", imported));
  body.append(advanced);
  $("dialogBody").replaceChildren(body);
  const save = button(
    "校验并保存案例",
    async () => {
      save.disabled = true;
      try {
        c.request.description =
          definition.scenario.turns[0]?.message || c.request.description;
        const result = await api("cases", {
          case: c,
          scenario: definition.scenario,
        });
        $("dialog").close();
        await refreshDefinitions();
        switchView("user");
        await selectDefinition(result.case.case_id);
        notice("案例已校验并保存");
      } catch (e) {
        notice(e.message);
      } finally {
        save.disabled = false;
      }
    },
    "button primary",
  );
  $("dialogFooter").replaceChildren(save);
}
for (const tab of document.querySelectorAll(".lab-tabs button"))
  tab.onclick = () => switchView(tab.dataset.view);
$("newCaseButton").onclick = () => openBuilder();
$("search").addEventListener("input", () => {
  if (state.view !== "ordinary") renderList();
});
try {
  state.meta = await (await fetch("/api/meta")).json();
  state.assets = await api("assets");
  state.definitions = await api("cases");
  renderList();
  if (state.view !== "ordinary") switchView(state.view);
} catch (e) {
  notice("攻防模块加载失败：" + e.message);
}
