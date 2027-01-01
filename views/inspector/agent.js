import { el, button, select, duration, labels } from "./ui.js";
import { axis, onProject, place } from "./axis.js";
import { groups, asOf, reached } from "./agent-data.js";
import { reference } from "./history.js";

const kinds = { R: "Runner", D: "持久化", E: "Turn 日志" };
const statuses = {
  ...labels,
  completed: "完成",
  failed: "失败",
  pending: "待确认",
  ack: "已确认",
  queued: "队列中",
  emitting: "提交中",
  cancel: "取消",
  published: "已发布",
  outside: "队列外补发",
  direct: "直接交付",
  unknown: "未观测",
  accepted: "处理器返回真",
  declined: "处理器返回假",
  absent: "无处理器",
  returned: "处理器已返回",
};
const status = (s) => statuses[s] ?? s ?? "未观测";
const tag = (row) => row.lane + "#" + row.n;
const fmt = (us) => "+" + duration(us);
const dot = (...parts) => parts.filter((p) => p != null && p !== "").join(" · ");
export function line(box, ...items) {
  const row = el("div", "agent-line");
  row.append(...items.filter(Boolean));
  box.append(row);
  return row;
}
export function card(box, title, sub) {
  const section = el("section", "agent-card");
  line(section, el("strong", "", title), sub && el("span", "muted", sub));
  box.append(section);
  return section;
}
export function chip(name, value, cls = "") {
  return el("span", "agent-chip " + cls, name + " " + value);
}
export function detail(box, key, title, view, fill) {
  const d = el("details", "agent-more");
  d.append(el("summary", "", title));
  const show = () => {
    if (d.open && d.childElementCount === 1) fill(d);
  };
  d.open = view.open.has(key);
  show();
  d.ontoggle = () => {
    if (d.open) view.open.add(key);
    else view.open.delete(key);
    show();
  };
  box.append(d);
}

