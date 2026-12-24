import { $, el } from "./ui.js";

export const presets = {
  basic: "轻量追踪",
  standard: "消息调试",
  learn: "学习模式",
  full: "Agent 调试",
  custom: "自定义",
};
const groups = [
  [
    "函数范围",
    {
      core: "框架核心",
      builtin: "内置插件",
      plugins: "第三方插件",
      properties: "属性访问器",
      dunder: "魔术方法",
      lambda: "Lambda",
      expressions: "表达式与推导式",
    },
  ],
  [
    "函数数据",
    { arguments: "绑定参数", returns: "返回值", yields: "业务 yield", errors: "异常摘要" },
  ],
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
    {
      request: "ProviderRequest",
      response: "LLMResponse",
      conversation: "Conversation",
      toolset: "ToolSet",
      skill: "SkillInfo",
    },
  ],
  [
    "Agent 状态",
    {
      agent: "Turn、Step 与事件流",
      payloads: "事件载荷",
      skillFlow: "Skill 选择与读取",
      mcp: "MCP 服务与尝试",
      delegation: "子代理与结果投递",
      session: "AgentSession",
      turn: "AgentTurn",
      runner: "ToolLoopAgentRunner",
      context: "ContextWrapper",
      turnResult: "TurnResult",
    },
  ],
  [
    "内容权限",
    { body: "消息正文", prompts: "提示词", tools: "工具参数与结果", messages: "Messages 与历史" },
  ],
];
const names = Object.assign({}, ...groups.map((g) => g[1]));
export function configuration(config) {
  return { ...config, options: config.options.map((k) => names[k] || k) };
}
export function setupSettings(apply) {
  const dialog = $("settings"),
    preset = $("preset"),
    form = $("capture-form");
  let current, options, starting;
  const checks = new Map();
  const features = ["mcp", "skillFlow", "delegation"];
  function estimate() {
    const checked = [...checks].filter(([, c]) => c.checked).map(([k]) => k);
    const full = checked.some((k) => ["core", "builtin", "plugins"].includes(k));
    $("estimate").textContent =
      (full && checked.length > 6
        ? "高开销 · 建议限定用户或仅下一条"
        : full || checked.length
          ? "中等开销"
          : "轻量 · 仅业务入口和时间") +
      " · " +
      checked.length +
      " 项" +
      (features.some((k) => checked.includes(k)) && !checked.includes("core")
        ? " · 未选框架核心，无法采集能力详情"
        : features.some((k) => checked.includes(k)) && !checked.includes("agent")
          ? " · 未选 Agent，无法关联 Turn 和 Step"
          : "");
  }
  for (const [title, fields] of groups) {
    const box = el("fieldset");
    box.append(el("legend", "", title));
    for (const [key, text] of Object.entries(fields)) {
      const input = el("input"),
        label = el("label");
      input.type = "checkbox";
      input.name = key;
      label.append(input, document.createTextNode(text));
      box.append(label);
      checks.set(key, input);
      input.onchange = () => {
        if (input.checked && features.includes(key))
          for (const name of ["core", "agent"]) checks.get(name).checked = true;
        preset.value = "custom";
        estimate();
      };
    }
    $("choices").append(box);
  }
  function choose(list) {
    for (const [key, c] of checks) c.checked = list.includes(key);
    estimate();
  }
  for (const [value, label] of Object.entries(presets)) preset.add(new Option(label, value));
  preset.onchange = () => {
    if (options[preset.value]) {
      choose(options[preset.value]);
      $("locals").value = "";
    }
  };
  $("locals").oninput = () => {
    preset.value = "custom";
    $("locals").setCustomValidity("");
  };
  form.onsubmit = (e) => {
    e.preventDefault();
    const config = { options: [...checks].filter(([, c]) => c.checked).map(([k]) => k) };
    for (const k of ["user", "group", "platform", "plugin"])
      config[k] = $("scope-" + k).value.trim();
    config.once = $("once").checked;
    config.limit = +$("limit").value;
    config.objects = +$("maximum").value;
    config.locals = $("locals")
      .value.split("\n")
      .map((s) => s.trim())
      .filter(Boolean);
    if (
      config.locals.length > 16 ||
      config.locals.some((s) => !/^.+:[\p{L}_][\p{L}\d_]*$/u.test(s))
    ) {
      $("locals").setCustomValidity("每行填写 函数名:变量名，最多 16 行");
      $("locals").reportValidity();
      return;
    }
    dialog.close();
    apply(starting, preset.value, config);
  };
  $("cancel-settings").onclick = () => dialog.close();
  return {
    sync(state) {
      current = state.config;
      options = state.presets;
      $("configure").hidden = !current;
      if (current)
        $("mode").title = "当前预设 · " + presets[state.mode] + "，打开追踪设置查看实际采集项";
    },
    open(start, mode) {
      if (!current) return apply(start, mode);
      starting = start;
      preset.value = mode;
      for (const k of ["user", "group", "platform", "plugin"])
        $("scope-" + k).value = current[k] || "";
      $("once").checked = current.once;
      $("locals").value = mode === current.preset ? current.locals.join("\n") : "";
      $("locals").setCustomValidity("");
      $("limit").value = current.limit;
      $("maximum").value = current.objects;
      $("apply").textContent = start ? "开始追踪" : "保存设置";
      choose(mode === current.preset ? current.options : options[mode] || current.options);
      dialog.showModal();
    },
  };
}
