import { $, el } from "./ui.js";

export const presets = {
  basic: "轻量追踪",
  standard: "消息调试",
  learn: "学习模式",
  full: "Agent 调试",
  custom: "自定义",
};
export const objectGroups = [
  [
    "消息对象",
    {
      event: "AstrMessageEvent",
      message: "AstrBotMessage",
      result: "MessageEventResult",
      chain: "MessageChain",
    },
  ],
  [
    "模型与对话",
    { request: "ProviderRequest", response: "LLMResponse", conversation: "Conversation" },
  ],
  [
    "Agent 会话",
    {
      session: "AgentSession",
      turn: "AgentTurn",
      runner: "ToolLoopAgentRunner",
      context: "ContextWrapper",
      turnResult: "TurnResult",
    },
  ],
  ["工具与技能", { toolset: "ToolSet", skill: "SkillInfo" }],
];
const sources = { core: "框架核心", builtin: "内置插件", plugins: "第三方插件" };
const specials = {
  properties: "属性访问器",
  dunder: "魔术方法",
  lambda: "Lambda",
  expressions: "表达式与推导式",
};
const functions = {
  arguments: "绑定参数",
  returns: "返回值",
  yields: "业务 yield",
  errors: "异常摘要",
};
const features = {
  agent: "Turn、Step 与事件流",
  payloads: "事件载荷",
  skillFlow: "Skill 选择与读取",
  mcp: "MCP 服务与尝试",
  delegation: "子代理与结果投递",
};
const privacy = {
  body: "消息正文",
  prompts: "提示词",
  tools: "工具参数与结果",
  messages: "本轮 Messages",
};
const names = Object.assign(
  {},
  sources,
  specials,
  functions,
  features,
  privacy,
  ...objectGroups.map((g) => g[1]),
);
export function configuration(config) {
  const { options, scope, history, recent, includeKey, truncateText, textLimit, ...rest } = config;
  return {
    ...rest,
    长文本: truncateText === false ? "不截断" : "每段最多 " + (textLimit ?? 4096) + " 个字符",
    快照采集范围:
      scope === "key" ? "关键函数" : scope ? "自定义" + (includeKey ? " + 关键函数" : "") : "旧版",
    上下文: !options.includes("messages")
      ? "未开启"
      : !scope || history === "all"
        ? "包含历史"
        : history === "recent"
          ? "本轮及最近 " + recent + " 条"
          : "仅本轮",
    options: options
      .filter((k) => scope !== "key" || !(k in sources || k in specials))
      .map((k) => names[k] || k),
  };
}
export function setupSettings(apply) {
  const dialog = $("settings"),
    preset = $("preset"),
    form = $("capture-form");
  const message = $("settings-error");
  let current, options;
  function showError(text) {
    message.textContent = text;
    message.hidden = !text;
  }
  const checks = new Map();
  function estimate() {
    const key = $("key-scope").checked,
      messages = checks.get("messages").checked;
    const history = $("history-scope").value;
    $("custom-source").hidden = key;
    $("scope-hint").textContent =
      (key
        ? "保留业务入口、对象或参数发生变化等重要调用的快照。"
        : "只对选中来源的函数采样，特殊函数需另行勾选。") +
      "所有可监控的框架与插件函数均记录调用关系和耗时。";
    $("history-options").hidden = !messages;
    $("recent-label").hidden = !messages || history !== "recent";
    $("recent-count").disabled = $("recent-label").hidden;
    $("scope-plugin").disabled = key || !checks.get("plugins").checked;
    const any = [...checks].some(([k, c]) => c.checked && !(k in sources || k in specials));
    $("estimate").textContent =
      !any && !$("locals").value.trim()
        ? "仅记录调用关系与时间"
        : (!key && checks.get("core").checked) || (messages && history !== "turn")
          ? "高开销 · 建议限定用户或仅追踪下一条"
          : "新设置只影响新消息";
  }
  function customize() {
    preset.value = "custom";
    estimate();
  }
  function choices(box, fields, title) {
    const line = el("div", "option-line");
    if (title) line.append(el("strong", "", title));
    for (const [key, text] of Object.entries(fields)) {
      const input = el("input"),
        label = el("label");
      input.type = "checkbox";
      input.name = key;
      label.append(input, document.createTextNode(text));
      line.append(label);
      checks.set(key, input);
      input.onchange = () => {
        if (input.checked && key in features) checks.get("agent").checked = true;
        if (key === "agent" && !input.checked) checks.get("payloads").checked = false;
        customize();
      };
    }
    box.append(line);
  }
  choices($("sources"), sources, "函数来源");
  choices($("specials"), specials, "特殊函数");
  choices($("function-data"), functions);
  for (const [title, fields] of objectGroups) choices($("object-fields"), fields, title);
  choices($("agent-fields"), features);
  choices($("permissions"), privacy);
  function choose(mode, saved) {
    const list = saved?.options ?? options[mode] ?? [];
    for (const [key, c] of checks) c.checked = list.includes(key);
    const scope = saved?.scope ?? (["standard", "full"].includes(mode) ? "custom" : "key");
    $(scope + "-scope").checked = true;
    $("include-key").checked = !!saved?.includeKey;
    $("history-scope").value = saved?.history || "turn";
    $("recent-count").value = saved?.recent ?? 10;
    $("scope-plugin").value = saved?.plugin ?? "";
    $("locals").value = saved?.locals?.join("\n") || "";
    $("named-locals").open = !!$("locals").value;
    $("locals").setCustomValidity("");
    estimate();
  }
  for (const [value, label] of Object.entries(presets)) preset.add(new Option(label, value));
  preset.onchange = () => {
    if (options[preset.value]) choose(preset.value);
  };
  for (const id of [
    "key-scope",
    "custom-scope",
    "include-key",
    "history-scope",
    "recent-count",
    "scope-plugin",
  ])
    $(id).onchange = customize;
  $("all-sources").onclick = () => {
    for (const key of Object.keys({ ...sources, ...specials })) checks.get(key).checked = true;
    $("scope-plugin").value = "";
    customize();
  };
  $("locals").oninput = () => {
    $("locals").setCustomValidity("");
    customize();
  };
  $("truncate-text").onchange = () => {
    if (!$("text-limit").validity.valid) $("text-limit").value = current.textLimit;
    $("text-limit").disabled = !$("truncate-text").checked;
  };
  form.onsubmit = async (e) => {
    e.preventDefault();
    if ($("apply").disabled) return;
    const config = {
      scope: $("key-scope").checked ? "key" : "custom",
      includeKey: $("custom-scope").checked && $("include-key").checked,
      history: checks.get("messages").checked ? $("history-scope").value : "turn",
      recent: $("recent-count").disabled ? 10 : +$("recent-count").value,
      options: [...checks].filter(([, c]) => c.checked).map(([k]) => k),
      plugin: $("scope-plugin").disabled ? "" : $("scope-plugin").value.trim(),
      once: $("once").checked,
      limit: +$("limit").value,
      objects: +$("maximum").value,
      truncateText: $("truncate-text").checked,
      textLimit: +$("text-limit").value,
      locals: $("locals")
        .value.split("\n")
        .map((s) => s.trim())
        .filter(Boolean),
    };
    for (const k of ["user", "group", "platform"]) config[k] = $("scope-" + k).value.trim();
    if (
      config.locals.length > 16 ||
      config.locals.some((s) => [...s].length > 240 || !/^.+:[\p{L}_][\p{L}\d_]*$/u.test(s))
    ) {
      $("named-locals").open = true;
      $("locals").setCustomValidity("每行填写 函数名:变量名，每行最多 240 个字符，最多 16 行");
      $("locals").reportValidity();
      return;
    }
    showError("");
    $("apply").disabled = true;
    try {
      await apply(preset.value, config);
      dialog.close();
    } catch (error) {
      showError("保存失败 · " + error.message);
    } finally {
      $("apply").disabled = false;
    }
  };
  $("cancel-settings").onclick = () => dialog.close();
  return {
    sync(state) {
      current = state.config;
      options = state.presets;
      $("configure").hidden = !current;
    },
    open() {
      if (!current) return;
      showError("");
      preset.value = current.preset;
      for (const k of ["user", "group", "platform"]) $("scope-" + k).value = current[k] || "";
      $("once").checked = current.once;
      $("limit").value = current.limit;
      $("maximum").value = current.objects;
      $("truncate-text").checked = current.truncateText;
      $("text-limit").value = current.textLimit;
      $("text-limit").disabled = !current.truncateText;
      choose(current.preset, current);
      dialog.querySelector(".settings-body").scrollTop = 0;
      dialog.showModal();
    },
  };
}
