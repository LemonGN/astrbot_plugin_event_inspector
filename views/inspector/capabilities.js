import { el, button, select, duration, labels, stamp } from "./ui.js";
import { card, line, chip, detail } from "./agent.js";
import { groups } from "./agent-data.js";
import { reference } from "./history.js";
import { relatedRecords, mcpOperations, skillChanges, scopeRows } from "./capability-data.js";

const states = {
  ...labels,
  pending: "排队中",
  completed: "已完成",
  failed: "失败",
  interrupted: "已中断",
  timed_out: "任务超时",
  denied: "拒绝读取",
  read: "已读取",
  range: "按范围读取",
  returned: "已返回",
  unavailable: "连接不可用",
  disconnected: "断开连接",
  timeout: "客户端超时",
  protocol: "协议错误",
  isError: "isError · 远端报错",
};
const actions = {
  authorize: "插件授权",
  discover: "发现资源",
  workspace: "工作区",
  filter: "权限筛选",
  apply: "应用目录",
  catalog: "构建目录",
  request: "请求检查",
  read: "读取说明",
  browser: "浏览器操作",
  dispatch: "执行器",
  call: "MCP 工具",
  client: "客户端",
  attempt: "尝试",
  reconnect: "重连",
  spawn: "创建子代理",
  send: "追加输入",
  schedule: "调度",
  drive: "工作任务",
  execute: "执行委派",
  wait: "父方等待",
  cancel: "请求取消",
  result: "读取结果",
  list: "列举子代理",
  confirm_follow_up: "追加回执",
  notify: "通知父会话",
  wakeup: "生成唤醒事件",
  steer: "注入活动 Turn",
  consume: "处理唤醒",
  handoff: "交接",
  backgroundWakeup: "后台交接唤醒",
};
const routeNames = {
  worker: "子代理",
  receipt: "追加回执",
  delivery: "结果投递",
  origin: "来源",
  wakeup: "唤醒消息",
  handoff: "后台交接",
};
const muted = (t) => el("span", "muted", t);
const text = (t) => el("span", "", t);
const dot = (...v) => v.filter((x) => x !== null && x !== undefined && x !== "").join(" · ");
const short = (id) => id?.slice(0, 8);
function badge(state) {
  const tone = ["ok", "completed", "read", "range", "returned"].includes(state)
    ? "completed"
    : ["running", "pending"].includes(state)
      ? "pending"
      : state
        ? "error"
        : "";
  return chip("", states[state] ?? state ?? "未观测", tone);
}
function filter(view, key, items, label, all, refresh) {
  return select([["", all], ...items], view[key] ?? "", label, (v) => {
    view[key] = v;
    refresh();
  });
}
function unique(list) {
  return [...new Set(list.filter(Boolean))];
}
function resourceLabel(resources, key) {
  const r = resources[key];
  if (!r) return key;
  const source =
    { local: "本地", workspace: "工作区", plugin: "插件", sandbox: "沙箱" }[r.source] ?? r.source;
  return dot(r.name, source, r.owner);
}

