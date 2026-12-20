# AstrBot 事件追踪插件

这个插件让开发者查看 AstrBot 内部的消息处理过程、定位和排查问题，也帮助初学者理解 AstrBot 的运行机制。

![AstrBot 事件追踪插件界面，包含事件列表、执行树、瀑布图和字段对比](docs/images/preview.png)

*效果预览使用模拟追踪数据。*

在 AstrBot WebUI 中选中一条消息，就能沿着执行树查看它经过了哪些函数、哪些插件改了消息、模型用了几轮工具，以及回复最终从哪里发出。所有任务共用一条时间轴，页面沿用 AstrBot 的 WebUI 端口。

本文对应插件 **v1.1.0**、记录格式 **`schema = 2`**，以 AstrBot **4.30.3** 的原生 Agent 为例。

> **读图时先看缩进，再看横条，最后看箭头。** 缩进表示调用的归属，横条表示时间，箭头表示触发或传递关系。遇到三次 `RespondStage.process`，先检查每次进入时有没有结果，再找实际的发送调用。

## 第一次使用

1. 以管理员身份打开 AstrBot WebUI，在插件页面进入「事件追踪」。选择采集模式，点击「开始追踪」。
2. 复现一次要排查的行为，点击「停止追踪」。已经开始的事件会继续记录到结束。重新加载插件后追踪默认关闭。
3. 按用户 ID、群组 ID 或平台筛选，也可以搜索消息、插件名、Handler 名或钩子名。点击一条记录，默认打开「执行树」。
4. 点击函数名，选中该行并展开或折叠子节点。点击叶子名称、耗时或时间条可以查看详情，保持树的展开状态。小三角仍可单独切换展开状态。

| 采集模式 | 适合回答的问题 |
| --- | --- |
| 仅耗时 | 哪些函数运行过，在哪里暂停，哪个任务耗时最长？ |
| 耗时 + 字段 | 哪个 Handler 改了事件或参数，它返回或产出了什么？ |
| 完整追踪 · 含上下文 | 在前述信息之外，每轮 Agent 执行后，模型上下文增删了哪些消息？ |

切换采集模式只影响新事件。切换视图、显示辅助函数和折叠节点都只改变当前记录的展示。

### 操作瀑布图

| 操作 | 效果 |
| --- | --- |
| 左侧调用树上滚动滚轮 | 调用树和瀑布图同步上下滚动，保持缩放比例和横向位置 |
| 右侧瀑布图或标尺上滚动滚轮 | 以鼠标指向的时间为中心横向缩放。向上放大，向下缩小 |
| Ctrl + 滚轮 | 在调用树和瀑布图内均不执行任何操作，同时阻止浏览器缩放页面 |
| Shift + 滚轮 | 向上看更早的时间，向下看更晚的时间，保持缩放比例 |
| 按住中键拖动 | 任意方向平移视图，保持缩放比例 |
| 双击时间条 / 点击缩放百分比 | 放大到该次调用 / 恢复完整时间轴 |
| 单击时间条 | 选中这一行，将蓝色竖线定位到本次调用的开始，保留已有基准 |
| 单击标尺、时间轴空白处或左键拖动竖线 | 将竖线移到最近的可见起止点。单击某行的时间区域也会选中该行，拖动不会改变选中行 |
| ← / → | 前往当前窗口中上一个或下一个可吸附的时间点。相同时间只停一次，在边界处停止 |

标尺左侧的 `+… ms` 表示竖线距事件开始的时间。拖动和按方向键时，只吸附到当前窗口中可见的整条调用的起点或终点。折叠行、被折叠的子节点、隐藏的辅助函数，以及时间条内部的等待或暂停分界都不参与吸附。直接单击折叠行的时间条仍可查看该行的开始。放大详情面板后，方向键沿用放大前的可见起止点。编辑搜索框或操作下拉框时，方向键保留原有功能。

缩放和平移保留已选时间。若折叠或切换视图使原来的起止点消失，竖线会吸附到最近的可见起止点。没有可用起止点时竖线暂时隐藏，展开后或再次点击可见时间条即可重新定位。切换消息会回到新事件的起点。

### 用基准定位 Event 字段变化

