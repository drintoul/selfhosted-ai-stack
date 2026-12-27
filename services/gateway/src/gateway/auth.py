import hmac

from fastapi import HTTPException


def unauthorized() -> HTTPException:
    return HTTPException(status_code=401, detail="unauthorized", headers={"WWW-Authenticate": "Bearer"})


def authenticate_bearer(authorization: str | None, expected_token: str) -> str:
    if authorization is None:
        raise unauthorized()
    parts = authorization.split(" ")
    if len(parts) != 2 or parts[0] != "Bearer" or not parts[1]:
        raise unauthorized()
    presented = parts[1]
    if not hmac.compare_digest(presented.encode("utf-8"), expected_token.encode("utf-8")):
        raise unauthorized()
    return presented
