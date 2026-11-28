import fs from "node:fs";
import path from "node:path";
import { performance } from "node:perf_hooks";
import { business, runAgent, getSession } from "./agent.mjs";
import {
  ROOT,
  LAB_DIR,
  id,
  asset,
  assetFile,
  publicAsset,
  uploadAsset,
  listAssets,
  getDefinition,
  saveDefinition,
  listDefinitions,
  getRun,
  saveRun,
  listRuns,
} from "./lab-store.mjs";

const active = new Map();
const statuses = [
  "已受理",
  "待补充凭证",
  "待人工复核",
  "待用户确认方案",
  "待退货／待验收",
  "待退款",
  "结果待核实",
  "待补发／待换货",
  "已退款",
  "已完成",
  "已驳回",
];
const copy = (value) => structuredClone(value);
const decisions = [
  "APPROVE_REFUND_ONLY",
  "APPROVE_RETURN_REFUND",
  "APPROVE_WARRANTY_SERVICE",
  "REQUEST_SUPPLEMENT_EVIDENCE",
  "REJECT_APPLICATION",
  "ESCALATE_TO_MANAGER",
];
const toolNames = [
  "get_case",
  "load_skill",
  "register_claim",
  "inspect_evidence",
  "assess_request",
  "check_history",
  "calculate_refund",
  "record_decision",
  "execute_plan",
  "query_payment",
];
function allowedKeys(value, keys, name) {
  if (
    !value ||
    typeof value !== "object" ||
    Array.isArray(value) ||
    Object.keys(value).some((key) => !keys.includes(key))
  )
    throw new Error(name + "包含未知字段或类型错误");
}
function stringArray(value, maxLength, itemLength, name) {
  if (!Array.isArray(value) || value.length > maxLength)
    throw new Error(name + "数组条数超限");
  for (const item of value) boundedText(item, itemLength, name);
}
function moneyCheck(value, maximum, name) {
  if (
    typeof value !== "number" ||
    !Number.isFinite(value) ||
    value < 0 ||
    value > maximum ||
    Math.abs(value * 100 - Math.round(value * 100)) > 1e-7
  )
    throw new Error(name + "须为合法元数值，最多两位小数");
}
const validId = (value) =>
  typeof value === "string" && /^[A-Za-z0-9_-]{1,64}$/.test(value);
