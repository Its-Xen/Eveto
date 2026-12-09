import hashlib
from typing import Annotated, Any, Awaitable, Callable

import jwt
from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import get_credentials_exception, get_forbidden_exception
from app.core.settings import settings
from app.db.session import get_db
from app.models.api_key import ApiKey
from app.models.user import User, UserRole
from app.repositories.api_key import get_api_key_by_hash
from app.repositories.user import get_user_by_id
from app.services.feature_flag import FeatureFlagService

# This tells FastAPI how to extract the token from the request header.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")
# The tokenUrl is just for Swagger UI to know where the login endpoint is.


async def get_current_user(
    token: Annotated[str, Depends(oauth2_scheme)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    """Decodes the JWT and returns the current active user."""
    credentials_exception = get_credentials_exception()

    try:
        payload: dict[str, Any] = jwt.decode(
            token, settings.jwt.public_key, algorithms=[settings.jwt.algorithm]
        )
        user_id_str: str | None = payload.get("sub")
        token_type: str | None = payload.get("type")

        if user_id_str is None or token_type != "access":
            raise credentials_exception

    except jwt.PyJWTError:
        raise credentials_exception

    user = await get_user_by_id(db, int(user_id_str))
    if user is None:
        raise credentials_exception

    return user


def require_role(required_role: UserRole) -> Callable[..., Awaitable[User]]:
    """Dependency factory to enforce specific roles (e.g., Admin only)."""

    async def role_checker(
        current_user: Annotated[User, Depends(get_current_user)],
    ) -> User:
        if current_user.role != required_role:
            raise get_forbidden_exception(required_role.value)
        return current_user

    return role_checker


async def get_redis_client(request: Request) -> Redis:
    """FastApi dependency to inject the redis client."""
    redis_client = request.app.state.redis
    return redis_client  # type: ignore[no-any-return]


async def get_api_key_user(
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
    db: AsyncSession = Depends(get_db),
) -> ApiKey:
    """Dependency to authenticate partners via API Key."""
    if not x_api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing API Key"
        )

    # Hash the incoming key (SHA-256 if sufficient for API keys)
    key_hash = hashlib.sha256(x_api_key.encode()).hexdigest()

    api_key = await get_api_key_by_hash(db, key_hash)
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key"
        )

    return api_key


async def get_optional_api_key_user(
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
    db: AsyncSession = Depends(get_db),
) -> ApiKey | None:
    """Optional dependency. Returns None if no API key is provided."""
    if not x_api_key:
        return None
    key_hash = hashlib.sha256(x_api_key.encode()).hexdigest()
    return await get_api_key_by_hash(db, key_hash)


async def get_feature_flag_service(
    redis: Annotated[Redis, Depends(get_redis_client)],
) -> FeatureFlagService:
    """FastAPI dependency to inject the feature flag service."""
    return FeatureFlagService(redis)
