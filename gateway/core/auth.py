import hashlib
from dataclasses import dataclass
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

bearer_scheme = HTTPBearer(auto_error=False)

@dataclass(frozen=True)
class AuthenticatedKey:
    id: int
    owner_name: str
    rate_limit_rpm: str

async def verify_api_key(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> AuthenticatedKey:
    if(
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not credentials.credentials
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    key_hash = hashlib.sha256(credentials.credentials.encode("utf-8")).hexdigest()

    async with request.app.state.db_pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, owner_name, rate_limit_rpm, is_active
            FROM api_keys
            WHERE key_hash = $1
            """,
            key_hash,
        )
    
    if row is None or not row["is_active"]:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or revoked API key",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return AuthenticatedKey(
        id=row["id"],
        owner_name=row["owner_name"],
        rate_limit_rpm=row["rate_limit_rpm"],
    )