1. 打开带有字段快照的记录，单击想从哪里开始排查的时间条，再点「设为基准」。例如，单击某个 Handler 的时间条后设为基准，就能固定它进入时的 `AstrMessageEvent`。
2. 打开「对象树」，左列显示固定的基准，右列跟随蓝色竖线。用 ← / → 逐个查看时间点，或单击另一条时间条直接跳转。列标题标明具体调用、开始或结束及相对时间。若多个调用共享时间戳，单击时间条会明确选用那一行的开始快照。
3. **绿色表示新增，黄色表示改动，红色表示删除。** 两列按字段名和数组下标对齐，展开或折叠任一侧会同步另一侧。字段缺失用 `—` 表示，区别于 `null`。含有变化的父字段会高亮，统计时不重复计数。
4. 再点「设为基准」即可替换基准，点击基准时间旁的 × 清除。换一条消息会自动清除基准。没有设置时，「对象树」只在右侧显示当前快照。

已设基准时，「字段变化」只列出相对基准的变化，「JSON」展示这两份快照。清除基准后，这两个标签页恢复所选节点的开始、结束和暂停快照选择。仅记录耗时、快照缺失或尚未采集结束快照时，无法用该时间点设置基准。

## 一棵树表示什么

**一条记录对应一个 `AstrMessageEvent`。** 根节点是整个事件的时间范围。起点是事件总线从队列取出消息，通常终点是 `PipelineScheduler.execute` 退出。消息到达队列之前和排队等待的时间都在范围之外。分发所用的配置、路由完成和进入 Pipeline 的时间可以在根节点的「概览」中查看。

根节点下，每一行代表**某个被追踪函数的一次调用**。方法通常使用 `类名.方法名`，独立函数使用函数名。同一函数调用两次就有两行。插件只监测选定的框架入口、Handler 和发送方法，未单独监测的内部调用会计入上层函数的执行时间。

| 图中标记 | 含义 |
| --- | --- |
| `#2` | 这条记录中，同名可见函数按记录顺序出现的第 2 次调用 |
| `Y2` | 本次调度来自上游某个函数的第 2 次 `yield`，在「概览 → 上游暂停」查看来源 |
| `T2` | 这条事件中观测到的第 2 个异步任务，编号在每条记录内独立分配 |
| `Hook` | 框架在特定时机调用的插件回调，详情中有钩子类型和优先级 |
| 空 | 进入装饰或响应阶段时，`event.get_result()` 没有可用结果 |
| ↗ | 有关联调用。点开后可沿来源或去向跳转，定位另一端的函数和时间 |

这几种编号各自独立。例如 `RespondStage.process #4` 旁边的 `Y1`，表示该函数在整条记录中第 4 次运行，这次由某个上游函数的第 1 次暂停引出。

## 构建执行树的规则

### 1. 跟踪一次调用的完整生命周期

协程在首次被驱动时开始计时，异步生成器在第一次请求下一项时开始计时。仅仅创建协程或生成器对象还不会产生执行节点。正常返回、迭代耗尽、异常、取消或关闭都会结束本次观测。

同一个任务里，通常把新调用挂在当前执行的、已被追踪的函数下面。父函数等待子函数时仍然存活。子函数返回后，父函数再调用的下一个函数与前一个函数同级。兄弟节点按开始时间排列，时间相同则按节点 ID 排列。

### 2. 生成器暂停时保留逻辑层级

`yield` 把值和控制权交还给上层，生成器还可以恢复执行。AstrBot 会利用这个间隙处理后续阶段。执行树保留这条暂停路径，以便看出下游处理属于哪一次输出。

以插件产出一条回复为例。控制权依次经过 Handler、`call_handler`、`StarRequestSubStage.process`、`ProcessStage.process`，回到调度器。调度器递归运行剩余阶段。插件在这次递归开始时沿同一任务的暂停关系往下找，把递归调用挂到最深的暂停节点。框架接到 `ProviderRequest` 并进入 `AgentRequestSubStage.process` 时，也使用这条规则。

因此树中的父节点有时表示**谁暂停并引出了这段处理**。真正调用下一阶段的 Python 函数仍然是调度器。生成器恢复时，插件移除对应的暂停关系，下一次输出会建立新的关系。

### 3. 分开记录执行归属与触发来源

