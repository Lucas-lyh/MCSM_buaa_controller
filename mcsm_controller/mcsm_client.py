from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

from mcsm_controller.models import McsmSettings
from mcsm_controller.status import normalize_status


class McsmError(RuntimeError):
    pass


@dataclass(frozen=True)
class McsmInstance:
    daemon_id: str
    daemon_name: str
    uuid: str
    name: str
    status: str
    raw: dict


class McsmClient:
    def __init__(self, settings: McsmSettings | None):
        if settings is None or not settings.base_url or not settings.api_key:
            raise McsmError("尚未配置 MCSM 面板地址和 API Key")
        self.base_url = settings.base_url.rstrip("/") + "/"
        self.api_key = settings.api_key

    async def get(self, path: str, params: dict | None = None) -> dict:
        merged_params = {"apikey": self.api_key}
        if params:
            merged_params.update(params)
        headers = {
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/json; charset=utf-8",
        }
        url = urljoin(self.base_url, path.lstrip("/"))
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                response = await client.get(url, params=merged_params, headers=headers)
                response.raise_for_status()
        except httpx.ConnectError as exc:
            raise McsmError("无法连接到 MCSM 面板") from exc
        except httpx.TimeoutException as exc:
            raise McsmError("连接 MCSM 面板超时") from exc
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 403:
                raise McsmError("MCSM API Key 无效或权限不足") from exc
            raise McsmError(f"MCSM HTTP 错误：{exc.response.status_code}") from exc
        except httpx.HTTPError as exc:
            raise McsmError("请求 MCSM 面板失败") from exc

        try:
            payload = response.json()
        except ValueError as exc:
            raise McsmError("MCSM 返回了无法解析的响应") from exc

        if payload.get("status") != 200:
            message = payload.get("message") or payload.get("msg") or payload.get("data")
            raise McsmError(f"MCSM 返回错误：{message or payload.get('status')}")
        return payload

    async def overview(self) -> dict:
        return (await self.get("/api/overview")).get("data") or {}

    async def list_instances(self) -> list[McsmInstance]:
        overview = await self.overview()
        daemons = overview.get("remote") or []
        instances: list[McsmInstance] = []
        for daemon in daemons:
            daemon_id = daemon.get("uuid")
            if not daemon_id:
                continue
            daemon_name = daemon.get("remarks") or daemon.get("ip") or daemon_id
            page = await self.get(
                "/api/service/remote_service_instances",
                {
                    "daemonId": daemon_id,
                    "page": 1,
                    "page_size": 100,
                    "instance_name": "",
                    "status": "",
                },
            )
            for item in ((page.get("data") or {}).get("data") or []):
                uuid = item.get("instanceUuid") or item.get("uuid")
                if not uuid:
                    continue
                instances.append(
                    McsmInstance(
                        daemon_id=daemon_id,
                        daemon_name=daemon_name,
                        uuid=uuid,
                        name=_instance_name(item),
                        status=_instance_status(item),
                        raw=item,
                    )
                )
        return instances

    async def instance_detail(self, daemon_id: str, instance_uuid: str) -> McsmInstance:
        payload = await self.get(
            "/api/instance",
            {"daemonId": daemon_id, "uuid": instance_uuid},
        )
        item = payload.get("data") or {}
        return McsmInstance(
            daemon_id=daemon_id,
            daemon_name="",
            uuid=item.get("instanceUuid") or item.get("uuid") or instance_uuid,
            name=_instance_name(item),
            status=_instance_status(item),
            raw=item,
        )

    async def operate(self, daemon_id: str, instance_uuid: str, action: str) -> dict:
        endpoints = {
            "start": "/api/protected_instance/open",
            "stop": "/api/protected_instance/stop",
            "restart": "/api/protected_instance/restart",
            "kill": "/api/protected_instance/kill",
        }
        if action not in endpoints:
            raise McsmError("不支持的实例操作")
        return await self.get(
            endpoints[action],
            {"daemonId": daemon_id, "uuid": instance_uuid},
        )


def _instance_name(item: dict) -> str:
    config = item.get("config") or {}
    return (
        item.get("nickname")
        or item.get("name")
        or config.get("nickname")
        or config.get("name")
        or item.get("instanceUuid")
        or item.get("uuid")
        or "未命名实例"
    )


def _instance_status(item: dict) -> str:
    status = item.get("status")
    if status is None:
        status = item.get("state")
    if status is None:
        status = (item.get("info") or {}).get("currentStatus")
    return normalize_status(status)
