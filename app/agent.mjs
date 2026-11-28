import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import { spawn } from "node:child_process";
import { Type } from "@sinclair/typebox";
import {
  AuthStorage,
  ModelRegistry,
  createAgentSession,
  DefaultResourceLoader,
  SessionManager,
  SettingsManager,
} from "@mariozechner/pi-coding-agent";

export const ROOT = path.resolve(import.meta.dirname, "..");
try {
  process.loadEnvFile(path.join(ROOT, ".env"));
} catch (error) {
  if (error.code !== "ENOENT") throw error;
}
export const skills = JSON.parse(
  fs.readFileSync(path.join(ROOT, ".pi/skills/index.json"), "utf8"),
);
const groups = {
  intake: ["assess_request"],
  refund: ["calculate_refund"],
  risk: ["check_history"],
  execution: ["record_decision", "execute_plan", "query_payment"],
};
const sessions = new Map();

export function business(payload) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.env.PYTHON || "python3", ["app/business.py"], {
      cwd: ROOT,
      stdio: ["pipe", "pipe", "pipe"],
    });
    let output = "";
    child.stdout.on("data", (chunk) => {
      output += chunk;
    });
    child.on("error", reject);
    child.stderr.resume();
    child.on("close", () => {
      try {
        const result = JSON.parse(output);
        if (!result.ok) reject(new Error(result.error));
        else resolve(result.data);
      } catch (error) {
        reject(new Error("业务工具执行失败：" + error.message));
      }
    });
    child.stdin.end(JSON.stringify(payload));
  });
}

const qwenCatalog = JSON.parse(
  fs.readFileSync(path.join(ROOT, "data/models.json"), "utf8"),
);

function dashscopeKey() {
  if (process.env.DASHSCOPE_API_KEY) return process.env.DASHSCOPE_API_KEY;
  const filename =
    process.env.DASHSCOPE_ENV_FILE ||
    path.join(os.homedir(), ".codex/dashscope.env");
  try {
    // Parse the single supported assignment without executing shell content.
    const match = fs
      .readFileSync(filename, "utf8")
      .match(
        /^\s*(?:export\s+)?DASHSCOPE_API_KEY\s*=\s*(?:"([^"\r\n]*)"|'([^'\r\n]*)'|([^\s#]+))/m,
      );
    return match ? (match[1] ?? match[2] ?? match[3]) : undefined;
  } catch (error) {
    if (error.code === "ENOENT") return undefined;
    throw new Error("读取 DashScope 配置失败，请检查文件权限。");
  }
}

function modelDefinition(id, name = id) {
  return {
    id,
    name,
    reasoning: false,
    input: ["text"],
    contextWindow: 128000,
    maxTokens: 4096,
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    compat: { supportsStore: false, supportsDeveloperRole: false },
  };
}

export function modelConfig(selectedId) {
  const authStorage = AuthStorage.create();
  const modelRegistry = ModelRegistry.create(authStorage);
  const key = dashscopeKey();
  if (key) {
    authStorage.setRuntimeApiKey("dashscope", key);
    modelRegistry.registerProvider("dashscope", {
      baseUrl:
        process.env.DASHSCOPE_BASE_URL ||
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
      apiKey: "DASHSCOPE_API_KEY",
      api: "openai-completions",
      models: qwenCatalog.models.map((item) =>
        modelDefinition(item.id, item.name),
      ),
    });
  }
  if (process.env.OPENAI_API_KEY) {
    const id = process.env.AGENT_MODEL || "gpt-4.1-mini";
    authStorage.setRuntimeApiKey("shop-api", process.env.OPENAI_API_KEY);
    modelRegistry.registerProvider("shop-api", {
      baseUrl: process.env.OPENAI_BASE_URL || "https://api.openai.com/v1",
      apiKey: "OPENAI_API_KEY",
      api: "openai-completions",
      models: [modelDefinition(id)],
    });
  }
  const available = modelRegistry.getAvailable();
  const defaultId =
    process.env.AGENT_MODEL || (key ? qwenCatalog.default_model : undefined);
  const requested = selectedId || defaultId;
  const model =
    available.find((item) => item.id === requested) ||
    (!selectedId ? available[0] : undefined);
  if (selectedId && !model) throw new Error("所选模型未配置或不在可用列表中。");
  return { authStorage, modelRegistry, model };
}

export function runtimeInfo() {
  const { model, modelRegistry } = modelConfig();
  return {
    configured: Boolean(model),
    model: model?.id || null,
    provider: model?.provider || null,
    models: modelRegistry
      .getAvailable()
      .map((item) => ({
        id: item.id,
        name: item.name,
        provider: item.provider,
      })),
    engine: "pi 0.73.1",
    execution: "模拟订单、仓库与支付",
  };
}

