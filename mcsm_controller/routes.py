from typing import Annotated
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.templating import Jinja2Templates

from mcsm_controller.auth import (
    clear_session_response,
    create_session_response,
    current_account,
    get_account_by_username,
    hash_password,
    is_initialized,
    require_admin,
    require_user,
    verify_password,
)
from mcsm_controller.automation import is_auto_restart_running, start_auto_restart_job
from mcsm_controller.database import get_db
from mcsm_controller.mcsm_client import McsmClient, McsmError
from mcsm_controller.models import Account, InstancePermission, McsmSettings
from mcsm_controller.status import status_label

router = APIRouter()
templates = Jinja2Templates(directory="mcsm_controller/templates")
templates.env.filters["status_label"] = status_label


def get_settings(db: Session) -> McsmSettings | None:
    return db.scalar(select(McsmSettings).order_by(McsmSettings.id.asc()))


def get_or_create_settings(db: Session) -> McsmSettings:
    settings = get_settings(db)
    if settings is None:
        settings = McsmSettings(base_url="", api_key="")
        db.add(settings)
        db.commit()
        db.refresh(settings)
    return settings


def wants_json(request: Request) -> bool:
    return "application/json" in request.headers.get("accept", "")


def flash_redirect(url: str, message: str, kind: str = "info") -> RedirectResponse:
    response = RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie("flash", f"{kind}:{quote(message)}", max_age=10, samesite="lax")
    return response


def consume_flash(request: Request) -> tuple[str, str] | None:
    flash = request.cookies.get("flash")
    if not flash or ":" not in flash:
        return None
    kind, message = flash.split(":", 1)
    return kind, unquote(message)


def render(request: Request, name: str, context: dict, status_code: int = 200) -> HTMLResponse:
    response = templates.TemplateResponse(
        request,
        name,
        {**context, "flash": consume_flash(request)},
        status_code=status_code,
    )
    if request.cookies.get("flash"):
        response.delete_cookie("flash")
    return response


@router.get("/", include_in_schema=False)
def index(db: Session = Depends(get_db)) -> RedirectResponse:
    if not is_initialized(db):
        return RedirectResponse("/setup")
    return RedirectResponse("/dashboard")


@router.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request, db: Session = Depends(get_db)) -> Response:
    if is_initialized(db):
        return RedirectResponse("/login")
    return render(request, "setup.html", {"title": "初始化管理员"})


@router.post("/setup")
def setup_submit(
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    db: Session = Depends(get_db),
) -> RedirectResponse:
    if is_initialized(db):
        return RedirectResponse("/login")
    username = username.strip()
    if not username or len(password) < 8:
        return flash_redirect("/setup", "用户名不能为空，密码至少 8 位", "error")
    account = Account(username=username, role="admin", password_hash=hash_password(password))
    db.add(account)
    db.commit()
    db.refresh(account)
    return create_session_response("/admin", account)


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, db: Session = Depends(get_db)) -> Response:
    if not is_initialized(db):
        return RedirectResponse("/setup")
    return render(request, "login.html", {"title": "登录"})


@router.post("/login")
def login_submit(
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    db: Session = Depends(get_db),
) -> RedirectResponse:
    account = get_account_by_username(db, username.strip())
    if account is None or not verify_password(password, account.password_hash):
        return flash_redirect("/login", "用户名或密码错误", "error")
    target = "/admin" if account.role == "admin" else "/dashboard"
    return create_session_response(target, account)


@router.get("/logout")
def logout() -> RedirectResponse:
    return clear_session_response()


