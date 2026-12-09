from hmac import compare_digest
from time import time

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials
from jose import JWTError, jwt
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.auth_dependencies import bearer_scheme
from app.core.config import settings
from app.core.security import ALGORITHM, create_access_token
from app.db.session import get_db
from app.models.user import User


router = APIRouter()


class McpTokenResponse(BaseModel):
    access_token: str
    expires_in: int
    token_type: str = "bearer"


@router.post("/token-exchange", response_model=McpTokenResponse, include_in_schema=False)
def exchange_gateway_token(
    response: Response,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    x_sdlc_mcp_client_secret: str = Header(default=""),
    db: Session = Depends(get_db),
) -> McpTokenResponse:
    if not settings.mcp_client_secret:
        raise HTTPException(status_code=404, detail="Not found")
    if not credentials or not compare_digest(x_sdlc_mcp_client_secret.encode(), settings.mcp_client_secret.encode()):
        raise HTTPException(status_code=401, detail="Invalid MCP credentials")
    try:
        claims = jwt.decode(
            credentials.credentials,
            settings.mcp_external_jwt_secret,
            algorithms=[ALGORITHM],
            issuer=settings.mcp_external_jwt_issuer,
            audience=settings.mcp_external_jwt_audience,
            options={"require_exp": True, "require_iss": True, "require_aud": True},
        )
    except (JWTError, TypeError, ValueError, OverflowError) as error:
        raise HTTPException(status_code=401, detail="Invalid Gateway user token") from error

    work_id = claims.get("workid")
    expires_at = claims.get("exp")
    if (not isinstance(work_id, str) or not work_id or len(work_id) > 64 or work_id != work_id.strip()
            or type(expires_at) is not int or expires_at <= time()):
        raise HTTPException(status_code=401, detail="Invalid Gateway user token")
    user = db.query(User).filter(User.active_employee_no == work_id).one_or_none()
    if not user or user.active_employee_no != work_id:
        raise HTTPException(status_code=403, detail="Gateway user is not mapped to an active SDLC account")

    now = int(time())
    expires_in = min(300, expires_at - now)
    if expires_in <= 0:
        raise HTTPException(status_code=401, detail="Expired Gateway user token")
    response.headers["Cache-Control"] = "no-store"
    return McpTokenResponse(
        access_token=create_access_token(user.username, expires_at=now + expires_in),
        expires_in=expires_in,
    )
