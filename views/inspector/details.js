import { capabilityTabs } from "./capability-data.js";
import { showCapabilities } from "./capabilities.js";
export function viewingDelegation() {
  return tab === "子代理";
}
import { alignMessages } from "./agent-data.js";
import { showAgent, eventTracks } from "./agent.js";
import { configuration } from "./settings.js";
import { reference, objectName, omission } from "./history.js";
import { $, el, button, select, labels, duration, relations, kinds } from "./ui.js";
import { lengthOf, folded, intervals } from "./timeline.js";
import { comparisonHeading, objectComparison } from "./comparison.js";

let tab, start, end, left, right, changesOnly, pointCount, clickedPause;
export function openTab(name) {
  tab = name;
  $("panel").scrollTop = 0;
}
export function comparing(comparison) {
  if (["关键对象", "时间标记", "Agent", "事件流", "Skill", "MCP", "子代理"].includes(tab))
    return true;
  return tab === "对象树" || (comparison.base && (tab === "字段变化" || tab === "JSON"));
}

export function resetDetails(pause, comparison) {
  const keepTab = comparison && comparing(comparison);
  if (!keepTab) tab = null;
  start = end = left = right = null;
  clickedPause = pause?.before != null && pause.after != null ? pause : null;
  if (clickedPause && !keepTab) tab = "字段变化";
  changesOnly = false;
  pointCount = 0;
  if (!keepTab) $("panel").scrollTop = 0;
}
function plain(x) {
  if (x === undefined) return "—";
  return typeof x === "string" ? x : JSON.stringify(x, null, 2);
}
function code(x) {
  return el("pre", "code", plain(x));
}
function tree(name, value, depth = 0) {
  if (value === null || typeof value !== "object") {
    const line = el("div", "field");
    line.append(el("b", "", name), el("span", "", plain(value)));
    return line;
  }
  const box = el("details", "object");
  const entries = Object.entries(value);
  const title = el(
    "summary",
    "",
    name + "  " + (Array.isArray(value) ? "[" + entries.length + "]" : "{" + entries.length + "}"),
  );
  box.append(title);
  function fill() {
    if (!box.open || box.childElementCount > 1) return;
    for (const [k, v] of entries) box.append(tree(k, v, depth + 1));
  }
  box.ontoggle = fill;
  box.open = depth === 0;
  fill();
  return box;
}

function captureSummary(panel, { info, policy }) {
  panel.append(
    tree("快照池用量", info.snapshotBytes + " / " + policy.limit + " 字节"),
    tree("追踪对象数", info.objectCount),
  );
  if (info.earlyStop) panel.append(tree("追踪提前终止", info.earlyStop));
  const omitted = {};
  for (const [reason, count] of Object.entries(info.omissions)) {
    const distinct = info.distinctOmissions?.[reason];
    const total = (distinct == null ? "" : distinct + " 种不同内容 · ") + "累计 " + count + " 次";
    if (reason === "快照字节") {
      panel.append(tree("快照空间已耗尽", "可用预算不足以保存新版本 · " + total));
    } else {
      const label = {
        长文本: "普通文本超过 " + (policy.textLimit ?? 4096) + " 个字符",
        媒体数据: "媒体仅保留类型与长度",
        二进制数据: "二进制数据仅保留类型与长度",
        临时快照字节: "候选函数的临时快照超出预算",
        对象数量: "可用对象名额不足",
        集合长度: "集合超过 128 项",
        快照深度或长度: "达到采样深度或节点数量上限",
      }[reason];
      omitted[label ?? reason] = total;
    }
  }
  if (Object.keys(omitted).length) panel.append(tree("部分字段已省略", omitted));
  panel.append(tree("采集设置", configuration(policy)));
}

function diff(a, b, path, output) {
  if (a === b) return;
  if (
    a &&
    b &&
    typeof a === "object" &&
    typeof b === "object" &&
    Array.isArray(a) === Array.isArray(b)
  ) {
    for (const key of new Set([...Object.keys(a), ...Object.keys(b)])) {
      const name = Array.isArray(a) ? path + "[" + key + "]" : (path ? path + "." : "") + key;
      diff(
        Object.hasOwn(a, key) ? a[key] : undefined,
        Object.hasOwn(b, key) ? b[key] : undefined,
        name,
        output,
      );
    }
    return;
  }
  output.push([path, a, b]);
}