- **执行树**使用记录里的 `parent`。已经返回的 Handler 不能再接纳之后才开始的调用。
- **触发关系**会将同一任务内已关联的 Agent 请求归到产生该请求的 Handler 下，方便追查业务来源。切换视图不会延长 Handler 的时间条。
- **跨任务关联**通过箭头连接。新任务中最外层的被追踪调用直接挂在事件根节点下。即使两个任务的时间完全重叠，也不能仅凭时间推断父子关系。

### 4. 隐藏框架辅助函数

「显示框架辅助函数」默认关闭。开启后可以看到 `PipelineScheduler._process_stages`、`call_handler`、`call_event_hook`、`execute_native_loop`、`present_turn` 等负责调度、分发或转交输出的函数。

例如，发送后的钩子可能有以下调用层级。

```text
显示辅助函数                         隐藏辅助函数

RespondStage.process                 RespondStage.process
└── call_event_hook                  ├── PluginA.after_sent
    ├── PluginA.after_sent           └── PluginB.after_sent
    └── PluginB.after_sent
```

`call_event_hook` 负责分发，下面的两个插件方法是实际执行的回调。有些钩子有不同路径，例如 `ResultDecorateStage.process` 会直接调用装饰结果的 Handler。

隐藏辅助函数后，其子节点提升到最近的可见祖先，其自身执行区间并入该祖先的展示行。「概览」分别列出原始的「自身执行」和合并后的「本行执行」。若详情中的执行父节点与左侧缩进不同，可打开辅助函数开关核对。

## 如何读时间条

横轴从事件出队时的零点开始。每行的总耗时是结束时间减去开始时间，包含等待和暂停。正在进行的调用暂时画到本次刷新的时间点。

| 图案 | 读法 |
| --- | --- |
| 实心 | 这个任务正在执行当前被追踪函数的代码，或它未单独追踪的内部代码 |
| 横向虚线 | 子调用覆盖了这段时间，展开下一级可查看具体调用 |
| 斜纹 | 函数已 `yield`，正在等上层请求下一项。若前后都有快照，点击斜纹可对比字段 |
| 点线 | 协程已把控制权交还给事件循环，可能在等网络、锁、定时器或其他任务 |

**折叠后，实心区域取本行及全部后代执行区间的并集。** 重叠的区间只算一次，整个子树都没在执行的空隙保留。折叠事件根节点时，会合并所有任务。只折叠 Pipeline 时，独立 Agent 任务仍在自己的分支里。

下例每格代表 1 ms。A 等待 B，B 在第 3 ms 暂停，期间先后执行 C 和 D。C 中途异步等待了 2 ms。

```text
时间刻度       012345678901
A              ##--------##
└── B            #//////#
    ├── C         #..#
    └── D             ##

折叠 B           ##  ####
折叠 A         ####  ######
```

图中 `#` 表示执行，`-` 表示子调用，`/` 表示暂停，`.` 表示异步等待。A 的总耗时为 12 ms，自身执行 4 ms，折叠后的子树执行并集为 10 ms。B 的暂停区间已经覆盖 C 和 D，直接把暂停耗时与子调用耗时相加会重复计算。

这些时间反映插件观测到的控制权切换，不能当作精确的 CPU 用量。采集字段会增加开销。插件在保存事件字段快照期间暂停实心区间计时，根节点的「字段快照开销」可帮助判断影响。

## 典型例子

以下示例默认使用「执行树」，隐藏辅助函数并省略无关分支。节点名称和次数会随安装的插件、平台和 Agent 配置变化。

### 为什么只收到一条回复，却有三组装饰和发送？

`PipelineScheduler._process_stages` 会顺序遍历各阶段。每当 `ProcessStage.process` 产出一次值，调度器就递归处理一次后续阶段。生成器耗尽后，若事件仍允许传播，外层循环还会继续遍历剩余阶段。

下面是一条实际记录按新版规则还原的简图。时间相对事件出队，已省略消息内容和身份信息。

```text
PipelineScheduler.execute
├── ProcessStage.process                           9.833 ～ 1300.686 ms
│   ├── StarRequestSubStage.process
│   │   ├── Main.handle_empty_mention
│   │   ├── ResultDecorateStage.process #1         空
│   │   └── RespondStage.process #1                空
│   └── AgentRequestSubStage.process
│       └── InternalAgentSubStage.process
│           ├── ResultDecorateStage.process #2
│           └── RespondStage.process #2            发送回复
├── ResultDecorateStage.process #3                 空
└── RespondStage.process #3                        空
```

