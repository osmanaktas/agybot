from __future__ import annotations

import hmac
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Tuple

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import JWT_EXPIRE_HOURS, JWT_ISSUER, LINUX_USER, get_admin_password, get_jwt_secret

bearer_scheme = HTTPBearer(auto_error=False)


def verify_password(plain_password: str) -> bool:
    expected = get_admin_password()
    if not expected or not plain_password:
        return False
    return hmac.compare_digest(plain_password.encode("utf-8"), expected.encode("utf-8"))


def create_access_token(subject: str = LINUX_USER) -> Tuple[str, str]:
    now = datetime.now(timezone.utc)
    exp = now + timedelta(hours=JWT_EXPIRE_HOURS)
    payload = {
        "sub": subject,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "iss": JWT_ISSUER,
    }
    token = jwt.encode(payload, get_jwt_secret(), algorithm="HS256")
    return token, exp.isoformat()


def decode_token(token: str) -> Dict[str, Any]:
    try:
        return jwt.decode(
            token,
            get_jwt_secret(),
            algorithms=["HS256"],
            issuer=JWT_ISSUER,
        )
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Oturum süresi doldu, lütfen tekrar giriş yapın.",
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Geçersiz oturum belirteci.",
        ) from exc


def require_auth(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> Dict[str, Any]:
    if not credentials or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Kimlik doğrulama gerekli.",
        )
    return decode_token(credentials.credentials)