function snapshots(doc, span, panel, redraw, comparison) {
  comparison.bookmarks.selector(panel);
  if (comparing(comparison)) {
    panel.append(comparisonHeading(comparison));
    if (tab === "对象树") {
      objectComparison(panel, comparison);
      return;
    }
    const a = comparison.base.value;
    const b = comparison.current?.value;
    if (!a || !b) return;
    if (tab === "JSON") {
      const columns = el("div", "columns");
      columns.append(code(a), code(b));
      panel.append(columns);
    } else {
      const bar = el("div", "controls");
      panel.append(bar);
      showChanges(a, b, bar, panel, true);
    }
    return;
  }
  if (span.before == null) {
    panel.append(
      el("p", "muted", doc.info.mode === "basic" ? "该事件仅记录耗时。" : "此调用没有起始快照。"),
    );
    return;
  }
  const options = [[span.before, "开始"]];
  for (const [i, p] of span.pauses.entries()) {
    if (p === clickedPause) {
      start = options.length;
      end = start + 1;
      clickedPause = null;
    }
    if (p.before != null) options.push([p.before, "Yield " + (i + 1)]);
    if (p.after != null) options.push([p.after, "恢复 " + (i + 1)]);
  }
  if (span.after != null) options.push([span.after, "结束"]);
  if (options.length === 1) {
    panel.append(tree("开始 · AstrMessageEvent", doc.pool[span.before]));
    return;
  }
  const choices = options.map((pair, i) => [i, pair[1]]);
  const bar = el("div", "controls");
  const last = options.length - 1;
  bar.append(
    select(choices, start ?? 0, "起始快照", (v) => {
      start = +v;
      redraw();
    }),
    el("span", "", "→"),
    select(choices, end ?? last, "对比快照", (v) => {
      end = +v;
      redraw();
    }),
  );
  panel.append(bar);
  const a = doc.pool[options[start ?? 0][0]],
    b = doc.pool[options[end ?? last][0]];
  if (tab === "JSON") {
    const columns = el("div", "columns");
    columns.append(code(a), code(b));
    panel.append(columns);
    return;
  }
  showChanges(a, b, bar, panel, false);
}

function showChanges(a, b, bar, panel, pinned) {
  const changes = [];
  diff(a, b, "", changes);
  bar.append(el("span", "subtle", changes.length + " 处变化"));
  if (!changes.length) {
    panel.append(el("p", "muted", "两个时间点的事件字段相同。"));
    return;
  }
  const table = el("div", "diff");
  const headings = pinned ? ["字段", "基准", "当前"] : ["字段", "Before", "After"];
  for (const name of headings) table.append(el("b", "", name));
  for (const [path, oldValue, newValue] of changes) {
    const kind = oldValue === undefined ? "new" : newValue === undefined ? "removed" : "edited";
    const mark = { new: "+ ", removed: "− ", edited: "~ " }[kind];
    const cells = [el("span", kind, mark + (path || "Event")), code(oldValue), code(newValue)];
    if (pinned) for (const cell of cells) cell.dataset.change = kind;
    table.append(...cells);
  }
  panel.append(table);
}