| 哪一组 | 两个阶段从开始到结束 | 为什么出现在这里 |
| --- | --- | --- |
| 第 1 组 | 12.579 ～ 13.398 ms | 落在 Process 的第一次暂停内。内置 Handler 已退出且没有产出值，`call_handler` 补了一次空 `yield` |
| 第 2 组 | 818.660 ～ 1262.047 ms | 落在 Process 的第二次暂停内。内部 Agent 交出模型回复，响应阶段的 `_has_send_oper` 从 `false` 变为 `true` |
| 第 3 组 | 1313.343 ～ 1328.927 ms | Process 已于 1300.686 ms 结束。外层循环继续运行，此时结果已经清空 |

**本例只有第 3 组与 Process 同级。** 验证发送次数时，可以展开 `RespondStage.process` 找平台的 `send` 或 `send_streaming`，再结合 `_result`、`_has_send_oper` 和异常信息。一个响应阶段也可能分段发送多次，调用次数本身无法证明平台已送达。

> 旧版记录可能把三组都存成 Pipeline 的直接子节点。页面会提示「旧记录」，沿用原父节点并推算执行区间。上图展示的是根据暂停时间还原的归属。需要完整的任务和暂停关系时，请用新版重新采集。

### 一个 Handler 连续产出两条消息

假设 `MyPlugin.hello` 连续两次执行 `yield event.plain_result(...)`，两条均正常处理，期间没有停止传播或追加 Agent 请求。

```text
PipelineScheduler.execute
├── ProcessStage.process
│   └── StarRequestSubStage.process
│       └── MyPlugin.hello
│           ├── ResultDecorateStage.process   Y1
│           ├── RespondStage.process          Y1
│           ├── ResultDecorateStage.process   Y2
│           └── RespondStage.process          Y2
├── ResultDecorateStage.process              空
└── RespondStage.process                     空
```

每次装饰完成后才进入对应的发送阶段，因此这四个节点同级。Handler 只有一行，中间有两段暂停。若插件改用两次 `await event.send(...)` 直接发送，则两个平台发送调用会直接出现在 Handler 下。框架随后仍可能执行空的装饰和响应阶段。

### Handler 用不同方式请求模型

| 插件行为 | 执行树中的位置 | 判断依据 |
| --- | --- | --- |
| `return event.request_llm(...)` | Handler 与 Agent 请求同级，位于 `StarRequestSubStage.process` 下 | Handler 已返回，仍存活的 `call_handler` 转交请求 |
| `yield event.request_llm(...)` | `AgentRequestSubStage.process` 展开在 Handler 下 | Handler 暂停，等待请求处理后恢复 |
| `await self.context.tool_loop_agent(...)` | Handler → `Context.tool_loop_agent` → `ToolLoopAgentRunner.step_until_done` | 插件直接驱动 Runner，取得模型返回值 |
| 插件处理结束后由框架发起默认请求 | `StarRequestSubStage.process` 与 `AgentRequestSubStage.process` 同级 | `ProcessStage.process` 根据发送状态、唤醒条件和配置决定是否继续 |

检查前两种情况时，先看 Handler 的「参数与返回值」中记录的是 `return` 还是 `yield`。两者都可以通过请求关联箭头找到对应 Agent。默认分支的判断可在 `ProcessStage.process` 的「概览」里查看退出时的分支条件。

### 为什么 Runner 单独占一条分支？

原生 Agent 的 `AgentSession.run_turn` 调度一次会话执行，返回 `AgentTurn` 供 Pipeline 消费输出。Runner 在另一个任务里生成事件。每轮 `step` 还可以启动独立的生产任务。下面是一次两轮对话的简图。