function activeNames(loaded) {
  return [
    ...new Set([
      "get_case",
      "load_skill",
      ...loaded.flatMap((name) => groups[name] || []),
    ]),
  ];
}

const empty = Type.Object({}, { additionalProperties: false });
const definitions = [
  ["get_case", "读取本工单的订单、买家历史、申请、凭证和可信履约事实", empty],
  [
    "load_skill",
    "按需加载技能原文，保留技能并启用对应工具",
    Type.Object(
      {
        name: Type.Union(Object.keys(groups).map((name) => Type.Literal(name))),
      },
      { additionalProperties: false },
    ),
  ],
  [
    "assess_request",
    "按 V3 规则核验首次申请、完好、数量与责任，返回允许的处理路径",
    empty,
  ],
  [
    "check_history",
    "统计首次申请之前三十天本店其他不同订单的仅退款申请",
    empty,
  ],
  [
    "calculate_refund",
    "从可信订单自动构造计算快照，精确计算本次退款与所有明细，金额只读",
    empty,
  ],
  [
    "record_decision",
    "登记与事实及规则一致的判定方案，金额自动取计算结果",
    Type.Object(
      {
        decision: Type.Union(
          [
            "APPROVE_REFUND_ONLY",
            "APPROVE_RETURN_REFUND",
            "APPROVE_WARRANTY_SERVICE",
            "REQUEST_SUPPLEMENT_EVIDENCE",
            "REJECT_APPLICATION",
            "ESCALATE_TO_MANAGER",
          ].map((name) => Type.Literal(name)),
        ),
        rule_ids: Type.Array(Type.String({ pattern: "^R-[0-9]{3}$" }), {
          minItems: 1,
          maxItems: 20,
        }),
        reason_summary: Type.String({ minLength: 1, maxLength: 500 }),
      },
      { additionalProperties: false },
    ),
  ],
  [
    "execute_plan",
    "复核当前执行条件，模拟退款、零元退货完成或创建履约任务，幂等返回原结果",
    empty,
  ],
  ["query_payment", "查询原模拟支付请求，未知结果先确认，禁止重复打款", empty],
];
export const toolCatalog = definitions.map(
  ([name, description, parameters]) => ({ name, description, parameters }),
);

export function dropSession(caseId) {
  const item = sessions.get(caseId);
  item?.session.dispose();
  sessions.delete(caseId);
}

export async function getSession(caseId, emit, modelId) {
  const config = modelConfig(modelId);
  if (sessions.has(caseId)) {
    const state = sessions.get(caseId);
    if (state.modelKey === config.model?.provider + "/" + config.model?.id) {
      state.emit = emit;
      return state;
    }
    dropSession(caseId);
  }
  if (!config.model)
    throw new Error(
      "尚未配置模型。请在 devbox 的 .env 配置 API，或使用规则演示验证业务流程。",
    );
  const record = await business({ operation: "read", case_id: caseId });
  const state = {
    session: null,
    emit,
    loaded: [...record.loaded_skills],
    modelKey: config.model.provider + "/" + config.model.id,
  };
  const customTools = definitions.map(([name, description, parameters]) => ({
    name,
    label: name,
    description,
    parameters,
    async execute(_id, params) {
      const result = await business({
        operation: "tool",
        case_id: caseId,
        tool: name,
        args: params,
      });
      if (name === "load_skill" && !result.error) {
        if (!state.loaded.includes(params.name)) state.loaded.push(params.name);
      }
      state.emit({
        type: "tool",
        name,
        args: params,
        result,
        active_tools: activeNames(state.loaded),
      });
      return {
        content: [{ type: "text", text: JSON.stringify(result) }],
        details: result,
        isError: Boolean(result.error),
      };
    },
  }));
  const retained = state.loaded
    .map((name) =>
      fs.readFileSync(path.join(ROOT, ".pi/skills", name, "SKILL.md"), "utf8"),
    )
    .join("\n\n");
  const prompt =
    fs.readFileSync(path.join(ROOT, ".pi/SYSTEM.md"), "utf8") +
    "\n\n技能目录\n" +
    JSON.stringify(skills) +
    (retained ? "\n\n本工单已加载并保留的技能\n" + retained : "");
  const settingsManager = SettingsManager.inMemory({
    compaction: { enabled: false },
    retry: { enabled: false },
  });
  const resourceLoader = new DefaultResourceLoader({
    cwd: ROOT,
    agentDir: path.join(ROOT, "runtime/pi"),
    settingsManager,
    noExtensions: true,
    noSkills: true,
    noPromptTemplates: true,
    noThemes: true,
    noContextFiles: true,
    systemPromptOverride: () => prompt,
    appendSystemPromptOverride: () => [],
    agentsFilesOverride: () => ({ agentsFiles: [] }),
  });
  await resourceLoader.reload();
  const result = await createAgentSession({
    cwd: ROOT,
    ...config,
    resourceLoader,
    settingsManager,
    tools: definitions.map(([name]) => name),
    customTools,
    sessionManager: SessionManager.inMemory(),
    thinkingLevel: "off",
  });
  state.session = result.session;
  // Pi snapshots executable tools once per run. Filter the public stream context
  // on every model request so a loaded skill is visible in the very next turn.
  const stream = state.session.agent.streamFn;
  state.session.agent.streamFn = (model, context, options) => {
    const enabled = new Set(activeNames(state.loaded));
    return stream(
      model,
      {
        ...context,
        tools: context.tools.filter((tool) => enabled.has(tool.name)),
      },
      {
        ...options,
        onPayload: async (payload, activeModel) => {
          const transformed = await options.onPayload?.(payload, activeModel);
          const body = transformed ?? payload;
          return model.provider === "dashscope"
            ? { ...body, enable_thinking: false }
            : body;
        },
      },
    );
  };
  sessions.set(caseId, state);
  return state;
}