function messages(doc, span, panel, redraw) {
  let runner = span;
  while (runner && runner.kind !== "runner") runner = doc.spans[runner.parent];
  const points = runner?.checkpoints;
  if (!points?.length) {
    panel.append(el("p", "muted", "开启「本轮 Messages」后可查看 Runner 上下文。"));
    return;
  }
  const latest = points.length - 1;
  if (right == null || (right === pointCount - 1 && points.length > pointCount)) {
    right = Math.min(
      latest,
      span.round ?? (points[latest].label === "结束" && latest > 1 ? latest - 1 : latest),
    );
    left = Math.max(0, right - 1);
  }
  pointCount = points.length;
  const strip = el("div", "points");
  const choices = points.map((p, i) => [i, p.label + " · " + p.messages.length + " 条"]);
  choices.forEach(([i, title]) => {
    const b = button(title, i === right ? "selected" : "", () => {
      right = i;
      left = Math.max(0, i - 1);
      redraw();
    });
    b.title = "+" + duration(points[i].at);
    strip.append(b);
  });
  panel.append(strip);
  const bar = el("div", "controls");
  const a = points[left],
    b = points[right];
  const rows = alignMessages(doc.pool, a.messages, b.messages);
  const edits = rows.filter(([kind]) => kind === "edited").length;
  const added = rows.filter(([kind]) => kind === "new").length;
  const removed = rows.filter(([kind]) => kind === "removed").length;
  bar.append(
    el("span", "", "对比"),
    select(choices, left, "对比轮次", (v) => {
      left = +v;
      redraw();
    }),
    el("span", "new", "+" + added),
    el("span", "removed", "−" + removed),
    el("span", "edited", "修改 " + edits),
    button(changesOnly ? "查看全部" : "仅看变化", "link", () => {
      changesOnly = !changesOnly;
      redraw();
    }),
  );
  panel.append(bar);
  if (a.historyOmitted || b.historyOmitted)
    panel.append(
      el(
        "p",
        "muted",
        "按上下文范围省略历史消息 · 基准 " +
          (a.historyOmitted || 0) +
          " 条，当前 " +
          (b.historyOmitted || 0) +
          " 条",
      ),
    );
  if (a.omitted || b.omitted) panel.append(el("p", "muted", "仅保留每轮最后 512 条上下文。"));
  if ([a, b].some((p) => new Set(p.messages).size < p.messages.length))
    panel.append(el("p", "muted", "有重复内容，缺少唯一标识时按顺序对齐，归属可能不唯一。"));
  if ([a, b].some((p) => p.messages.includes(0)))
    panel.append(el("p", "error", "存在未保存的消息，无法判断其内容是否相同。"));
  if (changesOnly && !added && !removed && !edits)
    panel.append(el("p", "muted", "所选轮次的上下文相同。"));
  for (const [kind, ref, old] of rows) {
    if (changesOnly && kind === "same") continue;
    const message = doc.pool[ref];
    const block = el("div", "message " + kind);
    const role = String(message?.role || "message").toUpperCase();
    block.append(
      el(
        "b",
        "",
        role + { same: "", new: "  + 新增", removed: "  − 移除", edited: "  Δ 替换" }[kind],
      ),
    );
    if (kind === "edited") block.append(tree("原消息", doc.pool[old], 1));
    if (typeof message === "string") block.append(code(message));
    else {
      if (message.content != null) block.append(code(message.content));
      const rest = Object.fromEntries(
        Object.entries(message).filter(
          ([key, value]) => key !== "role" && key !== "content" && value != null,
        ),
      );
      if (Object.keys(rest).length) block.append(tree("调用与属性", rest));
    }
    panel.append(block);
  }
}

function showOperations(doc, span, panel) {
  for (const op of span.operations) {
    const block = el("div", "message");
    const title = (kinds[op.kind] || op.kind) + " · " + op.name;
    block.append(el("b", "", title), tree("状态", labels[op.state] || op.state));
    block.append(tree("开始", "+" + duration(op.start)));
    if (op.end != null) block.append(tree("耗时", duration(op.end - op.start)));
    if (op.args != null) block.append(tree("调用参数", doc.pool[op.args]));
    for (const out of op.outputs || [])
      block.append(tree(out.type + " · +" + duration(out.at), doc.pool[out.value]));
    panel.append(block);
  }
}

function showLinks(doc, node, panel, jump) {
  for (const { source, link } of node.links) {
    const outgoing = source === node;
    const target = doc.spans[outgoing ? link.target : link.source];
    const label =
      (outgoing ? "↗ " : "↙ ") +
      (link.label || relations[link.kind]) +
      (outgoing ? "去向 · " : "来源 · ") +
      (target.task ? "T" + target.task + " · " : "") +
      target.name;
    const row = el("div", "field relation");
    const at = outgoing ? link.at : (link.received ?? link.at);
    row.append(
      el("b", "", at != null ? "+" + duration(at) : "关联调用"),
      button(label, "link jump", () => jump(target.id, outgoing ? link.received : link.at)),
    );
    panel.append(row);
  }
}