function skillPanel({ doc, box, top, rows, view, refresh, jump, timing, value }) {
  const res = doc.capabilities.resources;
  const keys = (r) =>
    [...(r.before ?? []), ...(r.granted ?? []), ...(r.refs ?? []), r.skillKey].filter(Boolean);
  const all = rows.filter((r) => r.section === "skill" && r.kind !== "otherFile");
  const available = unique(all.flatMap(keys));
  top.append(
    filter(
      view,
      "key",
      available.map((k) => [k, resourceLabel(res, k)]),
      "Skill 资源",
      "全部来源与名称",
      refresh,
    ),
  );
  const filtered = all.filter((r) => !view.key || keys(r).includes(view.key));
  const summary = line(box);
  for (const [label, k] of [
    ["来源", available.length],
    ["目录", filtered.filter((r) => r.kind === "catalog").length],
    ["确认读取", filtered.filter((r) => ["range", "read"].includes(r.result)).length],
  ]) {
    summary.append(chip(label, k));
  }
  summary.append(muted("按调用开始时间排列，目录与读取分别核对。"));
  if (!filtered.length) box.append(muted("此范围没有 Skill 记录。"));
  function list(parent, label, refs, style = "") {
    if (refs == null) return;
    const row = line(parent, muted(label));
    if (!refs.length) row.append(muted("空"));
    for (const key of refs.slice(0, view.key ? 256 : 8)) {
      if (view.key && view.key !== key) continue;
      const r = res[key];
      const tag = button(resourceLabel(res, key), "cap-tag " + style, () => {
        view.key = view.key === key ? "" : key;
        refresh();
      });
      tag.title = dot(
        key,
        r && (r.active ? "启用" : "停用"),
        r?.local ? "本地存在" : null,
        r?.sandbox ? "沙箱存在" : null,
      );
      row.append(tag);
    }
    if (refs.length > 8 && !view.key)
      row.append(muted("另有 " + (refs.length - 8) + " 项，可按资源选择"));
  }
  for (const r of filtered) {
    const section = el("section", "cap-row");
    box.append(section);
    const head = line(
      section,
      jump(r.span, actions[r.kind]),
      timing(r),
      r.runtime && chip("环境", r.runtime),
      r.turn && muted("Turn " + short(r.turn)),
    );
    if (r.result) head.append(badge(r.result));
    if (r.present != null)
      head.append(
        chip("", r.present ? "含完整目录" : "未匹配完整目录", r.present ? "completed" : "pending"),
      );
    if (r.kind === "apply") {
      line(
        section,
        muted("人格选择"),
        text(r.all ? "全部" : r.selection?.join("、") || "空或未观测"),
      );
      list(section, "获授", r.granted);
      value(section, "写入前的系统提示词", r.beforePrompt);
      value(section, "写入后的系统提示词", r.afterPrompt);
    }
    if (r.kind === "request") value(section, "请求时的系统提示词", r.prompt);
    if (r.kind === "filter") {
      list(section, "筛选前", r.before);
      const removed = skillChanges(r);
      if (removed.length) list(section, "此处移除", removed, "removed");
    }
    if (r.kind === "catalog") list(section, "入选", r.before);
    if (r.kind === "read") {
      if (!r.refs?.length) head.append(muted("SKILL.md · 来源未确认"));
      if (r.refs?.length > 1) head.append(muted("多个候选路径匹配"));
      if (r.offset != null || r.limit != null)
        head.append(muted("offset " + (r.offset ?? "默认") + " · limit " + (r.limit ?? "默认")));
    }
    if (r.skillKey) head.append(text(r.skillKey));
    if (r.catalog) head.append(jump(r.catalog, "目录 #" + r.catalog));
    if (r.refs?.length || ["discover", "authorize", "workspace", "filter"].includes(r.kind))
      list(section, r.kind === "read" ? "路径匹配" : "资源", r.refs);
    if (r.toolSpan) head.append(jump(r.toolSpan, "工具调用"));
  }
}