export function showAgent(doc, span, panel, tab, comparison, redraw, tree, openTab) {
  const all = groups(doc.agent);
  if (!all.length) {
    panel.append(el("p", "muted", "未观测到 Agent 调用。"));
    return;
  }
  const view = (comparison.agent ??= { open: new Set(), filter: "all", follow: false });
  const group =
    all.find((g) => String(g.key) === view.key) ??
    all.find((g) => g.turn && g.turn.id === view.key) ??
    all.find(
      (g) => g.runner?.steps.some((s) => s.span === span.id) || g.runner?.span === span.id,
    ) ??
    all[0];
  view.key = String(group.key);
  const { runner, turn } = group;
  const box = el("div", "agent-view");
  panel.append(box);
  const selectGroup = select(
    all.map((g) => [g.key, g.title]),
    group.key,
    "Agent 实例",
    (v) => {
      view.key = v;
      view.step = null;
      view.focus = null;
      view.filter = "all";
      view.page = 0;
      comparison.markAgent(null);
      panel.scrollTop = 0;
      redraw();
    },
  );
  const top = line(box, selectGroup);
  if (!doc.info.monitoring || (!doc.policy?.scope && !doc.policy?.options.includes("core")))
    box.append(el("p", "muted", "本次未监控框架内部函数，部分队列交付和上下文处理信息不可用。"));
  const jump = (id, text) => {
    const s = doc.spans[id];
    if (!s) return;
    const b = button(text ?? s.name, "link agent-jump", () => {
      view.focus = null;
      comparison.agentJump(id);
    });
    b.title = s.name + " · #" + id + " · " + fmt(s.start);
    return b;
  };
  const value = (box, name, ref) => {
    if (ref == null) return;
    const v = doc.pool[ref];
    box.append(tree(name, reference(v) ? doc.pool[v.$v] : v, 1));
  };
  const messages = (box, title, point) => {
    if (!point) return;
    const items = point.messages.map((ref) => doc.pool[ref]);
    if (point.historyOmitted)
      box.append(el("small", "muted", title + " · 已省略 " + point.historyOmitted + " 条历史"));
    if (point.omitted)
      box.append(el("small", "muted", title + " · 省略前 " + point.omitted + " 条"));
    box.append(tree(title, items, 1));
  };
  view.selectEvent = (row, at = row.at, id = row.span) => {
    view.filter = "all";
    view.page = null;
    view.follow = false;
    openTab("事件流");
    comparison.agentJump(id, { at, id: row.id, lane: row.lane, label: tag(row) });

    box.ownerDocument.getElementById("agent-event-" + row.id)?.scrollIntoView({ block: "nearest" });
  };
  const eventButton = (row, at = row.at, id = row.span, text = tag(row)) => {
    const b = button(text, "agent-event " + row.lane, () => view.selectEvent(row, at, id));
    b.title = "定位 " + tag(row) + " · " + fmt(at) + " · " + row.type;
    return b;
  };
  const eventLinks = (container, item) => {
    for (const id of new Set([item.start, ...(item.progress ?? []), item.end])) {
      if (doc.agent.events[id]) container.append(eventButton(doc.agent.events[id]));
    }
  };
  if (tab === "事件流") {
    const t = view.follow ? (comparison.current?.point?.at ?? 0) : doc.info.duration;
    const toggle = button("跟随蓝线", "", () => {
      view.follow = !view.follow;
      view.page = null;
      view.focus = null;
      comparison.markAgent(null);
      redraw();
    });
    toggle.setAttribute("aria-pressed", view.follow);
    top.append(toggle, el("span", "muted", view.follow ? "截至 " + fmt(t) : "全部时段"));
    streams({ doc, box, view, group, t, redraw, jump, eventButton, value });
    return;
  }
  if (turn) {
    top.append(
      chip("T" + (turn.task ?? "?"), status(turn.status), turn.status),
      turn.started != null && turn.scheduled != null
        ? chip("排队", duration(Math.max(0, turn.started - turn.scheduled)))
        : el("span", "muted", "未观测到执行开始"),
      el(
        "span",
        "muted",
        dot(
          turn.provider,
          turn.model,
          turn.streaming == null ? null : turn.streaming ? "流式" : "非流式",
          turn.reason,
        ),
      ),
    );
    const metrics = doc.pool[turn.metrics],
      usage = doc.pool[turn.usage]?.tokens;
    if (Number.isFinite(metrics?.first_token_ms))
      top.append(
        chip(
          doc.clock ? "首 Token（原始指标）" : "首 Token",
          duration(metrics.first_token_ms * 1000),
        ),
      );
    if (usage?.input_tokens != null || usage?.output_tokens != null)
      top.append(
        chip("Tokens", (usage.input_tokens ?? "–") + " ↑ " + (usage.output_tokens ?? "–") + " ↓"),
      );
    const saved =
      turn.saved === true
        ? "返回真"
        : turn.saved === false
          ? "返回假"
          : turn.saved
            ? status(turn.saved)
            : "未观测";
    detail(
      box,
      "turn" + turn.id,
      dot(
        "Turn 明细",
        "历史保存 " + saved,
        turn.finished != null ? "已发布终止事件" : null,
        turn.callback != null ? "完成回调已执行" : null,
      ),
      view,
      (d) => {
        line(
          d,
          jump(turn.span, "调度"),
          jump(turn.startSpan, "获得执行机会"),
          jump(turn.execute, "执行"),
          jump(turn.prepare, "准备"),
          jump(turn.prepared, "准备完成"),
          jump(turn.cleanup, "清理"),
          jump(turn.history, "历史保存"),
          jump(turn.finishSpan, "终止事件"),
          jump(turn.callback, "任务完成回调"),
        );
        d.append(
          tree(
            "会话与调度",
            {
              runtime: turn.runtime,
              session_id: turn.session,
              turn_id: turn.id,
              active: turn.active,
              pending: turn.pending,
              persona: turn.persona,
              scheduled: turn.scheduled,
              started: turn.started,
              finished: turn.finished,
              callback: turn.completed,
            },
            0,
          ),
        );
        messages(d, "传给历史保存函数的 Messages", turn.historyInput);
        if (doc.spans[turn.history]?.error)
          d.append(el("p", "error", doc.spans[turn.history].error));
        for (const [k, title] of [
          ["tools", "可用工具"],
          ["metrics", "运行指标"],
          ["usage", "用量"],
          ["result", "TurnResult"],
          ["error", "错误"],
        ])
          value(d, title, turn[k]);
      },
    );
  }
  if (!runner) {
    box.append(el("p", "muted", "未观测到 Runner。"));
    return;
  }
  const s =
    runner.steps.find((s) => s.span === view.step) ??
    runner.steps.find((s) => s.span === span.id) ??
    runner.steps[0];
  const steps = line(
    box,
    jump(runner.span, runner.standalone ? "直接执行 Step" : "Runner"),
    el(
      "span",
      "muted",
      dot("步数 " + runner.steps.length + "/" + (runner.budget ?? "–"), runner.reason),
    ),
    chip(
      "模型请求",
      runner.steps.reduce((n, s) => n + s.requests.length, 0),
    ),
    chip(
      "工具执行",
      runner.steps.reduce((n, s) => n + s.tools.filter((c) => c.execution_id).length, 0),
    ),
  );
  for (const step of runner.steps) {
    const b = button("Step " + step.round, "", () => {
      view.step = step.span;
      redraw();
    });
    b.setAttribute("aria-pressed", step === s);
    steps.append(b);
  }
  const checkpoints = doc.spans[runner.span].checkpoints;
  if (checkpoints?.length)
    steps.append(
      button("比较 Messages", "link", () => {
        comparison.agentJump(
          runner.standalone ? runner.span : (s?.span ?? runner.span),
          null,
          "Messages",
        );
      }),
    );
  if (!s) return;
  view.step = s.span;
  const nav = line(
    box,
    jump(s.span, "step"),
    jump(s.native, "_native_step"),
    jump(s.implementation, "_step"),
    el("span", "muted", dot(s.state + " → " + (s.final ?? "…"), s.reason)),
  );
  if (s.round > runner.budget && runner.budget != null) nav.append(chip("预算外", "追加步骤"));
  const grid = el("div", "agent-grid");
  box.append(grid);
  const left = el("div"),
    right = el("div");
  grid.append(left, right);
  for (const [i, m] of s.requests.entries()) {
    const item = card(
      left,
      "模型请求 " + (i + 1),
      dot(m.provider, m.model, m.streaming ? "流式" : "非流式"),
    );
    const head = line(
      item,
      jump(m.span, "请求记录"),
      jump(m.providerSpan, m.streaming ? "text_chat_stream" : "text_chat"),
      chip("", status(m.status), m.status),
      m.duration != null &&
        el("span", "muted", (doc.clock ? "原始指标 " : "") + duration(m.duration * 1000)),
    );
    eventLinks(head, m);
    if (m.request_id) item.append(el("code", "muted", "request_id " + m.request_id));
    detail(item, "model" + m.span, "请求、上下文与用量", view, (d) => {
      value(d, "ProviderRequest", m.request);
      value(d, "调用 Provider 前的参数", m.providerArgs);
      messages(d, "请求时 Messages", m.messages);
      value(d, "用量", m.usage);
      value(d, "错误", m.error);
    });
  }
  for (const c of s.contexts) {
    const item = card(
      left,
      "上下文处理",
      dot(
        c.returned
          ? c.sameInput
            ? JSON.stringify(c.before) === JSON.stringify(c.returned)
              ? "返回原列表"
              : "原列表内容已变化"
            : "返回新列表"
          : null,
        c.adopted ? (c.sameReturned ? "采用返回列表" : "采用其他列表") : null,
      ),
    );
    line(item, jump(c.span, "ContextManager.process"), jump(c.at, "采用位置"));
    if (c.before && c.returned && c.before.messages.length > c.returned.messages.length)
      item.append(
        el(
          "span",
          "muted",
          "处理后减少 " + (c.before.messages.length - c.returned.messages.length) + " 条可见消息",
        ),
      );
    for (const [key, title] of [
      ["before", "输入"],
      ["returned", "返回"],
      ["adopted", "Runner 已采用"],
    ])
      messages(item, title, c[key]);
  }
  if (checkpoints?.length) {
    const item = card(
      left,
      "Messages",
      s.round === runner.steps.length ? "最后一步" : "Step " + s.round,
    );
    messages(item, "初始", checkpoints[0]);
    messages(
      item,
      "本步结束",
      checkpoints.find((p) => p.label === "Step " + s.round),
    );
    messages(
      item,
      "最终",
      checkpoints.find((p) => p.label === "结束"),
    );
  } else left.append(el("p", "muted", "本次未记录 Messages。可在追踪前选择「Agent 调试」。"));
  if (!s.tools.length) right.append(el("p", "muted", "本步未观测到模型提出工具调用。"));
  for (const [i, c] of s.tools.entries()) {
    const item = card(
      right,
      c.name ?? "工具调用",
      dot("call_id " + (c.call_id ?? "–"), c.execution_id && "execution_id " + c.execution_id),
    );
    const head = line(
      item,
      chip("", status(c.status), c.status),
      jump(c.model, "模型提议"),
      jump(c.hook, "执行前 Hook"),
      jump(c.span, "执行工具"),
      jump(c.handler),
    );
    if (c.span) {
      const feature = doc.capabilities?.rows.find(
        (r) =>
          r.toolSpan === c.span &&
          ["mcp", "delegation", "skill"].includes(r.section) &&
          r.kind !== "otherFile",
      );
      if (feature) {
        const tab = { mcp: "MCP", delegation: "子代理", skill: "Skill" }[feature.section];
        head.append(
          button(tab + " 详情", "link agent-jump", () => {
            const state = (comparison.capabilities ??= {});
            state[tab] = {
              open: new Set(),
              group: String(runner.span),
              server: feature.server ?? "",
              agent: feature.agent ?? "",
            };
            comparison.agentJump(feature.span, null, tab);
          }),
        );
      }
    }
    if (c.timeout) head.append(jump(c.timeout, "执行超时"));
    eventLinks(head, c);
    const key = s.span + "-" + i;
    if (c.proposed != null && c.actual != null && c.proposed !== c.actual)
      item.append(el("small", "agent-change", "模型参数与执行参数不同"));
    detail(item, "args" + key, "模型参数、Hook 与实际调用", view, (d) => {
      for (const [k, title] of [
        ["schema", "工具定义"],
        ["proposed", "模型提议"],
        ["before", "Hook 前"],
        ["hookAfter", "Hook 后"],
        ["after", "执行器入口"],
        ["actual", c.status === "rejected" ? "拒绝时参数" : "ToolStarted.arguments"],
      ])
        value(d, title, c[k]);
      value(d, "处理函数绑定参数", doc.spans[c.handler]?.bound);
    });
    detail(item, "out" + key, "原始返回与执行器结果", view, (d) => {
      line(
        d,
        ...(c.executor ?? []).map((id) => jump(id, doc.spans[id].name.split(".").at(-1))),
        jump(c.local, "本地调用"),
        jump(c.hookEnd, "执行后 Hook"),
      );
      for (const x of doc.spans[c.handler]?.outputs ?? []) value(d, "原始 " + x.op, x.value);
      for (const ref of c.raw ?? []) value(d, "原始 yield", ref);
      for (const x of doc.spans[c.span]?.outputs ?? []) value(d, "执行器 " + x.op, x.value);
      value(d, "结果", c.result);
      value(d, "错误", c.error);
    });
    const trail = line(item);
    for (const id of c.sends ?? [])
      trail.append(jump(id, "直接发送 · " + status(doc.spans[id].state)));
    if (c.background)
      trail.append(jump(c.background, "后台任务 · " + status(doc.spans[c.background].state)));
    for (const [k, name] of [
      ["append", "写入 Messages"],
      ["requestAppend", "写入请求"],
      ["next", "后续请求"],
    ]) {
      if (!c[k]) continue;
      const dest = doc.spans[c[k]];
      if (k === "next") {
        const next = runner.steps.find((step) => step.requests.some((m) => m.span === c.next));
        const b = jump(c.next, name + (next ? " · Step " + next.round : ""));
        const original = b.onclick;
        b.onclick = () => {
          if (next) view.step = next.span;
          original();
        };
        trail.append(b);
      } else trail.append(jump(c[k], name + " · " + status(dest.state)));
    }
    if (turn?.history) trail.append(jump(turn.history, "历史保存"));
    if (!c.append) trail.append(el("span", "muted", "未观测到上下文回填"));
  }
}

