"""AstrBot Dashboard entry point for the event inspector."""

import asyncio
import uuid
from pathlib import Path

from astrbot.api.star import Context, Star
from astrbot.api.util import get_astrbot_plugin_data_path
from astrbot.api.web import error_response, json_response, request

from .capture import PRESETS
from .hooks import Inspector
from .store import History

NAME = "astrbot_plugin_event_inspector"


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
            ("capture", "POST", self.capture),
            ("clear", "POST", self.clear),
        ]:
            self.context.register_web_api(
                f"/{NAME}/{route}", handler, [method], "Event inspector"
            )

    def _allowed(self):
        admin = self.context.get_config().get("dashboard", {}).get("username")
        return not self.closed and admin and request.username == admin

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
            if self.inspector.enabled and self.inspector.policy.monitor
            else None,
            "skipped": self.inspector.skipped + self.history.failures,
            "running": [trace.summary() for trace in self.inspector.running.values()],
        }
        if request.query.get("version") != version:
            response["events"] = list(self.history.index.values())
        return json_response(response, headers={"Cache-Control": "no-store"})

    async def detail(self, key):
        if not self._allowed():
            return error_response("仅限 WebUI 管理员访问", status_code=403)
        trace = next((t for t in self.inspector.running.values() if t.id == key), None)
        trace = trace or self.history.pending.get(key)
        result = (
            trace.export() if trace else await asyncio.to_thread(self.history.read, key)
        )
        if not result:
            return error_response("事件已过期或被清理", status_code=404)
        return json_response(result, headers={"Cache-Control": "no-store"})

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
            except ValueError:
                return error_response("请检查范围、局部变量和采集上限", status_code=400)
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