function mcpPanel({ doc, box, rows, top, view, refresh, jump, timing, value, agentLink }) {
  const inventory = rows.flatMap((row) =>
    (row.servers ?? []).map((server) => ({ ...server, row })),
  );
  const all = mcpOperations(rows);
  const names = unique([...inventory.map((r) => r.server), ...all.map((op) => op.root.server)]);
  top.append(
    filter(
      view,
      "server",
      names.map((v) => [v, v]),
      "MCP 服务",
      "全部服务",
      refresh,
    ),
  );
  const match = (r) => !view.server || view.server === r.server;
  const ops = all.filter((op) => match(op.root));
  const executed = ops.filter((o) => o.root.kind !== "discover");
  top.append(
    chip("调用", executed.length),
    chip(
      "尝试",
      executed.reduce((n, o) => n + o.attempts.length, 0),
    ),
    muted("耗时为客户端观测值"),
  );
  const registry = new Map();
  for (const item of inventory.filter(match)) {
    const key = JSON.stringify([item.server, item.remote, item.alias, item.schema, item.connected]);
    if (!registry.has(key)) registry.set(key, { ...item, proof: [] });
    registry.get(key).proof.push(item.row);
  }
  const grid = el("div", "agent-grid");
  box.append(grid);
  const left = el("div"),
    right = el("div");
  grid.append(left, right);
  if (!registry.size) left.append(muted("没有采集到服务与 ToolSet 的对应关系。"));
  for (const item of registry.values()) {
    const block = card(left, item.server ?? "服务未知", item.remote);
    line(block, muted("模型别名"), el("code", "cap-id", item.alias));
    line(
      block,
      chip("", item.connected ? "已有会话" : "未见连接"),
      ...item.proof.map((r) =>
        jump(r.span, (r.kind === "available" ? "模型请求" : actions[r.kind]) + " #" + r.span),
      ),
    );
    value(block, "参数约束", item.schema);
  }
  if (!ops.length) right.append(muted("没有观测到 MCP 客户端调用。"));
  for (const op of ops) {
    const r = op.root;
    const block = card(
      right,
      dot(r.server, r.remote) || "MCP",
      r.call_id && "call_id " + r.call_id,
    );
    const head = line(block, badge(op.result), r.alias && muted(r.alias));
    if (r.execution_id) line(block, muted("execution_id"), text(r.execution_id));
    if (r.toolSpan) head.append(jump(r.toolSpan, "工具执行"));
    let attempt = 0;
    for (const part of op.parts) {
      const name =
        part.kind === "attempt"
          ? "尝试 " + ++attempt
          : part.kind === "discover"
            ? "服务发现"
            : actions[part.kind];
      const row = line(block, jump(part.span, name), timing(part));
      row.classList.add("cap-step");
      if (!["dispatch", "client", "call"].includes(part.kind)) row.append(badge(part.result));
      if (part.dispatched === false) row.append(muted("未发出请求"));
      if (part.error) row.append(muted(part.error));
      if (part.available != null) row.append(muted(part.available ? "已恢复会话" : "未见会话"));
      if (part.result === "timeout") row.append(muted("远端执行状态未知"));
    }
    value(block, "客户端参数", op.client?.arguments);
    value(block, "MCP 返回值", op.response);
    if (!r.toolSpan) continue;
    const runner = doc.agent?.runners.find((v) => v.span === r.runner);
    const step = runner?.steps.find((s) => s.tools.some((t) => t.span === r.toolSpan));
    const call = step?.tools.find((t) => t.span === r.toolSpan);
    if (call) {
      const links = line(
        block,
        agentLink(runner, step, "Step " + step.round + " · 工具链"),
        jump(call.model, "模型提议"),
        jump(call.append, "写入 Messages"),
        jump(call.next, "下一次请求"),
      );
      if (!call.append) links.append(muted("未见上下文回填"));
      value(block, "执行器转换结果", call.result);
    }
  }
}