function streams({ doc, box, view, group, t, redraw, jump, eventButton, value }) {
  const data = asOf(doc, group, t);
  const counts = line(box);
  for (const [k, title] of [
    ["put", "入队"],
    ["take", "取出"],
    ["queued", "队列中"],
    ["pending", "待确认"],
    ["ack", "已确认"],
    ["cancel", "取消"],
    ["published", "已发布"],
  ])
    counts.append(chip(title, data[k], data[k] ? k : ""));
  for (const r of data.readers) {
    const start = r.wait?.[0];
    const notice = r.notices.length
      ? dot(
          "等待期间追加 E#" +
            r.notices[0].n +
            (r.notices.length > 1 ? "–" + r.notices.at(-1).n : ""),
        )
      : null;
    line(
      box,
      jump(r.span.id, "读者 T" + r.span.task + " · #" + r.span.id),
      el("b", "", r.cursor == null ? "游标未知" : r.cursor ? "读至 E#" + r.cursor : "尚未读取"),
      el(
        "span",
        "muted",
        dot(
          r.wait
            ? r.notices.length
              ? "已通知，尚未恢复"
              : "从 " + fmt(start) + " 等待通知"
            : r.ended
              ? r.span.cutoff
                ? "观测截止"
                : "已退出"
              : "未等待",
          notice,
          r.cached ? "启动时已缓存 " + r.cached + " 条" : null,
        ),
      ),
    );
  }
  const filters = line(box);
  for (const [key, name] of [["all", "全部"], ...Object.entries(kinds)]) {
    const b = button(
      dot(
        key === "all" ? name : key + " " + name,
        data.rows.filter(({ row }) => key === "all" || key === row.lane).length,
      ),
      "agent-filter " + key,
      () => {
        view.page = null;
        view.filter = key;
        redraw();
      },
    );
    b.setAttribute("aria-pressed", key === view.filter);
    filters.append(b);
  }
  const rows = data.rows.filter(({ row }) => view.filter === "all" || row.lane === view.filter);
  if (!rows.length) {
    box.append(
      el(
        "p",
        "muted",
        view.follow ? "这个时刻还没有符合条件的事件。" : "当前筛选范围内未观测到事件。",
      ),
    );
    return;
  }
  const size = 60;
  const last = Math.floor((rows.length - 1) / size);
  const index = rows.findIndex(({ row }) => row.id === view.focus);
  const page = Math.min(
    last,
    view.page ?? (index >= 0 ? Math.floor(index / size) : view.follow ? last : 0),
  );
  if (last > 0) {
    const turn = (n) => {
      view.page = page + n;
      redraw();
    };
    const prev = button("上一页", "link", () => turn(-1)),
      next = button("下一页", "link", () => turn(1));
    prev.disabled = !page;
    next.disabled = page === last;
    filters.append(prev, el("span", "muted", page + 1 + " / " + (last + 1)), next);
  }
  const list = el("div", "agent-log");
  box.append(list);
  const publications = new Map();
  for (const { row } of data.rows) if (row.from != null) publications.set(row.from, row);
  for (const { row, state, sink } of rows.slice(page * size, page * size + size)) {
    const item = el("div", "agent-record" + (view.focus === row.id ? " focused" : ""));
    item.id = "agent-event-" + row.id;
    list.append(item);
    const other = row.from != null ? doc.agent.events[row.from] : publications.get(row.id);
    const head = line(
      item,
      eventButton(row),
      el("code", "agent-type", row.type),
      el("span", "muted", fmt(row.at)),
      chip("", status(state), state),
    );
    if (row.lane === "D") head.append(chip("", status(sink), sink));
    if (other)
      head.append(
        eventButton(
          other,
          other.at,
          other.span,
          (row.from != null ? "来自 " : "发布为 ") + tag(other),
        ),
      );
    const reads =
      row.lane !== "E"
        ? []
        : data.readers.flatMap((r) =>
            r.reads
              .filter((x) => x.event_id === row.event_id)
              .map((x) => ({ id: r.span.id, at: x.at })),
          );
    if (row.lane === "E")
      head.append(
        el("span", "muted", reads.length ? "已读 " + reads.length + " 个读者" : "未观测到读取"),
      );
    if (row.step)
      head.append(
        el(
          "span",
          "muted",
          "Step " + (group.runner?.steps.find((s) => s.span === row.step)?.round ?? "–"),
        ),
      );
    detail(item, "event" + row.id, "时间点与载荷", view, (d) => {
      const actions = line(
        d,
        jump(row.span),
        reached(row.deliver, t) && jump(row.consumer, "交付函数"),
        reached(row.sinkAt, t) && jump(row.sink, "写入处理器"),
      );
      for (const [key, title, target] of [
        ["put", "入队"],
        ["take", "取出"],
        ["deliver", "交付", "consumer"],
        ["output", "Step 产出", "step"],
        ["sinkAt", "处理器入口", "sink"],
        ["sinkEnd", "处理器退出", "sink"],
        ["ack", "确认", "consumer"],
        ["cancel", "取消"],
      ]) {
        if (reached(row[key], t))
          actions.append(
            eventButton(row, row[key], row[target] ?? row.span, title + " " + fmt(row[key])),
          );
      }
      for (const r of reads)
        actions.append(eventButton(row, r.at, r.id, "读者 #" + r.id + " " + fmt(r.at)));
      for (const key of [
        "turn",
        "event_id",
        "message_id",
        "request_id",
        "execution_id",
        "call_id",
      ]) {
        if (row[key] != null) d.append(el("div", "muted", key + " · " + row[key]));
      }
      if (row.value != null) value(d, "载荷", row.value);
      else d.append(el("span", "muted", "该载荷未采集"));
    });
  }
}

