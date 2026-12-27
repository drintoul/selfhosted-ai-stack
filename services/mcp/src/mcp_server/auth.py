import hmac


def authenticate_bearer(authorization: str | None, expected_token: str) -> str | None:
    if authorization is None:
        return None
    parts = authorization.split(" ")
    if len(parts) != 2 or parts[0] != "Bearer" or not parts[1]:
        return None
    presented = parts[1]
    if not hmac.compare_digest(presented.encode("utf-8"), expected_token.encode("utf-8")):
        return None
    return presented