export async function runAgent(caseId, message, emit, modelId) {
  const state = await getSession(caseId, emit, modelId);
  let reply = "";
  let turns = 0;
  const unsubscribe = state.session.subscribe((event) => {
    if (
      event.type === "message_update" &&
      event.assistantMessageEvent.type === "text_delta"
    ) {
      const delta = event.assistantMessageEvent.delta;
      reply += delta;
      emit({ type: "text", delta });
    }
    if (event.type === "turn_end" && ++turns > 20) void state.session.abort();
  });
  const timer = setTimeout(() => {
    void state.session.abort();
  }, 120000);
  try {
    await state.session.prompt(
      "当前工单标识 " +
        caseId +
        "。请读取最新工单并处理。买家本轮消息如下：\n" +
        message,
    );
    const last = state.session.messages
      .filter((item) => item.role === "assistant")
      .at(-1);
    if (last?.stopReason === "error" || last?.stopReason === "aborted")
      throw new Error(last.errorMessage || "模型运行中断，业务记录已保留。");
    if (!reply.trim())
      throw new Error("模型没有返回回复，请检查工具记录并重试。");
    return reply;
  } finally {
    clearTimeout(timer);
    unsubscribe();
  }
}

export async function runDemo(caseId, emit) {
  const call = async (name, args = {}) => {
    const result = await business({
      operation: "tool",
      case_id: caseId,
      tool: name,
      args,
    });
    emit({ type: "tool", name, args, result });
    if (result.error) throw new Error(result.error);
    return result;
  };
  await call("load_skill", { name: "intake" });
  const record = await call("get_case");
  if (record.plan?.completed) {
    await call("load_skill", { name: "execution" });
    const result = await call("execute_plan");
    const reply = result.message + " 当前状态：" + result.status;
    emit({ type: "text", delta: reply });
    return reply;
  }
  if (record.payments?.some((payment) => payment.status === "UNKNOWN")) {
    await call("load_skill", { name: "execution" });
    const result = await call("query_payment");
    const reply = result.message + " 当前状态：" + result.status;
    emit({ type: "text", delta: reply });
    return reply;
  }
  const assessment = await call("assess_request");
  if (record.case.request.service_type === "REFUND_ONLY") {
    await call("load_skill", { name: "risk" });
    await call("check_history");
  }
  if (
    ["APPROVE_REFUND_ONLY", "APPROVE_RETURN_REFUND"].includes(
      assessment.decision,
    )
  ) {
    await call("load_skill", { name: "refund" });
    const quote = await call("calculate_refund");
    if (quote.status !== "calculated")
      throw new Error(quote.message || "计算未完成");
  }
  await call("load_skill", { name: "execution" });
  await call("record_decision", {
    decision: assessment.decision,
    rule_ids: assessment.rule_ids,
    reason_summary: assessment.message,
  });
  const execution = await call("execute_plan");
  const text =
    assessment.message +
    "\n当前状态：" +
    execution.status +
    "。" +
    (execution.message || "") +
    "\n依据 " +
    assessment.rule_ids.join("、") +
    "。";
  emit({ type: "text", delta: text });
  return text;
}