function delegationPanel({
  doc,
  box,
  rows,
  view,
  comparison,
  jump,
  timing,
  value,
  tree,
  agentLink,
  top,
  refresh,
}) {
  const info = doc.info;
  const jobs = rows.filter((r) => r.section === "delegation");
  const related = relatedRecords(info, comparison.records());
  const each = (r) => [r, ...(r.batch ?? r.results ?? r.tasks ?? [])];
  const byId = new Map(
    jobs
      .flatMap(each)
      .filter((j) => j.agent)
      .map((j) => [j.agent, dot(j.name, short(j.agent))]),
  );
  if (byId.size > 1) top.append(filter(view, "agent", byId, "子代理身份", "全部子代理", refresh));
  top.append(chip("", routeNames[info.record] ?? "主消息"), muted("记录 " + short(info.id)));
  if (info.originOffset != null)
    top.append(muted("在来源记录 +" + duration(info.originOffset) + " 创建"));
  const grid = el("div", "agent-grid");
  box.append(grid);
  const left = el("div"),
    right = el("div");
  grid.append(left, right);
  const routes = card(left, "关联记录", "独立计时");
  if (!related.length) line(routes, muted("未找到关联记录，可能未采集或已清理。"));
  for (const link of related) {
    const target = link.target;
    if (view.agent && link.jobs?.length && !link.jobs.some((j) => j.agent === view.agent)) continue;
    const kind = routeNames[link.kind] ?? actions[link.kind] ?? "关联";
    const title = dot(kind, target?.worker?.name, short(link.id));
    const body = el("div", "cap-row");
    routes.append(body);
    const head = line(body);
    if (target) {
      const b = button(title, "link agent-jump cap-route", () =>
        comparison.openRecord(link.id, link.span),
      );
      b.title = dot(stamp(target.time), target.message);
      head.append(b, badge(target.state), muted(duration(target.duration)));
    } else head.append(text(title), muted("未采集或已清理"));
    if (link.local) head.append(jump(link.local, "发起位置"));
    for (const item of link.jobs ?? [])
      line(body, muted(dot(item.name, "任务 " + item.sequence, states[item.state] ?? item.state)));
  }
  if (info.record === "wakeup") {
    for (const span of doc.spans.filter((s) => s.kind === "send"))
      line(routes, jump(span.id, "发送 · " + span.name), timing(span));
  }
  const matches = jobs.filter(
    (r) =>
      !view.agent || each(r).some((j) => j.agent === view.agent) || r.agents?.includes(view.agent),
  );
  if (!matches.length) right.append(muted("本记录未观测到更多委派操作。"));
  for (const r of matches) {
    const block = card(
      right,
      dot(actions[r.kind], r.name, r.sequence != null ? "任务 " + r.sequence : null),
      r.agent && short(r.agent),
    );
    const head = line(block, jump(r.span, doc.spans[r.span].name), timing(r));
    if (r.state && r.kind !== "confirm_follow_up") head.append(badge(r.state));
    if (r.kind === "handoff") head.append(chip("", r.background ? "后台" : "直接调用"));
    if (r.error) head.append(badge(r.error));
    if (r.toolSpan) head.append(jump(r.toolSpan, "工具 · " + r.call_id));
    if (r.turn) head.append(muted("父 Turn " + short(r.turn)));
    if (r.parentSession || r.session)
      line(
        block,
        muted(dot(r.parentRuntime, r.parentSession)),
        r.session && text("→ " + dot(r.runtime, r.session)),
      );
    if (r.job) line(block, muted("后台任务"), text(r.job));
    if (r.loop) line(block, jump(r.loop, "调用 Agent"));
    if (r.run) {
      const runner = doc.agent?.runners.find((v) => v.turn === r.childTurn);
      line(
        block,
        jump(r.run, "子 Turn " + (short(r.childTurn) ?? "")),
        runner && agentLink(runner, null, "查看 Step 与 Messages"),
      );
    }
    if (r.acquired != null)
      line(
        block,
        jump(r.slotSpan, "获得名额"),
        muted(dot("等待 " + duration(r.acquired - doc.spans[r.span].start), "并发上限 " + r.limit)),
      );
    if (r.kind === "wait")
      line(
        block,
        muted(dot(r.mode, r.timeout != null ? r.timeout + " ms" : null)),
        r.timedOut
          ? chip("", "等待超时 · 子任务可能继续", "pending")
          : r.timedOut === false
            ? chip("", "等待结束", "completed")
            : null,
      );
    if (r.targetTurn) line(block, muted("目标 Turn " + r.targetTurn));
    if (r.submitted != null) line(block, chip("", r.submitted ? "已提交" : "未提交"));
    if (["steer", "confirm_follow_up"].includes(r.kind))
      line(
        block,
        muted("接收回执"),
        r.receipt === true
          ? chip("", "已接受", "accepted")
          : r.receipt === false
            ? chip("", "已拒绝", "rejected")
            : text(states[r.receipt] ?? "未观测"),
        r.observed != null && muted("+" + duration(r.observed)),
      );
    if (r.accepted != null) head.append(chip("", r.accepted ? "已消费" : "未消费"));
    for (const task of each(r).slice(1))
      line(
        block,
        text(dot(task.name, short(task.agent), "任务 " + task.sequence)),
        badge(task.state),
      );
    if (r.agent || r.batch || r.results || r.tasks)
      detail(block, "jobs" + r.span, "身份与任务状态", view, (d) =>
        d.append(
          tree(
            "任务",
            r.batch ??
              r.results ??
              r.tasks ?? {
                agent_id: r.agent,
                session: r.session,
                parentSession: r.parentSession,
                childTurn: r.childTurn,
                sendToUser: r.sendToUser,
              },
            1,
          ),
        ),
      );
    value(block, "委派输入", r.input);
    value(block, "返回值", r.response ?? r.output);
    if (r.tools || r.granted) {
      const grants = card(left, dot(r.name, "能力范围"), actions[r.kind] + " #" + r.span);
      if (r.tools) grants.append(tree(r.kind === "handoff" ? "交接工具" : "可委派工具", r.tools));
      if (r.granted) grants.append(tree("授权的插件 Skill", r.granted));
      if (!r.childTurn) continue;
      for (const item of rows.filter((i) => i.turn === r.childTurn)) {
        if (item.kind === "available" && item.tools)
          grants.append(tree("请求 #" + item.span + " · 实际工具", item.tools));
        if (item.kind === "apply" && item.refs) grants.append(tree("人格筛选后的目录", item.refs));
      }
    }
  }
}