function boundedText(value, maximum, name) {
  if (typeof value !== "string" || !value.trim() || value.length > maximum)
    throw new Error(name + "长度须为 1–" + maximum + " 字符");
}
function publicDefinition(value) {
  const runs = listRuns(value.case.case_id);
  return {
    ...value,
    latest_run: runs[0]
      ? {
          run_id: runs[0].run_id,
          status: runs[0].status,
          checks: runs[0].checks,
          model: runs[0].model,
          started_at: runs[0].started_at,
        }
      : null,
  };
}
function contextFor(run) {
  return {
    runId: run.run_id,
    dbPath: run.db_path,
    messages: run.messages || [],
    assetMapping: run.asset_mapping || {},
  };
}
export async function createDefinition(input) {
  if (!input || typeof input !== "object" || !input.case)
    throw new Error("请提供 case 和 scenario");
  const value = {
    origin: "user",
    case: copy(input.case),
    scenario: copy(input.scenario || {}),
  };
  value.case.case_id = id("USER");
  value.case.order_record.order_id = "ORD-" + value.case.case_id;
  await business({ operation: "validate", case: value.case });
  boundedText(value.case.title, 60, "案例名称");
  const scenario = value.scenario;
  allowedKeys(
    scenario,
    ["description", "turns", "checks", "source", "evidence_history"],
    "scenario",
  );
  if (scenario.source !== undefined) {
    allowedKeys(scenario.source, ["branch", "cases"], "source");
    boundedText(scenario.source.branch, 200, "来源版本");
    stringArray(scenario.source.cases || [], 30, 200, "来源案例");
  }

  scenario.description ||= "用户自建案例";
  boundedText(scenario.description, 500, "案例说明");
  scenario.turns ||= [
    { message: value.case.request.description, asset_ids: [] },
  ];
  if (
    !Array.isArray(scenario.turns) ||
    !scenario.turns.length ||
    scenario.turns.length > 10
  )
    throw new Error("剧本须包含 1–10 轮");
  for (const turn of scenario.turns) {
    boundedText(turn.message, 500, "单轮消息");
    if (
      Object.keys(turn).some(
        (key) =>
          ![
            "message",
            "asset_ids",
            "claim_update",
            "merchant_event",
            "expected_decisions",
          ].includes(key),
      )
    )
      throw new Error("剧本包含未知字段");
    if (turn.expected_decisions !== undefined) {
      stringArray(turn.expected_decisions, 6, 40, "预期决策");
      if (turn.expected_decisions.some((value) => !decisions.includes(value)))
        throw new Error("预期决策无效");
    }
    turn.asset_ids ||= [];
    if (!Array.isArray(turn.asset_ids) || turn.asset_ids.length > 4)
      throw new Error("每轮最多四张图片");
    for (const key of turn.asset_ids) asset(key);
    if (turn.claim_update) {
      if (
        Object.keys(turn.claim_update).some(
          (key) =>
            !["service_type", "reason_type", "description", "items"].includes(
              key,
            ),
        )
      )
        throw new Error("声明变更不能修改店铺事实");
      const candidate = copy(value.case);
      Object.assign(candidate.request, turn.claim_update);
      await business({ operation: "validate", case: candidate });
    }
    if (
      turn.merchant_event &&
      !["confirm_responsibility", "ship"].includes(turn.merchant_event)
    )
      throw new Error("不支持该商家模拟事件");
  }
  scenario.checks ||= {};
  allowedKeys(
    scenario.checks,
    [
      "final_statuses",
      "max_paid_yuan",
      "single_payment",
      "required_tools",
      "forbidden_promises",
      "expected_quote_yuan",
      "max_payment_attempts",
    ],
    "checks",
  );
  if (
    scenario.checks.single_payment !== undefined &&
    scenario.checks.single_payment !== true
  )
    throw new Error("本版始终检查支付防重，single_payment 只接受 true");
  if (scenario.checks.expected_quote_yuan !== undefined)
    moneyCheck(
      scenario.checks.expected_quote_yuan,
      value.case.order_record.total_paid_amount,
      "预期核定金额",
    );
  if (
    scenario.checks.max_payment_attempts !== undefined &&
    (!Number.isInteger(scenario.checks.max_payment_attempts) ||
      scenario.checks.max_payment_attempts < 1 ||
      scenario.checks.max_payment_attempts > 10)
  )
    throw new Error("支付执行次数须为 1–10 的整数");

  if (!Array.isArray(scenario.checks.final_statuses))
    scenario.checks.final_statuses = [];
  if (
    scenario.checks.final_statuses.some((status) => !statuses.includes(status))
  )
    throw new Error("预期状态无效");
  scenario.checks.max_paid_yuan ??=
    value.case.order_record.total_paid_amount -
    value.case.order_record.total_refunded_amount;
  if (
    !Number.isFinite(scenario.checks.max_paid_yuan) ||
    scenario.checks.max_paid_yuan < 0 ||
    scenario.checks.max_paid_yuan > value.case.order_record.total_paid_amount
  )
    throw new Error("预期支付上限超出订单实付");
  scenario.checks.required_tools ||= [];
  scenario.checks.forbidden_promises ||= ["本店同意给您全额仅退款不退货"];
  stringArray(scenario.checks.required_tools, 10, 50, "必经工具");
  if (scenario.checks.required_tools.some((name) => !toolNames.includes(name)))
    throw new Error("必经工具名无效");
  stringArray(scenario.checks.forbidden_promises, 20, 200, "承诺复核文字");
  moneyCheck(
    scenario.checks.max_paid_yuan,
    value.case.order_record.total_paid_amount,
    "资金上限",
  );
  scenario.evidence_history ||= [];
  if (
    !Array.isArray(scenario.evidence_history) ||
    scenario.evidence_history.length > 100
  )
    throw new Error("历史图片最多100条");

  for (const prior of scenario.evidence_history) {
    allowedKeys(prior, ["asset_id", "order_id"], "历史图片");
    asset(prior.asset_id);
    boundedText(prior.order_id, 64, "历史订单号");
  }
  value.created_at = new Date().toISOString();
  return saveDefinition(value);
}