// Use the existing sticky Watch strip so events and spans share exactly one scale.
export function eventTracks(doc, comparison, enabled) {
  const chart = document.querySelector("#timeline .chart");
  if (!chart) return;
  const view = comparison.agent;
  let strip = chart.querySelector(".watch-strip");
  let tracks = strip?.querySelector(".agent-lanes");
  const key =
    enabled && view
      ? [doc.info.id, doc.info.duration, view.key, doc.agent.events.length].join("/")
      : null;
  if (tracks && tracks.dataset.key !== key) {
    tracks.remove();
    tracks = null;
    if (!strip.children.length) {
      strip.remove();
      strip = null;
    }
  }
  if (!key) {
    if (tracks === null && !strip) comparison.alignLinks();
    return;
  }
  if (!tracks) {
    // Live refresh can replace a Turn-only selection as its Runner starts.
    const group = groups(doc.agent).find((g) => String(g.key) === view.key);
    if (!group) return;
    if (!strip) {
      strip = el("div", "watch-strip");
      chart.querySelector(".ruler").after(strip);
    }
    tracks = el("div", "agent-lanes");
    tracks.dataset.key = key;
    const total = Math.max(doc.info.duration, 1);
    const { rows } = asOf(doc, group, total);
    for (const [lane, title] of Object.entries(kinds)) {
      const entries = rows.filter((x) => x.row.lane === lane);
      if (!entries.length) continue;
      const row = el("div", "watch-row " + lane),
        name = el("div", "names"),
        track = el("div", "track");
      name.append(el("b", "", lane), el("span", "", title));
      const marks = el("div", "agent-marks");
      for (const { row: r } of entries) {
        const b = button(tag(r), "", (e) => {
          e.stopPropagation();
          view.selectEvent(r);
        });
        b.dataset.event = r.id;
        b.title = dot(tag(r), r.type, fmt(r.at));
        const end = r.route === "queue" ? (r.ack ?? r.cancel ?? total) : null;
        onProject(b, () => place(b, axis.fraction(r.at), end == null ? null : axis.fraction(end)));
        marks.append(b);
      }
      track.append(marks);
      row.append(name, track);
      tracks.append(row);
    }
    if (tracks.children.length) {
      const pinned = strip.querySelector(".cost-row") ?? strip.querySelector(".task-row");
      if (pinned) pinned.after(tracks);
      else strip.prepend(tracks);
    } else if (!strip.children.length) strip.remove();
    comparison.alignLinks();
  }
  const until = view.follow ? (comparison.current?.point?.at ?? 0) : doc.info.duration;
  onProject(tracks, () => {
    const visible = Math.max(0, Math.min(1, axis.fraction(until)));
    tracks.style.setProperty("--until", 100 * visible + "%");
  });
  tracks.querySelector(".selected")?.classList.remove("selected");
  if (view.focus != null)
    tracks.querySelector('[data-event="' + view.focus + '"]')?.classList.add("selected");
}
