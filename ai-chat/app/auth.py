"""요청 사용자 식별 · 관리자 확인 · 의존성."""

from __future__ import annotations

from fastapi import Depends, HTTPException, Request

from app.config import get_settings
from app.graph.nodes import Deps


def current_user(request: Request) -> str:
    s = get_settings()
    header = "X-User-Id" if s.auth_mode == "header" else s.sso_user_header
    user = request.headers.get(header)
    if not user:
        raise HTTPException(401, f"사용자 식별 헤더({header})가 없습니다")
    return user[:100]


def is_admin(user: str) -> bool:
    return user in get_settings().admin_user_list


def admin_user(user: str = Depends(current_user)) -> str:
    if not is_admin(user):
        raise HTTPException(403, "관리자만 사용할 수 있습니다")
    return user


def deps_of(request: Request) -> Deps:
    return request.app.state.deps