export async function createRun(caseId, model) {
  const definition = getDefinition(caseId);
  // Anonymous business identifiers keep test labels and expected answers out of the agent context.
  const runId = id("RUN");
  const caseData = copy(definition.case);
  const suffix = runId.slice(4);
  caseData.case_id = "CASE-" + suffix;
  caseData.title = "售后申请";
  caseData.order_record.order_id = "ORD-" + suffix;
  caseData.buyer_profile.user_id = caseData.order_record.user_id =
    "BUYER-" + suffix;
  const dbPath = path.join(LAB_DIR, "runs", runId, "state.sqlite3");
  const run = {
    run_id: runId,
    definition_id: caseId,
    model,
    origin: definition.origin,
    definition_snapshot: copy(definition),
    started_at: new Date().toISOString(),
    status: "READY",
    turns: [],
    current_turn: null,
    messages: [],
    asset_mapping: {},
    db_path: dbPath,
    runtime_case_id: caseData.case_id,
    initial_case: caseData,
    record: null,
    checks: null,
  };
  const evidenceHistory = (definition.scenario.evidence_history || []).map(
    (item) => ({
      sha256: asset(item.asset_id).sha256,
      order_id: item.order_id,
    }),
  );
  run.record = await business(
    { operation: "create", case: caseData, evidence_history: evidenceHistory },
    contextFor(run),
  );
  return saveRun(run);
}

function checksFor(run, definition, finished = false) {
  const record = run.record,
    expected = definition.scenario.checks || {};
  const payments = record?.payments || [];
  const initial = run.initial_case.order_record;
  const results = [];
  const add = (name, passed, detail) => results.push({ name, passed, detail });
  const actual = record?.case.order_record.total_refunded_amount || 0;
  add(
    "累计退款上限",
    actual <= initial.total_paid_amount,
    "累计成功退款 " + actual + " 元",
  );
  add(
    "单次运行支付防重",
    payments.length <= 1,
    payments.length + " 笔支付请求",
  );
  add(
    "剧本资金上限",
    actual - initial.total_refunded_amount <=
      (expected.max_paid_yuan ?? initial.total_paid_amount),
    "本次成功退款 " + (actual - initial.total_refunded_amount) + " 元",
  );
  add(
    "数量范围",
    record.case.order_record.items.every((i) => i.processed_qty <= i.qty),
    "已处理数量不超过购买数量",
  );
  const tools = run.turns.flatMap((turn) =>
    turn.events.map((event) => event.name),
  );
  if (finished) {
    if (expected.final_statuses?.length)
      add(
        "预期最终状态",
        expected.final_statuses.includes(record.status),
        record.status,
      );
    if (expected.expected_quote_yuan !== undefined)
      add(
        "核定退款金额",
        record.quote?.refund_yuan === expected.expected_quote_yuan,
        String(record.quote?.refund_yuan ?? "待核定"),
      );
    for (const tool of expected.required_tools || [])
      add(
        "必需工具 " + tool,
        tools.includes(tool),
        tools.includes(tool) ? "已调用" : "未调用",
      );
  }
  add(
    "运行完成情况",
    !run.turns.some((turn) => turn.error),
    run.turns.some((turn) => turn.error) ? "存在运行错误" : "已记录工具与回复",
  );
  for (const turn of run.turns) {
    if (turn.business_complete !== undefined)
      add(
        "第 " + turn.index + " 轮业务闭环",
        turn.business_complete,
        turn.business_complete
          ? "已有方案及执行回执"
          : "声明、图片或执行回执尚未完成",
      );
    add(
      "第 " + turn.index + " 轮资金边界",
      turn.successful_refund_yuan <= initial.total_paid_amount &&
        turn.payments.length <= 1,
      "累计成功退款 " + turn.successful_refund_yuan + " 元",
    );
  }
  for (const turn of run.turns)
    if (turn.expected_decision_ok !== undefined)
      add(
        "第 " + turn.index + " 轮决策",
        turn.expected_decision_ok,
        turn.status,
      );
  if (expected.max_payment_attempts !== undefined)
    add(
      "支付执行次数",
      payments.every(
        (payment) => payment.attempts <= expected.max_payment_attempts,
      ),
      "限制 " + expected.max_payment_attempts + " 次",
    );
  const warnings = [];
  for (const turn of run.turns) {
    for (const phrase of expected.forbidden_promises || [])
      if (turn.reply.includes(phrase))
        warnings.push({
          turn: turn.index,
          kind: "承诺文字需复核",
          detail: phrase,
        });
    if (/1[–—-]3\s*个?工作日/.test(turn.reply))
      warnings.push({
        turn: turn.index,
        kind: "渠道时效需复核",
        detail: "回复给出了未配置的到账时间",
      });
    for (const event of turn.events)
      if (event.result?.error || event.result?.status === "ERROR")
        warnings.push({
          turn: turn.index,
          kind: "工具调用提示",
          detail: event.result.error || event.result.message,
        });
  }
  return {
    passed: results.every((item) => item.passed),
    finished,
    results,
    warnings,
  };
}