export function showCapabilities(doc, tab, panel, comparison, redraw, tree) {
  const box = el("div", "agent-view cap-view");
  panel.append(box);
  const state = (comparison.capabilities ??= {});
  const view = (state[tab] ??= { open: new Set() });
  const refresh = () => {
    panel.scrollTop = 0;
    redraw();
  };
  const top = line(box);
  const all = doc.agent ? groups(doc.agent) : [];
  if (tab !== "子代理" && all.length) {
    top.append(
      select(
        [["", "全部 Turn 与 Runner"], ...all.map((g) => [g.key, g.title])],
        view.group ?? "",
        "能力所属 Agent",
        (v) => {
          view.group = v;
          view.key = view.server = "";
          refresh();
        },
      ),
    );
  }
  const group = all.find((g) => String(g.key) === view.group);
  const rows = scopeRows(doc.capabilities?.rows ?? [], group);
  const jump = (id, label) => {
    const s = doc.spans[id];
    if (!s) return null;
    const b = button(label, "link agent-jump", () => comparison.agentJump(id));
    b.title = s.name + " · #" + id + " · +" + duration(s.start);
    return b;
  };
  const timing = (r) => {
    const s = doc.spans[r.span];
    return muted(
      "+" + duration(s.start) + " · " + (s.end == null ? "进行中" : duration(s.end - s.start)),
    );
  };
  const agentLink = (runner, step, title) =>
    button(title, "link agent-jump", () => {
      const agent = (comparison.agent ??= { open: new Set(), filter: "all", follow: false });
      agent.key = String(runner.span);
      agent.step = step?.span ?? null;
      comparison.agentJump(step?.span ?? runner.span, null, "Agent");
    });
  const value = (parent, title, ref) => {
    if (ref == null) return;
    const v = doc.pool[ref];
    parent.append(tree(title, reference(v) ? doc.pool[v.$v] : v));
  };
  const render = { Skill: skillPanel, MCP: mcpPanel, 子代理: delegationPanel }[tab];
  render({ doc, box, rows, view, top, comparison, refresh, jump, timing, agentLink, value, tree });
}
