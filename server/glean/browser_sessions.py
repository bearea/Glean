"""HttpOnly browser sessions, with opt-in top-level-site partitioning for embeds."""

from .account_auth import COOKIE

# A distinct host-only name keeps embedded sessions separate from the ordinary
# SameSite=Lax browser cookie. No session token is exposed to JavaScript.
EMBEDDED_COOKIE = "__Host-glean_embedded_session"


def cookie_name(scope):
    return EMBEDDED_COOKIE if EMBEDDED_COOKIE in scope.cookies else COOKIE


def set_session_cookie(response, token, max_age, *, secure=True, embedded=False):
    response.set_cookie(
        EMBEDDED_COOKIE if embedded else COOKIE,
        token,
        max_age=max_age,
        secure=True if embedded else secure,
        httponly=True,
        samesite="none" if embedded else "lax",
        path="/",
    )
    if embedded:
        # Python 3.12's SimpleCookie does not yet know the Partitioned attribute.
        # Starlette appends this Set-Cookie last; retain its normal escaping and
        # add CHIPS explicitly rather than weakening the default browser cookie.
        name, value = response.raw_headers[-1]
        response.raw_headers[-1] = (name, value + b"; Partitioned")


def clear_embedded_cookie(response):
    set_session_cookie(response, "", 0, embedded=True)


def clear_session_cookies(response, *, secure=True):
    response.delete_cookie(COOKIE, path="/", secure=secure, httponly=True, samesite="lax")
    clear_embedded_cookie(response)