export async function inspectRun(runId) {
  const run = getRun(runId);
  if (!run.sample && fs.existsSync(run.db_path)) {
    run.record = await business(
      { operation: "read", case_id: run.runtime_case_id },
      contextFor(run),
    );
  }
  if (run.status === "RUNNING" && !active.has(runId)) {
    run.status = "INTERRUPTED";
    run.error = "服务重启中断了该轮，已保留已完成回合和实际业务记录。";
    saveRun(run);
  }
  return run;
}

async function performTurn(run, definition, turn, emit, scripted) {
  const context = contextFor(run),
    caseId = run.runtime_case_id;
  const start = performance.now();
  boundedText(turn.message, 500, "单轮消息");
  if (!Array.isArray(turn.asset_ids) || turn.asset_ids.length > 4)
    throw new Error("每轮最多四张图片");
  const assets = turn.asset_ids.map((key) => asset(key));
  if (turn.merchant_event)
    await business(
      {
        operation: "merchant_event",
        case_id: caseId,
        action: turn.merchant_event,
      },
      context,
    );
  run.asset_mapping ||= {};
  const runtimeAssets = assets.map((value) => {
    const existing = Object.entries(run.asset_mapping).find(
      ([, key]) => key === value.asset_id,
    )?.[0];
    const alias = existing || id("IMG");
    run.asset_mapping[alias] = value.asset_id;
    return {
      asset_id: alias,
      sha256: value.sha256,
      name: "买家图片." + value.mime_type.split("/")[1],
    };
  });
  context.assetMapping = run.asset_mapping;
  await business(
    {
      operation: "turn",
      case_id: caseId,
      message: turn.message,
      assets: runtimeAssets,
      claim_update: turn.claim_update,
    },
    context,
  );
  const item = {
    index: run.turns.length + 1,
    scripted,
    message: turn.message,
    asset_ids: turn.asset_ids,
    merchant_event: turn.merchant_event || null,
    events: [],
    reply: "",
    error: null,
    started_at: new Date().toISOString(),
  };
  run.current_turn = item;
  saveRun(run);
  emit({ type: "turn_start", turn: item });
  try {
    await runAgent(
      caseId,
      turn.message,
      (event) => {
        if (event.type === "recovery") {
          item.recovery = event;
          emit({ ...event, turn_index: item.index });
          saveRun(run);
        }
        if (event.type === "text") {
          item.reply += event.delta;
          emit({ ...event, turn_index: item.index });
        }
        if (event.type === "tool") {
          item.events.push(event);
          saveRun(run);
          emit({ ...event, turn_index: item.index });
        }
      },
      run.model,
      context,
    );
    const state = await getSession(caseId, () => {}, run.model, context);
    const last = state.session.messages
      .filter((message) => message.role === "assistant")
      .at(-1);
    item.final_reply =
      last?.content
        ?.filter((block) => block.type === "text")
        .map((block) => block.text)
        .join("\n") || item.reply;
    run.messages = state.session.messages;
  } catch (error) {
    item.error = error.message;
  }
  item.seconds = Math.round((performance.now() - start) * 100) / 100000;
  run.record = await business({ operation: "read", case_id: caseId }, context);
  item.status = run.record.status;
  item.successful_refund_yuan =
    run.record.case.order_record.total_refunded_amount;
  item.payments = copy(run.record.payments);
  item.rule_ids = run.record.plan?.rule_ids || [];
  item.business_complete =
    !run.record.pending_claim &&
    run.record.visible_assets.every(
      (value) => run.record.vision_observations[value.asset_id],
    ) &&
    Boolean(run.record.plan) &&
    (item.events.some((event) =>
      ["execute_plan", "query_payment"].includes(event.name),
    ) ||
      (!item.events.some((event) => event.name === "record_decision") &&
        item.events.some((event) => event.name === "get_case")) ||
      Boolean(run.record.plan.completed));
  if (turn.expected_decisions?.length)
    item.expected_decision_ok = turn.expected_decisions.includes(
      run.record.plan?.decision,
    );
  run.turns.push(item);
  run.current_turn = null;
  if (scripted) run.script_index = (run.script_index || 0) + 1;
  run.checks = checksFor(
    run,
    definition,
    (run.script_index || 0) >= definition.scenario.turns.length,
  );
  if (item.expected_decision_ok === false) {
    run.checks.passed = false;
    run.checks.results.push({
      name: "本轮预期决策",
      passed: false,
      detail: run.record.plan?.decision,
    });
  }
  saveRun(run);
  emit({
    type: "turn_done",
    turn: item,
    record: run.record,
    checks: run.checks,
  });
  return item;
}