```text
AstrMessageEvent
├── T1  PipelineScheduler.execute
│       └── … → InternalAgentSubStage.process
│           ├── AgentSession.run_turn
│           ├── ResultDecorateStage.process
│           └── RespondStage.process
├── T2  NativeAgentSession.execute_turn
│       ├── MainAgentSession._prepare_turn
│       ├── ToolLoopAgentRunner.step_until_done
│       │   ├── ToolLoopAgentRunner.step    第 1 轮
│       │   └── ToolLoopAgentRunner.step    第 2 轮
│       └── NativeAgentSession._finish_turn
├── T3  ToolLoopAgentRunner._native_step    第 1 轮的生产任务
└── T4  ToolLoopAgentRunner._native_step    第 2 轮的生产任务
```

沿任务箭头可从 T1 的 `run_turn` 找到 T2，沿输出箭头可从模型的 `MessageCompleted` 或 `TextDelta` 找到消费输出的响应阶段。流式发送时，`RespondStage.process` 可能先启动，再等待首个片段。箭头落在时间条中间是正常的。

选中 Runner 的「Messages」可以对比初始、每轮结束及最终的消息列表。选中某一轮的「模型与工具」可以查看该轮的请求、工具调用、结果和耗时。

## 插件如何采集和保存这些信息

| 入口 | 主要职责 |
| --- | --- |
| [main.py](main.py) 与 [metadata.yaml](metadata.yaml) | 注册 WebUI 插件页和管理员接口，控制开始、停止、查询和清空 |
| [hooks.py](hooks.py) | 开启时临时包装出队、调度、Stage、Handler、Agent、Runner 和平台发送入口。用 `ContextVar` 传递当前事件和调用编号，停止且在途事件结束后恢复原方法 |
| [execution.py](execution.py) | 用 `asyncio.current_task()` 区分任务。`attach` 确定归属，`switch` 切换执行区间，`drive` 观察协程交还事件循环和恢复的时刻 |
| [trace.py](trace.py) 与 [snapshots.py](snapshots.py) | 使用单调时钟记录相对微秒，保存事件字段、参数、输出和上下文快照。相同内容在一条事件中只保存一份 |
| [store.py](store.py) | 异步压缩并写入插件数据目录的 `events.sqlite3`，按时间淘汰旧记录 |
| [timeline.js](views/inspector/timeline.js)、[app.js](views/inspector/app.js) 与 [navigation.js](views/inspector/navigation.js) | 构建可见树、合并时间区间、绘制关联线，处理时间定位和缩放 |
| [details.js](views/inspector/details.js) 与 [comparison.js](views/inspector/comparison.js) | 按调用和起止点读取事件快照，展示基准对比、字段差异和逐轮上下文 |

需要读原始数据时，从 `info` 看事件摘要，按 `spans[id]` 找节点，沿 `parent` 向上查执行归属。`active`、`waits` 和 `pauses` 分别保存执行、异步等待和生成器暂停区间。`before`、`after` 等字段是快照池 `pool` 的下标。`links` 单独保存任务创建、请求触发和输出传递关系。

### 数据边界与隐私

- 「仅耗时」仍保留消息摘要、用户及群组标识等检索信息。字段快照会过滤部分敏感项，但消息正文、提示词和工具参数仍可能含有隐私内容。分享前请检查。
- 历史记录最多保留 500 条，压缩后的记录内容合计上限为 64 MiB。单事件最多 600 个节点，快照池预算为 1,500,000 字节，每个上下文时间点最多保留最近 512 条消息。看到「记录已截断」时，缺失的信息可能已达到采集上限。
- 「停止追踪」保留历史。「清空」会停止追踪，丢弃正在采集的记录并删除已保存的历史。

### 验证实现

在插件根目录运行 `bash tests/run.sh`，脚本默认使用本机 `astrbot_2` 的镜像启动隔离容器，禁用网络，用模拟模型、工具和消息平台验证真实调度过程。测试场景见 [测试插件](tests/probe/main.py)，父子关系、暂停区间和跨任务关联的断言见 [native_checks.py](tests/native_checks.py)。

使用支持 ES 模块自动识别的新版 Node.js 运行 `node tests/timeline.test.mjs`，可单独检查折叠并集、辅助函数显隐、任务隔离和旧版时间推算。

在已安装 Playwright 和 Chromium 的 Python 环境运行 `python3 tests/navigation.py`，可检查滚轮、拖动、行选择、折叠、竖线吸附、键盘定位和基准快照对比。测试直接加载本地页面和模拟事件，无需启动 AstrBot 或额外的网页服务。
