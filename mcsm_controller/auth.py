from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.orm import Session

from mcsm_controller.database import get_db
from mcsm_controller.models import Account

SESSION_COOKIE = "mcsm_controller_session"
password_hash = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    return password_hash.verify(password, hashed)


def get_account_by_username(db: Session, username: str) -> Account | None:
    return db.scalar(select(Account).where(Account.username == username))


def is_initialized(db: Session) -> bool:
    return db.scalar(select(Account).where(Account.role == "admin")) is not None


def create_session_response(url: str, account: Account) -> RedirectResponse:
    response = RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(
        SESSION_COOKIE,
        str(account.id),
        httponly=True,
        samesite="lax",
        max_age=60 * 60 * 24 * 14,
    )
    return response


def clear_session_response(url: str = "/login") -> RedirectResponse:
    response = RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)
    response.delete_cookie(SESSION_COOKIE)
    return response


def current_account(
    request: Request,
    session_id: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
    db: Session = Depends(get_db),
) -> Account:
    if not is_initialized(db) and request.url.path != "/setup":
        raise HTTPException(status_code=status.HTTP_307_TEMPORARY_REDIRECT, headers={"Location": "/setup"})
    if not session_id or not session_id.isdigit():
        raise HTTPException(status_code=status.HTTP_307_TEMPORARY_REDIRECT, headers={"Location": "/login"})
    account = db.get(Account, int(session_id))
    if account is None:
        raise HTTPException(status_code=status.HTTP_307_TEMPORARY_REDIRECT, headers={"Location": "/login"})
    return account


def require_admin(account: Account = Depends(current_account)) -> Account:
    if account.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="需要管理员权限")
    return account


def require_user(account: Account = Depends(current_account)) -> Account:
    if account.role not in {"admin", "user"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="需要登录")
    return account