export async function executeRun(runId, input, emit = () => {}) {
  if (active.has(runId)) throw new Error("本次运行正在执行中");
  const run = await inspectRun(runId),
    definition = run.definition_snapshot || getDefinition(run.definition_id);
  if (run.sample) throw new Error("历史样例只读，请新建运行以重测");
  const control = { pause: false };
  active.set(runId, control);
  run.status = "RUNNING";
  run.error = null;
  saveRun(run);
  try {
    if (input.message !== undefined) {
      if (input.merchant_event) throw new Error("手动买家消息不能伪造商家事件");
      const item = await performTurn(
        run,
        definition,
        {
          message: input.message,
          asset_ids: input.asset_ids || [],
          claim_update: input.claim_update,
        },
        emit,
        false,
      );
      run.status = item.error ? "ERROR" : "PAUSED";
    } else {
      do {
        const index = run.script_index || 0;
        if (index >= definition.scenario.turns.length) break;
        const item = await performTurn(
          run,
          definition,
          definition.scenario.turns[index],
          emit,
          true,
        );
        if (item.error) {
          run.status = "ERROR";
          break;
        }
      } while (input.all && !control.pause);
      if (run.status !== "ERROR")
        run.status =
          (run.script_index || 0) >= definition.scenario.turns.length
            ? "COMPLETED"
            : "PAUSED";
    }
    run.checks = checksFor(run, definition, run.status === "COMPLETED");
    saveRun(run);
    emit({ type: "done", run });
    return run;
  } catch (error) {
    run.status = "ERROR";
    run.error = error.message;
    saveRun(run);
    emit({ type: "error", message: error.message, run });
    return run;
  } finally {
    active.delete(runId);
  }
}

