import asyncio
import logging
from collections.abc import Awaitable, Callable

from sqlalchemy import select

from mcsm_controller.database import SessionLocal
from mcsm_controller.mcsm_client import McsmClient, McsmError
from mcsm_controller.models import InstancePermission, McsmSettings
from mcsm_controller.status import STATUS_RUNNING, STATUS_STOPPED

logger = logging.getLogger(__name__)

SleepFunc = Callable[[float], Awaitable[None]]
ClientFactory = Callable[[McsmSettings | None], McsmClient]
StatusUpdater = Callable[[str], None]

_auto_restart_tasks: dict[int, asyncio.Task] = {}


def is_auto_restart_running(permission_id: int) -> bool:
    task = _auto_restart_tasks.get(permission_id)
    return bool(task and not task.done())


def start_auto_restart_job(permission_id: int) -> bool:
    if is_auto_restart_running(permission_id):
        return False
    task = asyncio.create_task(run_auto_restart(permission_id))
    _auto_restart_tasks[permission_id] = task
    task.add_done_callback(lambda _: _auto_restart_tasks.pop(permission_id, None))
    return True


async def run_auto_restart(
    permission_id: int,
    wait_seconds: float = 20.0,
    poll_interval: float = 2.0,
    client_factory: ClientFactory = McsmClient,
    sleep: SleepFunc = asyncio.sleep,
) -> None:
    with SessionLocal() as db:
        permission = db.get(InstancePermission, permission_id)
        settings = db.scalar(select(McsmSettings).order_by(McsmSettings.id.asc()))
        if permission is None:
            logger.warning("Auto restart permission %s no longer exists", permission_id)
            return

        client = client_factory(settings)
        daemon_id = permission.daemon_id
        instance_uuid = permission.instance_uuid

        try:
            await execute_auto_restart(
                client,
                daemon_id,
                instance_uuid,
                wait_seconds,
                poll_interval,
                sleep,
                lambda status: _update_permission_status(db, permission, status),
            )
        except McsmError:
            db.rollback()
            logger.exception("Auto restart failed for instance %s", instance_uuid)


async def execute_auto_restart(
    client: McsmClient,
    daemon_id: str,
    instance_uuid: str,
    wait_seconds: float = 20.0,
    poll_interval: float = 2.0,
    sleep: SleepFunc = asyncio.sleep,
    update_status: StatusUpdater | None = None,
) -> None:
    detail = await client.instance_detail(daemon_id, instance_uuid)
    _notify_status(update_status, detail.status)

    if detail.status == STATUS_STOPPED:
        await client.operate(daemon_id, instance_uuid, "start")
        detail = await client.instance_detail(daemon_id, instance_uuid)
        _notify_status(update_status, detail.status)
        return

    if detail.status == STATUS_RUNNING:
        await client.operate(daemon_id, instance_uuid, "stop")

    stopped = await _wait_until_stopped(
        client,
        daemon_id,
        instance_uuid,
        wait_seconds,
        poll_interval,
        sleep,
        update_status,
    )
    if not stopped:
        await client.operate(daemon_id, instance_uuid, "kill")

    await client.operate(daemon_id, instance_uuid, "start")
    detail = await client.instance_detail(daemon_id, instance_uuid)
    _notify_status(update_status, detail.status)


async def _wait_until_stopped(
    client: McsmClient,
    daemon_id: str,
    instance_uuid: str,
    wait_seconds: float,
    poll_interval: float,
    sleep: SleepFunc,
    update_status: StatusUpdater | None,
) -> bool:
    elapsed = 0.0
    while elapsed < wait_seconds:
        await sleep(min(poll_interval, wait_seconds - elapsed))
        elapsed += poll_interval
        detail = await client.instance_detail(daemon_id, instance_uuid)
        _notify_status(update_status, detail.status)
        if detail.status == STATUS_STOPPED:
            return True
    return False


def _notify_status(update_status: StatusUpdater | None, status: str) -> None:
    if update_status is not None:
        update_status(status)


def _update_permission_status(db, permission: InstancePermission, status: str) -> None:
    permission.last_status = status
    db.commit()
