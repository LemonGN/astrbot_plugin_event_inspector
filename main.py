"""AstrBot Dashboard entry point for the event inspector."""

import asyncio
import uuid
from pathlib import Path

from astrbot.api.star import Context, Star
from astrbot.api.util import get_astrbot_plugin_data_path
from astrbot.api.web import error_response, json_response, request

from .capture import PRESETS, CaptureError
from .hooks import Inspector
from .store import History

NAME = "astrbot_plugin_event_inspector"


# Only display choices belong here. Never persist event filters or message data.
_VIEW_FLAGS = {
    "hidden",
    "listHidden",
    "showTasks",
    "showCosts",
    "excludeSnapshots",
    "helpers",
    "functions",
}
_VIEW_CHOICES = {
    "dock": ("bottom", "right"),
    "layout": ("execution", "logical", "tasks"),
    "level": ("business", "key", "all"),
    "sort": ("time", "duration"),
}


def _valid_preference(key, value):
    if key in _VIEW_FLAGS:
        return type(value) is bool
    if key in _VIEW_CHOICES:
        return value in _VIEW_CHOICES[key]
    if key in ("bottom", "right"):
        return type(value) in (int, float) and 0 <= value <= 1
    if key == "treeWidth":
        return value is None or type(value) is int and 1 <= value <= 65535
    return False


class EventInspector(Star):
    def __init__(self, context: Context):
        super().__init__(context)
        self.history = History(
            Path(get_astrbot_plugin_data_path()) / NAME / "events.sqlite3"
        )
        self.inspector = Inspector(context.get_event_queue(), self.history)
        self.lock = asyncio.Lock()
        self.generation = uuid.uuid4().hex
        self.closed = False

    async def initialize(self):
        await self.history.start()
        for route, method, handler in [
            ("state", "GET", self.state),
            ("event/<key>", "GET", self.detail),
            ("bookmark", "POST", self.bookmark),
            ("capture", "POST", self.capture),
            ("preferences", "POST", self.save_preferences),
            ("clear", "POST", self.clear),
        ]:
            self.context.register_web_api(
                f"/{NAME}/{route}", handler, [method], "Event inspector"
            )

    def _allowed(self):
        admin = self.context.get_config().get("dashboard", {}).get("username")
        return not self.closed and admin and request.username == admin

    async def save_preferences(self):
        if not self._allowed():
            return error_response("仅限 WebUI 管理员访问", status_code=403)
        patch = await request.json(default={})
        if (
            not isinstance(patch, dict)
            or not patch
            or not all(_valid_preference(k, v) for k, v in patch.items())
        ):
            return error_response("界面偏好设置无效", status_code=400)
        key = f"view:{request.username}"
        async with self.lock:
            if self.closed:
                return error_response("插件已卸载")
            saved = await self.get_kv_data(key, {})
            await self.put_kv_data(key, {**saved, **patch})
        return json_response({"saved": True})

    async def state(self):
        if not self._allowed():
            return error_response("仅限 WebUI 管理员访问", status_code=403)
        version = f"{self.generation}-{self.history.revision}"
        response = {
            "enabled": self.inspector.enabled,
            "mode": self.inspector.mode,
            "version": version,
            "config": self.inspector.policy.export(),
            "presets": {k: sorted(v) for k, v in PRESETS.items()},
            "monitorWarning": self.inspector.monitor.error
            if self.inspector.enabled
            else None,
            "skipped": self.inspector.skipped + self.history.failures,
            "running": [trace.summary() for trace in self.inspector.running.values()],
        }
        # The initial WebUI request restores the layout before drawing a trace.
        # Periodic polls must not reset controls in another open tab.
        if not request.query.get("version"):
            response["preferences"] = await self.get_kv_data(
                f"view:{request.username}", {}
            )
        if request.query.get("version") != version:
            response["events"] = list(self.history.index.values())
        return json_response(response, headers={"Cache-Control": "no-store"})

    def _live(self, key):
        trace = next((t for t in self.inspector.running.values() if t.id == key), None)
        return trace or self.history.pending.get(key)

    async def detail(self, key):
        if not self._allowed():
            return error_response("仅限 WebUI 管理员访问", status_code=403)
        marks = await asyncio.to_thread(self.history.bookmarks, key)
        trace = self._live(key)
        result = (
            trace.export(packed=True)
            if trace
            else await asyncio.to_thread(self.history.read, key, True)
        )
        if not result:
            return error_response("事件已过期或被清理", status_code=404)
        result["bookmarks"] = marks
        return json_response(result, headers={"Cache-Control": "no-store"})

    async def bookmark(self):
        if not self._allowed():
            return error_response("仅限 WebUI 管理员访问", status_code=403)
        body = await request.json(default={})
        if not isinstance(body, dict):
            return error_response("无效的标记", status_code=400)
        key, index, edge = body.get("event"), body.get("span"), body.get("edge")
        action, name = body.get("action"), body.get("name")
        if (
            not isinstance(key, str)
            or type(index) is not int
            or index < 0
            or edge not in ("start", "end")
            or action not in ("save", "delete")
            or (
                action == "save"
                and (not isinstance(name, str) or not 1 <= len(name.strip()) <= 256)
            )
        ):
            return error_response("请检查标记位置和名称", status_code=400)
        async with self.lock:
            if self.closed:
                return error_response("插件已卸载")
            trace = self._live(key)
            if trace:
                spans = trace.spans
            else:
                doc = await asyncio.to_thread(self.history.read, key, True)
                if not doc:
                    return error_response("事件已过期或被清理", status_code=404)
                spans = doc["spans"]
            if index >= len(spans) or spans[index].get(edge) is None:
                return error_response("调用边界尚不可用", status_code=400)
            span = spans[index]
            sample = span.get("in" if edge == "start" else "out") or {}
            change = (
                index,
                edge,
                span[edge],
                sample.get("seq"),
                name.strip() if action == "save" else None,
            )
            marks = await asyncio.to_thread(
                self.history.bookmarks, key, change, bool(trace)
            )
            if marks is None:
                return error_response("事件已过期或被清理", status_code=404)
            return json_response({"bookmarks": marks})

    async def capture(self):
        if not self._allowed():
            return error_response("仅限 WebUI 管理员访问", status_code=403)
        body = await request.json(default={})
        if (
            not isinstance(body, dict)
            or not isinstance(body.get("enabled"), bool)
            or body.get("mode") not in (*PRESETS, "custom")
        ):
            return error_response("追踪配置无效")
        async with self.lock:
            if self.closed:
                return error_response("插件已卸载")
            try:
                self.inspector.configure(
                    body["enabled"], body["mode"], body.get("config")
                )
            except CaptureError as exc:
                return error_response(str(exc), status_code=400)
        return await self.state()

    async def clear(self):
        if not self._allowed():
            return error_response("仅限 WebUI 管理员访问", status_code=403)
        if await request.json(default={}) != {"confirm": True}:
            return error_response("请确认清空历史")
        async with self.lock:
            self.inspector.close(discard=True)
            await self.history.clear()
            self.inspector.skipped = 0
        return await self.state()

    async def terminate(self):
        async with self.lock:
            self.closed = True
            self.inspector.close()
            apis = self.context.registered_web_apis
            apis[:] = [
                api for api in apis if getattr(api[1], "__self__", None) is not self
            ]
            await self.history.close()