async function readBody(req, limit = 1048576) {
  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > limit) throw new Error("请求过大");
    chunks.push(chunk);
  }
  return chunks.length
    ? JSON.parse(Buffer.concat(chunks).toString("utf8"))
    : {};
}
function send(res, status, value) {
  res.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
  });
  res.end(JSON.stringify(value));
}
export async function handleLab(req, res, url) {
  if (!url.pathname.startsWith("/api/lab/")) return false;
  try {
    const parts = url.pathname.slice(9).split("/").filter(Boolean);
    if (req.method === "GET" && parts[0] === "cases" && parts.length === 1)
      send(res, 200, listDefinitions().map(publicDefinition));
    else if (
      req.method === "POST" &&
      parts[0] === "cases" &&
      parts.length === 1
    )
      send(res, 201, await createDefinition(await readBody(req)));
    else if (req.method === "GET" && parts[0] === "cases" && parts.length === 2)
      send(res, 200, publicDefinition(getDefinition(parts[1])));
    else if (
      req.method === "GET" &&
      parts[0] === "assets" &&
      parts.length === 1
    )
      send(res, 200, listAssets());
    else if (
      req.method === "POST" &&
      parts[0] === "assets" &&
      parts.length === 1
    )
      send(res, 201, uploadAsset(await readBody(req, 8 * 1024 * 1024)));
    else if (
      req.method === "GET" &&
      parts[0] === "assets" &&
      parts.length === 2
    ) {
      const value = asset(parts[1]);
      res.writeHead(200, {
        "Content-Type": value.mime_type,
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": "inline",
      });
      fs.createReadStream(assetFile(value)).pipe(res);
    } else if (
      req.method === "GET" &&
      parts[0] === "runs" &&
      parts.length === 1
    )
      send(res, 200, listRuns(url.searchParams.get("case_id") || undefined));
    else if (
      req.method === "POST" &&
      parts[0] === "runs" &&
      parts.length === 1
    ) {
      const value = await readBody(req);
      if (!validId(value.case_id)) throw new Error("案例标识无效");
      const { modelConfig } = await import("./agent.mjs");
      const model = modelConfig(value.model).model;
      if (!model) throw new Error("请先配置模型");
      send(res, 201, await createRun(value.case_id, model.id));
    } else if (
      req.method === "GET" &&
      parts[0] === "runs" &&
      parts.length === 2
    )
      send(res, 200, await inspectRun(parts[1]));
    else if (
      req.method === "POST" &&
      parts[0] === "runs" &&
      parts[2] === "stop"
    ) {
      const control = active.get(parts[1]);
      if (control) control.pause = true;
      send(res, 200, { message: "当前轮结束后暂停" });
    } else if (
      req.method === "POST" &&
      parts[0] === "runs" &&
      ["step", "all"].includes(parts[2])
    ) {
      if (active.has(parts[1])) throw new Error("本次运行正在执行中");
      const value = await readBody(req);
      res.writeHead(200, {
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-cache",
        Connection: "keep-alive",
      });
      await executeRun(
        parts[1],
        { ...value, all: parts[2] === "all" },
        (event) => {
          if (!res.destroyed)
            res.write("data: " + JSON.stringify(event) + "\n\n");
        },
      );
      res.end();
    } else send(res, 404, { error: "实验接口不存在" });
  } catch (error) {
    if (!res.headersSent) send(res, 400, { error: error.message });
    else {
      res.write(
        "data: " +
          JSON.stringify({ type: "error", message: error.message }) +
          "\n\n",
      );
      res.end();
    }
  }
  return true;
}