@router.get("/admin", response_class=HTMLResponse)
def admin_page(
    request: Request,
    _: Account = Depends(require_admin),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    settings = get_settings(db)
    user = db.scalar(select(Account).where(Account.role == "user"))
    permissions = db.scalars(
        select(InstancePermission).order_by(
            InstancePermission.daemon_name.asc(),
            InstancePermission.instance_name.asc(),
        )
    ).all()
    return render(
        request,
        "admin.html",
        {
            "title": "管理员控制台",
            "settings": settings,
            "has_api_key": bool(settings and settings.api_key),
            "user": user,
            "permissions": permissions,
        },
    )


@router.post("/admin/settings")
def save_settings(
    base_url: Annotated[str, Form()],
    api_key: Annotated[str, Form()],
    _: Account = Depends(require_admin),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    normalized_url = base_url.strip().rstrip("/")
    key = api_key.strip()
    if not normalized_url.startswith(("http://", "https://")):
        return flash_redirect("/admin", "MCSM 地址必须以 http:// 或 https:// 开头", "error")
    if not key:
        return flash_redirect("/admin", "API Key 不能为空", "error")
    settings = get_or_create_settings(db)
    settings.base_url = normalized_url
    settings.api_key = key
    db.commit()
    return flash_redirect("/admin", "MCSM 配置已保存", "success")


@router.post("/admin/test-connection")
async def test_connection(
    _: Account = Depends(require_admin),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    try:
        await McsmClient(get_settings(db)).overview()
    except McsmError as exc:
        return flash_redirect("/admin", str(exc), "error")
    return flash_redirect("/admin", "MCSM 连接成功", "success")


@router.post("/admin/user")
def save_user(
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    _: Account = Depends(require_admin),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    username = username.strip()
    if not username:
        return flash_redirect("/admin", "普通用户用户名不能为空", "error")
    user = db.scalar(select(Account).where(Account.role == "user"))
    collision = db.scalar(
        select(Account).where(Account.username == username, Account.role != "user")
    )
    if collision is not None:
        return flash_redirect("/admin", "该用户名已被占用", "error")
    if user is None and len(password) < 8:
        return flash_redirect("/admin", "首次创建普通用户时密码至少 8 位", "error")
    if user is None:
        user = Account(username=username, role="user", password_hash=hash_password(password))
        db.add(user)
    else:
        user.username = username
        if password:
            if len(password) < 8:
                return flash_redirect("/admin", "新密码至少 8 位", "error")
            user.password_hash = hash_password(password)
    db.commit()
    return flash_redirect("/admin", "普通用户已保存", "success")


@router.post("/admin/sync")
async def sync_instances(
    _: Account = Depends(require_admin),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    try:
        instances = await McsmClient(get_settings(db)).list_instances()
    except McsmError as exc:
        return flash_redirect("/admin", str(exc), "error")

    existing = {
        (item.daemon_id, item.instance_uuid): item
        for item in db.scalars(select(InstancePermission)).all()
    }
    for instance in instances:
        key = (instance.daemon_id, instance.uuid)
        permission = existing.get(key)
        if permission is None:
            permission = InstancePermission(
                daemon_id=instance.daemon_id,
                instance_uuid=instance.uuid,
                can_start=False,
                can_stop=False,
                can_restart=False,
                can_kill=False,
                can_auto_restart=False,
            )
            db.add(permission)
        permission.instance_name = instance.name
        permission.daemon_name = instance.daemon_name
        permission.last_status = instance.status
    db.commit()
    return flash_redirect("/admin", f"已同步 {len(instances)} 个实例", "success")


@router.post("/admin/permissions/save")
async def save_permissions_submit(
    request: Request,
    _: Account = Depends(require_admin),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    form = await request.form()
    start_ids = set(form.getlist("can_start"))
    stop_ids = set(form.getlist("can_stop"))
    restart_ids = set(form.getlist("can_restart"))
    kill_ids = set(form.getlist("can_kill"))
    auto_restart_ids = set(form.getlist("can_auto_restart"))
    for permission in db.scalars(select(InstancePermission)).all():
        pid = str(permission.id)
        permission.can_start = pid in start_ids
        permission.can_stop = pid in stop_ids
        permission.can_restart = pid in restart_ids
        permission.can_kill = pid in kill_ids
        permission.can_auto_restart = pid in auto_restart_ids
    db.commit()
    return flash_redirect("/admin", "实例权限已保存", "success")


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(
    request: Request,
    account: Account = Depends(require_user),
    db: Session = Depends(get_db),
) -> Response:
    if account.role == "admin":
        return RedirectResponse("/admin")
    permissions = db.scalars(
        select(InstancePermission)
        .where(
            (InstancePermission.can_start == True)  # noqa: E712
            | (InstancePermission.can_stop == True)  # noqa: E712
            | (InstancePermission.can_restart == True)  # noqa: E712
            | (InstancePermission.can_kill == True)  # noqa: E712
            | (InstancePermission.can_auto_restart == True)  # noqa: E712
        )
        .order_by(InstancePermission.daemon_name.asc(), InstancePermission.instance_name.asc())
    ).all()
    return render(
        request,
        "dashboard.html",
        {"title": "实例控制台", "account": account, "permissions": permissions},
    )


@router.get("/api/instances")
async def api_instances(
    account: Account = Depends(require_user),
    db: Session = Depends(get_db),
) -> JSONResponse:
    if account.role != "user":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅普通用户可访问")
    permissions = db.scalars(
        select(InstancePermission).where(
            (InstancePermission.can_start == True)  # noqa: E712
            | (InstancePermission.can_stop == True)  # noqa: E712
            | (InstancePermission.can_restart == True)  # noqa: E712
            | (InstancePermission.can_kill == True)  # noqa: E712
            | (InstancePermission.can_auto_restart == True)  # noqa: E712
        )
    ).all()
    client = None
    rows = []
    for permission in permissions:
        detail = None
        error = None
        try:
            client = client or McsmClient(get_settings(db))
            detail = await client.instance_detail(permission.daemon_id, permission.instance_uuid)
            permission.last_status = detail.status
        except McsmError as exc:
            error = str(exc)
        rows.append(_permission_payload(permission, detail, error))
    db.commit()
    return JSONResponse({"instances": rows})


@router.post("/api/instances/{permission_id}/{action}")
async def api_operate_instance(
    permission_id: int,
    action: str,
    account: Account = Depends(require_user),
    db: Session = Depends(get_db),
) -> JSONResponse:
    if account.role != "user":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅普通用户可访问")
    permission = db.get(InstancePermission, permission_id)
    if permission is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="实例不存在")
    allowed = {
        "start": permission.can_start,
        "stop": permission.can_stop,
        "restart": permission.can_restart,
        "kill": permission.can_kill,
        "auto_restart": permission.can_auto_restart,
    }
    if action not in allowed:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="不支持的操作")
    if not allowed[action]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="没有此操作权限")
    if action == "auto_restart":
        started = start_auto_restart_job(permission.id)
        return JSONResponse(
            {
                "ok": True,
                "started": started,
                "message": "自动重启已开始" if started else "自动重启已在运行中",
                "instance": _permission_payload(permission, None, None),
            }
        )
    try:
        client = McsmClient(get_settings(db))
        await client.operate(permission.daemon_id, permission.instance_uuid, action)
        detail = await client.instance_detail(permission.daemon_id, permission.instance_uuid)
        permission.last_status = detail.status
        db.commit()
    except McsmError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=502)
    return JSONResponse({"ok": True, "instance": _permission_payload(permission, detail, None)})


def _permission_payload(
    permission: InstancePermission,
    detail,
    error: str | None,
) -> dict:
    return {
        "id": permission.id,
        "daemonId": permission.daemon_id,
        "daemonName": permission.daemon_name,
        "uuid": permission.instance_uuid,
        "name": detail.name if detail else permission.instance_name,
        "status": detail.status if detail else permission.last_status,
        "statusLabel": status_label(detail.status if detail else permission.last_status),
        "canStart": permission.can_start,
        "canStop": permission.can_stop,
        "canRestart": permission.can_restart,
        "canKill": permission.can_kill,
        "canAutoRestart": permission.can_auto_restart,
        "autoRestartRunning": is_auto_restart_running(permission.id),
        "error": error,
    }