export function showDetails(doc, node, jump, comparison) {
  const { span } = node;
  const { pool } = doc;
  const panel = $("panel");
  const position = panel.scrollTop;
  const redraw = () => showDetails(doc, node, jump, comparison);
  const tabs = ["概览"];
  if (doc.policy) {
    if (doc.objects.length) tabs.push("关键对象");
    if (doc.info.mode !== "basic") tabs.push("对象历史");
  } else if (span.before != null || comparison.base) tabs.push("字段变化", "对象树", "JSON");
  else if (doc.info.mode !== "basic") tabs.push("对象树");
  if (doc.agent?.runners?.length || doc.agent?.turns?.length) tabs.push("Agent", "事件流");
  const features = capabilityTabs(doc);
  tabs.push(...features);
  if (doc.policy || span.kind === "handler" || span.args != null || span.outputs.length)
    tabs.push("参数与返回值");
  if (
    (span.argsAfter != null && span.argsAfter !== span.args) ||
    (span.boundAfter != null && span.boundAfter !== span.bound)
  )
    tabs.push("参数变化");
  if (span.operations?.length) tabs.push("模型与工具");
  if (["step", "runner"].includes(span.kind) && doc.info.mode === "full") tabs.push("Messages");
  if (span.error) tabs.push("异常");
  tabs.push("时间标记");
  if (!tab || !tabs.includes(tab)) {
    if (span.error) tab = "异常";
    else if (tabs.includes("关键对象")) tab = "关键对象";
    else if (tabs.includes("Messages")) tab = "Messages";
    else if (span.kind === "handler" && doc.info.mode !== "basic") tab = "参数与返回值";
    else tab = span.before != null ? "字段变化" : "概览";
  }
  $("node").textContent = (span.task ? "T" + span.task + " · " : "") + span.name;
  $("node").title = span.name;
  $("tabs").replaceChildren(
    ...tabs.map((t) =>
      button(
        t + (t === "概览" && node.links.length ? " ↗" + node.links.length : ""),
        t === tab ? "selected" : "",
        () => {
          tab = t;
          if (t !== "事件流") comparison.markAgent(null);
          panel.scrollTop = 0;
          redraw();
        },
      ),
    ),
  );
  panel.replaceChildren();
  if (tab === "时间标记") comparison.bookmarks.panel(panel);
  else if (features.includes(tab)) showCapabilities(doc, tab, panel, comparison, redraw, tree);
  else if (tab === "Agent" || tab === "事件流") {
    showAgent(doc, span, panel, tab, comparison, redraw, tree, openTab);
  } else if (tab === "概览") {
    const time = node.costs;
    const blocks = node.graph ? intervals(node, false) : null;
    const root = node.taskRoot;
    const modern = doc.info.schema >= 2;
    const pipeline = span.kind === "event" && doc.spans.find((s) => s.kind === "pipeline");
    showLinks(doc, node, panel, jump);
    const fields = {
      类型: span.kind === "hook" ? "钩子分发" : span.hook ? "钩子处理器" : kinds[span.kind],
      状态: labels[span.state],
      记录起点: {
        platform: "平台处理",
        enqueue: "事件入队",
        dequeue: "事件出队",
        background: "后台任务创建",
      }[span.coverage],
      恢复自: doc.spans[span.continuation]?.name,
      采集范围:
        span.kind === "event" && doc.info.schema >= 3
          ? doc.info.monitoring
            ? "业务入口与内部函数"
            : "业务入口"
          : undefined,
      源码位置: span.file ? span.file + ":" + span.line : undefined,
      回调: span.callback ? "CB" + span.callback : undefined,
      注册时间: span.registered != null ? "+" + duration(span.registered) : undefined,
      等待原因: span.waitReason,
      快照范围:
        omission(span) ||
        {
          key: "关键函数",
          custom: "自定义",
          watch: "指定局部变量",
          task: "Task 关联",
          change: "边界发生变化",
          error: "异常退出",
          wait: "异步等待",
          yield: "业务产出",
        }[span.snapshot] ||
        (span.internal && !doc.policy ? "内部调用仅记录时间与调用关系" : undefined),
      快照采样边界:
        !span.id && doc.info.sampledEdges != null
          ? doc.info.sampledEdges + " 次，保留 " + doc.info.retainedEdges + " 次"
          : undefined,
      归属关系: {
        spawn: "创建任务",
        call: "函数调用",
        yield: "产出后调度",
        callback: "回调注册",
        unresolved: "来源未确定",
        background: "由关联记录创建",
        slice: "本次消息的时间切片",
      }[span.relation],
      所属任务: span.task ? "Task #" + span.task : undefined,
      "Turn ID": span.turnId,
      任务创建: root?.created != null ? "+" + duration(root.created) : undefined,
      创建至首次观测:
        root?.created != null ? duration(Math.max(0, root.start - root.created)) : undefined,
      插件: span.plugin,
      钩子: span.hook,
      优先级: span.priority,
      轮次: span.round,
      上游暂停:
        span.yieldIndex != null
          ? [doc.spans[span.yieldOwner]?.name, "yield #" + span.yieldIndex]
              .filter(Boolean)
              .join(" · ")
          : undefined,
      消息结果: span.empty ? "无结果" : undefined,
      开始: "+" + duration(span.start),
      结束: span.end == null ? "进行中" : "+" + duration(span.end),
      [doc.clock ? "扣除后耗时（估算）" : "总耗时"]: duration(time.total),
      实测总耗时: doc.clock && !span.id ? duration(doc.info.duration + doc.clock.cost) : undefined,
      字段快照开销:
        span.kind === "event" && doc.info.snapshotUs ? duration(doc.info.snapshotUs) : undefined,
      [modern ? "自身执行" : "推算自身耗时"]:
        span.kind !== "event" ? duration(time.self) : undefined,
      "本行执行（含隐藏调用）":
        modern && lengthOf(node.active) !== time.self ? duration(lengthOf(node.active)) : undefined,
      下级执行: blocks?.child.length ? duration(lengthOf(blocks.child)) : undefined,
      下级调用覆盖: time.calls ? duration(time.calls) : undefined,
      本行快照开销: blocks?.overhead.length ? duration(lengthOf(blocks.overhead)) : undefined,
      未记录时长: blocks?.unrecorded.length ? duration(lengthOf(blocks.unrecorded)) : undefined,
      子树执行并集:
        modern && (span.kind !== "event" || doc.info.schema < 3) && node.children.length
          ? duration(lengthOf(folded(node)))
          : undefined,
      "Task 直接挂起": modern && time.waiting ? duration(time.waiting) : undefined,
      "Task 传递挂起": blocks?.waitingChild.length
        ? duration(lengthOf(blocks.waitingChild))
        : undefined,
      "Yield 暂停": span.pauses.length
        ? duration(time.paused) + " · " + (span.yields ?? span.pauses.length) + " 次"
        : undefined,
      展示来源: doc.spans[span.parent]?.name,
      实际调用者: doc.spans[span.caller]?.name,
      平台接收至入队: span.coverage === "platform" ? duration(span.queued) : undefined,
      排队耗时:
        span.queued != null
          ? duration(span.dequeued - span.queued)
          : span.coverage && span.coverage !== "background"
            ? "未知"
            : undefined,
      会话隔离前:
        span.sessionAfter && span.sessionAfter !== span.sessionBefore
          ? span.sessionBefore
          : undefined,
      会话隔离后:
        span.sessionAfter && span.sessionAfter !== span.sessionBefore
          ? span.sessionAfter
          : undefined,
      等待调度:
        span.dispatched != null && pipeline?.created != null
          ? duration(span.dispatched - pipeline.created)
          : undefined,
      管道耗时:
        span.dispatched != null && span.pipelineEnd != null
          ? duration(span.pipelineEnd - span.dispatched)
          : undefined,
      分发耗时: span.dispatchEnd != null ? duration(span.dispatchEnd - span.dequeued) : undefined,
      收尾耗时:
        span.pipelineEnd != null && span.end != null
          ? duration(span.end - span.pipelineEnd)
          : undefined,
      触发来源: doc.spans[span.trigger]?.name || span.route,
      路由配置: span.profile,
      路由完成: span.routed != null ? "+" + duration(span.routed) : undefined,
      进入管道: span.dispatched != null ? "+" + duration(span.dispatched) : undefined,
      结束原因: span.kind === "event" && doc.info.earlyStop ? undefined : span.reason,
      "Trace ID": doc.info.trace,
      "会话 ID": doc.info.session,
    };
    for (const [name, value] of Object.entries(fields))
      if (value != null) panel.append(tree(name, value));
    if (span.kind === "event" && doc.policy) captureSummary(panel, doc);
    if (span.waits?.length)
      panel.append(
        tree(
          "等待区间",
          span.waits.map(([a, b]) => duration(a) + " → " + (b == null ? "…" : duration(b))),
        ),
      );
    if (span.decision) panel.append(tree("退出时的分支条件", span.decision));
    if (span.pauses.length)
      panel.append(
        tree(
          "暂停区间",
          span.pauses.map(
            (p) => duration(p.start) + " → " + (p.end == null ? "…" : duration(p.end)),
          ),
        ),
      );
  } else if (tab === "关键对象") comparison.objects.panel(panel, span, comparison, redraw);
  else if (tab === "对象历史") comparison.objects.history(panel);
  else if (tab === "模型与工具") showOperations(doc, span, panel);
  else if (tab === "Messages") messages(doc, span, panel, redraw);
  else if (tab === "异常") panel.append(code(span.error));
  else if (tab === "参数变化") {
    const changes = [];
    if (span.argsAfter != null) diff(pool[span.args], pool[span.argsAfter], "", changes);
    else diff(pool[span.bound], pool[span.boundAfter], "", changes);
    for (const [name, before, after] of changes)
      panel.append(tree(name, { Before: before, After: after }));
  } else if (tab === "参数与返回值") {
    if (doc.policy && omission(span)) {
      panel.append(el("p", "muted", omission(span)));
    } else if (doc.policy) {
      const opts = new Set(doc.policy.options);
      const line = (label, value, w) => {
        const bar = el("div", "object-actions");
        bar.append(el("b", "", label));
        if (w) bar.append(comparison.objects.watchButton(w));
        if (reference(value)) {
          bar.append(
            button("查看 " + objectName(doc, value.$id), "link", () => {
              openTab("关键对象");
              comparison.objects.inspect(value.$id, span, w?.kind === "argument" ? "start" : "end");
            }),
          );
        }
        panel.append(bar);
        if (reference(value)) panel.append(tree(objectName(doc, value.$id), pool[value.$v]));
        else panel.append(tree("值", value));
      };
      const ref = span.bound ?? span.args;
      if (ref != null) {
        const value = pool[ref];
        if (value && typeof value === "object" && !value.$state)
          for (const [key, v] of Object.entries(value))
            line("参数 · " + key, v, { span: span.id, kind: "argument", path: [key] });
        else line("参数", value);
      } else
        panel.append(el("p", "muted", opts.has("arguments") ? "未取得绑定参数" : "参数采集未开启"));
      for (const [key, values] of Object.entries(span.locals ?? {})) {
        line(
          "局部变量 · " + key,
          Object.fromEntries(
            Object.entries(values).map(([edge, ref]) => [
              edge === "in" ? "入口" : "出口",
              pool[ref],
            ]),
          ),
          { span: span.id, kind: "local", key, path: [] },
        );
      }
      for (const [i, out] of span.outputs.entries())
        line(
          out.op + " #" + (i + 1) + " · " + out.type + " · +" + duration(out.at),
          pool[out.value],
          out.op === "return" ? { span: span.id, kind: "return", path: [] } : null,
        );
      if (!span.outputs.length)
        panel.append(
          el(
            "p",
            "muted",
            !opts.has(span.generator ? "yields" : "returns")
              ? "产出采集未开启"
              : span.end == null
                ? "尚未返回"
                : span.state === "error"
                  ? "异常退出"
                  : span.state === "cancelled"
                    ? "已取消"
                    : span.generator
                      ? "未取得业务产出"
                      : "未取得返回值或不适用",
          ),
        );
    } else {
      if (span.hook) panel.append(tree("钩子", span.hook), tree("优先级", span.priority));
      if (span.args != null) panel.append(tree("调用参数", pool[span.args]));
      if (span.kind === "handler" && span.before != null) {
        const e = tree("event · AstrMessageEvent", pool[span.before]);
        e.open = false;
        panel.append(e);
      }
      for (const [i, out] of span.outputs.entries()) {
        panel.append(
          tree(
            out.op + " #" + (i + 1) + " · " + out.type + " · +" + duration(out.at),
            pool[out.value],
          ),
        );
      }
      if (!span.outputs.length)
        panel.append(
          el("p", "muted", doc.info.mode === "basic" ? "该事件仅记录耗时。" : "暂无输出。"),
        );
    }
  } else snapshots(doc, span, panel, redraw, comparison);
  comparison.showTracks = tab === "事件流";
  eventTracks(doc, comparison, comparison.showTracks);
  panel.scrollTop = position;
}
