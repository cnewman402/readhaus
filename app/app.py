"""Readhaus - your household's library, at home.

A friendly front end for a self-hosted book stack. Readers discover, search, follow authors,
get books and send them to their e-readers. Bindery (with your own Prowlarr indexers and
download client) does the grabbing; Hardcover provides book information.

Ships no content and no download sources: you connect your own.
"""
import asyncio, base64, json, re, tempfile, datetime as dt, hashlib, hmac, mimetypes, os, secrets, smtplib, sqlite3, ssl, time
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import urlencode

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

VERSION = "0.4.0"
DATA = Path(os.environ.get("DATA_DIR", "/data"))
DATA.mkdir(parents=True, exist_ok=True)
HARDCOVER_TOKEN_URL = "https://hardcover.app/account/api"

# ---------------------------------------------------------------- settings
# Every setting can come from the admin page (stored in /data/readhaus.db) or from an
# environment variable. Values saved in the admin page win.
SETTINGS = {
    # key: (env var, default, secret)
    "app.public_url": ("PUBLIC_URL", "", False),
    "auth.local": ("AUTH_LOCAL", "true", False),
    "auth.emby": ("AUTH_EMBY", "false", False),
    "auth.google": ("AUTH_GOOGLE", "false", False),
    "auth.jellyfin": ("AUTH_JELLYFIN", "false", False),
    "auth.oidc": ("AUTH_OIDC", "false", False),
    "auth.plex": ("AUTH_PLEX", "false", False),
    "emby.url": ("EMBY_URL", "", False),
    "jellyfin.url": ("JELLYFIN_URL", "", False),
    "oidc.name": ("OIDC_NAME", "Single sign-on", False),      # button label, e.g. "Authentik", "Microsoft"
    "oidc.issuer": ("OIDC_ISSUER", "", False),                # e.g. https://auth.example.com/application/o/readhaus/
    "oidc.client_id": ("OIDC_CLIENT_ID", "", False),
    "oidc.client_secret": ("OIDC_CLIENT_SECRET", "", True),
    "oidc.scopes": ("OIDC_SCOPES", "openid email profile", False),
    "oidc.allowed": ("OIDC_ALLOWED", "", False),              # blank = anyone your provider lets sign in
    "oidc.admin_group": ("OIDC_ADMIN_GROUP", "", False),      # members of this group become admins
    "plex.server_url": ("PLEX_SERVER_URL", "", False),        # only people with access to this server may sign in
    "plex.allowed": ("PLEX_ALLOWED", "", False),              # optional extra allow-list of Plex usernames/emails
    "plex.client_id": ("PLEX_CLIENT_ID", "", False),          # generated automatically
    "google.client_id": ("GOOGLE_CLIENT_ID", "", False),
    "google.client_secret": ("GOOGLE_CLIENT_SECRET", "", True),
    "google.allowed": ("GOOGLE_ALLOWED", "", False),          # emails and/or @domain.com, comma separated
    "hardcover.token": ("HARDCOVER_TOKEN", "", True),
    "metadata.fallback": ("METADATA_FALLBACK", "true", False),  # use Open Library when Hardcover isn't available
    "nyt.api_key": ("NYT_API_KEY", "", True),                   # optional: NYT Best Sellers shelves
    "bindery.url": ("BINDERY_URL", "http://bindery:8787", False),
    "bindery.api_key": ("BINDERY_API_KEY", "", True),
    "bindery.root_folder_id": ("BINDERY_ROOT_FOLDER_ID", "", False),       # blank = detect
    "bindery.quality_profile_id": ("BINDERY_QUALITY_PROFILE_ID", "", False),
    "bindery.metadata_profile_id": ("BINDERY_METADATA_PROFILE_ID", "", False),
    "library.ebook_only": ("EBOOK_ONLY", "true", False),
    "apple.charts": ("APPLE_CHARTS", "true", False),
    "apple.covers": ("APPLE_COVERS", "true", False),
    "apple.details": ("APPLE_DETAILS", "true", False),
    "apple.country": ("APPLE_COUNTRY", "us", False),
    "apple.genres": ("APPLE_GENRES", "9032,9003,9020,9031,9008,9010,9015,9002", False),
    "shelfmark.enabled": ("SHELFMARK_ENABLED", "false", False),   # optional: find other copies through Shelfmark
    "shelfmark.url": ("SHELFMARK_URL", "", False),
    "shelfmark.api_key": ("SHELFMARK_API_KEY", "", True),
    "sab.url": ("SABNZBD_URL", "", False),
    "sab.api_key": ("SABNZBD_API_KEY", "", True),
    "smtp.host": ("SMTP_HOST", "", False),
    "smtp.port": ("SMTP_PORT", "587", False),
    "smtp.security": ("SMTP_SECURITY", "starttls", False),     # starttls | ssl | none
    "smtp.user": ("SMTP_USER", "", False),
    "smtp.password": ("SMTP_PASSWORD", "", True),
    "smtp.sender": ("SMTP_SENDER", "", False),
}


def db() -> sqlite3.Connection:
    c = sqlite3.connect(DATA / "readhaus.db")
    c.row_factory = sqlite3.Row
    return c


def init_db():
    with db() as c:
        c.execute("create table if not exists settings(key text primary key, value text)")
        c.execute("""create table if not exists users(
            id integer primary key autoincrement, username text unique collate nocase,
            display_name text, source text not null, password_hash text default '',
            email text default '', is_admin integer default 0, kindle text default '',
            created_at text default current_timestamp)""")
        # migrate the pre-release database (users = Emby accounts + Kindle address)
        old = DATA / "app.db"
        if old.exists():
            try:
                with sqlite3.connect(old) as o:
                    for name, kindle in o.execute("select name, kindle from users"):
                        c.execute("insert or ignore into users(username, display_name, source, kindle) "
                                  "values (?,?, 'emby', ?)", (name, name, kindle or ""))
                old.rename(DATA / "app.db.migrated")
            except sqlite3.Error:
                pass


init_db()


def get(key: str) -> str:
    with db() as c:
        row = c.execute("select value from settings where key=?", (key,)).fetchone()
    if row is not None and row[0] != "":
        return row[0]
    env, default, _ = SETTINGS[key]
    return os.environ.get(env, default)


def flag(key: str) -> bool:
    return get(key).strip().lower() in ("1", "true", "yes", "on")


def put(key: str, value: str):
    with db() as c:
        c.execute("insert into settings(key,value) values(?,?) on conflict(key) do update set value=excluded.value",
                  (key, value))


def _secret() -> str:
    f = DATA / ".session_secret"
    if not f.exists():
        f.write_text(secrets.token_hex(32))
        f.chmod(0o600)
    return f.read_text()


# ---------------------------------------------------------------- passwords & users
def hash_pw(pw: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 240_000)
    return "pbkdf2$240000$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(dk).decode()


def check_pw(pw: str, stored: str) -> bool:
    try:
        _, n, salt, dk = stored.split("$")
        new = hashlib.pbkdf2_hmac("sha256", pw.encode(), base64.b64decode(salt), int(n))
        return hmac.compare_digest(new, base64.b64decode(dk))
    except Exception:
        return False


def admin_exists() -> bool:
    with db() as c:
        return c.execute("select 1 from users where is_admin=1 limit 1").fetchone() is not None


def upsert_user(username: str, source: str, display: str = "", email: str = "", admin: bool | None = None) -> sqlite3.Row:
    with db() as c:
        row = c.execute("select * from users where username=?", (username,)).fetchone()
        if not row:
            c.execute("insert into users(username, display_name, source, email, is_admin) values (?,?,?,?,?)",
                      (username, display or username, source, email, int(bool(admin))))
        elif admin is not None and source in ("emby", "jellyfin", "plex", "oidc"):
            c.execute("update users set is_admin=? where id=?", (int(admin), row["id"]))  # follow Emby's admin flag
        return c.execute("select * from users where username=?", (username,)).fetchone()


app = FastAPI(title="Readhaus", version=VERSION)


from fastapi.exception_handlers import http_exception_handler as _default_http_handler  # noqa: E402


@app.exception_handler(HTTPException)
async def _friendly_http_errors(request, exc: HTTPException):
    if str(exc.detail).startswith("author-exists"):
        exc = HTTPException(409, "That author is already in the library. Try again in a moment.")
    return await _default_http_handler(request, exc)
app.add_middleware(SessionMiddleware, secret_key=_secret(), max_age=60 * 60 * 24 * 60, same_site="lax",
                   https_only=os.environ.get("COOKIE_SECURE", "auto").lower() == "true")


class SecureCookieOnHttps:
    """COOKIE_SECURE=auto (default): mark cookies Secure whenever the visitor came in over HTTPS
    (directly or through a proxy that sends X-Forwarded-Proto), and leave plain-HTTP LAN access working."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("scheme") != "https":
            return await self.app(scope, receive, send)

        async def send_wrapper(msg):
            if msg["type"] == "http.response.start":
                hdrs = []
                for k, v in msg.get("headers", []):
                    if k.lower() == b"set-cookie" and b"secure" not in v.lower():
                        v += b"; secure"
                    hdrs.append((k, v))
                msg["headers"] = hdrs
            await send(msg)
        await self.app(scope, receive, send_wrapper)


app.add_middleware(SecureCookieOnHttps)


def current(req: Request) -> sqlite3.Row:
    uid = req.session.get("uid")
    if uid:
        with db() as c:
            row = c.execute("select * from users where id=?", (uid,)).fetchone()
        if row:
            return row
    raise HTTPException(401, "Please sign in")


def user(req: Request) -> str:
    return current(req)["display_name"]


def admin(req: Request) -> sqlite3.Row:
    u = current(req)
    if not u["is_admin"]:
        raise HTTPException(403, "Only admins can do that")
    return u


def login_session(req: Request, row: sqlite3.Row):
    req.session.clear()
    req.session.update(uid=row["id"])


# simple sign-in throttle: 8 failed attempts per IP per 10 minutes
_fails: dict = {}


def throttle(req: Request, failed: bool = False):
    ip = req.client.host if req.client else "?"
    now = time.time()
    hits = [t for t in _fails.get(ip, []) if now - t < 600]
    if failed:
        hits.append(now)
    _fails[ip] = hits
    if len(hits) >= 8:
        raise HTTPException(429, "Too many attempts. Try again in a few minutes.")


# ---------------------------------------------------------------- auth endpoints
@app.get("/api/status")
async def status():
    return {"name": "Readhaus", "version": VERSION, "setupRequired": not admin_exists(),
            "bookSource": "hardcover" if hc_ok() else ("openlibrary" if flag("metadata.fallback") else "none"),
            "auth": {"local": flag("auth.local"), "emby": flag("auth.emby") and bool(get("emby.url")),
                     "jellyfin": flag("auth.jellyfin") and bool(get("jellyfin.url")),
                     "google": flag("auth.google") and bool(get("google.client_id")),
                     "oidc": flag("auth.oidc") and bool(get("oidc.issuer") and get("oidc.client_id")),
                     "oidcName": get("oidc.name") or "Single sign-on",
                     "plex": flag("auth.plex")}}


@app.post("/api/setup")
async def setup(req: Request):
    """First run only: create the first admin (a local account)."""
    if admin_exists():
        raise HTTPException(409, "Setup is already done")
    b = await req.json()
    # Only allow the first admin to be created from the local network (or with SETUP_TOKEN),
    # so nobody on the internet can claim a fresh install.
    import ipaddress
    token = os.environ.get("SETUP_TOKEN", "")
    try:
        ip = ipaddress.ip_address(req.client.host if req.client else "0.0.0.0")
        local = ip.is_private or ip.is_loopback
    except ValueError:
        local = False
    if not local and not (token and hmac.compare_digest(token, str(b.get("setupToken", "")))):
        raise HTTPException(403, "For safety, finish setup from your home network (or set SETUP_TOKEN).")
    name, pw = (b.get("username") or "").strip(), b.get("password") or ""
    if len(name) < 2 or len(pw) < 8:
        raise HTTPException(400, "Pick a username and a password of at least 8 characters")
    with db() as c:
        c.execute("insert into users(username, display_name, source, password_hash, is_admin) values (?,?,?,?,1)",
                  (name, b.get("displayName") or name, "local", hash_pw(pw)))
        row = c.execute("select * from users where username=?", (name,)).fetchone()
    put("auth.local", "true")
    login_session(req, row)
    return {"name": row["display_name"]}


def _mb_header(kind: str, token: str = "") -> dict:
    scheme = "Emby" if kind == "Emby" else "MediaBrowser"   # Jellyfin uses the MediaBrowser scheme
    v = (f'{scheme} Client="Readhaus", Device="Readhaus server", DeviceId="readhaus", Version="{VERSION}"'
         + (f', Token="{token}"' if token else ""))
    return {"X-Emby-Authorization": v} if kind == "Emby" else {"Authorization": v}


async def mediaserver_auth(kind: str, username: str, password: str) -> dict | None:
    """Check a username/password with Emby or Jellyfin (the same call their own apps use),
    then sign straight back out so no session/device is left behind on the media server."""
    url = get("emby.url" if kind == "Emby" else "jellyfin.url").rstrip("/")
    if not url:
        return None
    base = f"{url}/emby" if kind == "Emby" else url
    async with httpx.AsyncClient(timeout=15) as c:
        try:
            r = await c.post(f"{base}/Users/AuthenticateByName", headers=_mb_header(kind),
                             json={"Username": username, "Pw": password})
        except httpx.HTTPError:
            return None
        if r.status_code != 200:
            return None
        data = r.json()
        token = data.get("AccessToken", "")
        if token:
            try:
                await c.post(f"{base}/Sessions/Logout", headers=_mb_header(kind, token) | {"X-Emby-Token": token})
            except httpx.HTTPError:
                pass
    return data.get("User")


@app.post("/api/login")
async def login(req: Request):
    throttle(req)
    b = await req.json()
    name, pw = (b.get("username") or "").strip(), b.get("password") or ""
    if not name:
        raise HTTPException(400, "Enter your username")
    with db() as c:
        row = c.execute("select * from users where username=?", (name,)).fetchone()
    if flag("auth.local") and row and row["source"] == "local" and row["password_hash"]:
        if check_pw(pw, row["password_hash"]):
            login_session(req, row)
            return {"name": row["display_name"]}
    else:
        for kind, key, source in (("Emby", "auth.emby", "emby"), ("Jellyfin", "auth.jellyfin", "jellyfin")):
            if not flag(key):
                continue
            u = await mediaserver_auth(kind, name, pw)
            if u:
                row = upsert_user(u["Name"], source, u["Name"],
                                  admin=u.get("Policy", {}).get("IsAdministrator", False))
                login_session(req, row)
                return {"name": row["display_name"]}
    throttle(req, failed=True)
    raise HTTPException(401, "Wrong username or password")


@app.post("/api/logout")
async def logout(req: Request):
    req.session.clear()
    return {}


def google_redirect_uri(req: Request) -> str:
    base = get("app.public_url").rstrip("/") or str(req.base_url).rstrip("/")
    return f"{base}/auth/google/callback"


@app.get("/auth/google/login")
async def google_login(req: Request):
    if not (flag("auth.google") and get("google.client_id")):
        raise HTTPException(404, "Google sign-in is not enabled")
    state = secrets.token_urlsafe(24)
    req.session["g_state"] = state
    q = urlencode({"client_id": get("google.client_id"), "redirect_uri": google_redirect_uri(req),
                   "response_type": "code", "scope": "openid email profile", "state": state,
                   "prompt": "select_account"})
    return RedirectResponse(f"https://accounts.google.com/o/oauth2/v2/auth?{q}")


def google_allowed(email: str) -> bool:
    rules = [r.strip().lower() for r in get("google.allowed").split(",") if r.strip()]
    email = email.lower()
    return any(email == r or (r.startswith("@") and email.endswith(r)) for r in rules)


@app.get("/auth/google/callback")
async def google_callback(req: Request, code: str = "", state: str = "", error: str = ""):
    if error or not code or state != req.session.pop("g_state", None):
        return RedirectResponse("/?signin=google-cancelled")
    async with httpx.AsyncClient(timeout=20) as c:
        tok = await c.post("https://oauth2.googleapis.com/token", data={
            "code": code, "client_id": get("google.client_id"), "client_secret": get("google.client_secret"),
            "redirect_uri": google_redirect_uri(req), "grant_type": "authorization_code"})
        if tok.status_code != 200:
            return RedirectResponse("/?signin=google-failed")
        info = await c.get("https://openidconnect.googleapis.com/v1/userinfo",
                           headers={"Authorization": f"Bearer {tok.json()['access_token']}"})
    u = info.json() if info.status_code == 200 else {}
    email = u.get("email", "")
    if not (email and u.get("email_verified")) or not google_allowed(email):
        return RedirectResponse("/?signin=google-not-allowed")
    row = upsert_user(email, "google", u.get("name") or email, email=email)
    login_session(req, row)
    return RedirectResponse("/")


def allowed_by(rules_csv: str, *ids: str) -> bool:
    rules = [r.strip().lower() for r in rules_csv.split(",") if r.strip()]
    ids_ = [i.lower() for i in ids if i]
    return any(i == r or (r.startswith("@") and i.endswith(r)) for r in rules for i in ids_)


def callback_uri(req: Request, provider: str) -> str:
    base = get("app.public_url").rstrip("/") or str(req.base_url).rstrip("/")
    return f"{base}/auth/{provider}/callback"


# ---- OpenID Connect (Authentik, Authelia, Keycloak, Microsoft Entra / M365, Pocket ID, ...)
_oidc_conf: dict = {}


async def oidc_config() -> dict:
    issuer = get("oidc.issuer").rstrip("/")
    if _oidc_conf.get("issuer") != issuer:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get(f"{issuer}/.well-known/openid-configuration")
        r.raise_for_status()
        _oidc_conf.clear()
        _oidc_conf.update(r.json(), issuer=issuer)
    return _oidc_conf


@app.get("/auth/oidc/login")
async def oidc_login(req: Request):
    if not (flag("auth.oidc") and get("oidc.issuer") and get("oidc.client_id")):
        raise HTTPException(404, "Single sign-on is not enabled")
    try:
        conf = await oidc_config()
    except (httpx.HTTPError, ValueError):
        return RedirectResponse("/?signin=oidc-failed")
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    req.session.update(o_state=state, o_verifier=verifier)
    q = urlencode({"client_id": get("oidc.client_id"), "redirect_uri": callback_uri(req, "oidc"),
                   "response_type": "code", "scope": get("oidc.scopes") or "openid email profile",
                   "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})
    return RedirectResponse(f"{conf['authorization_endpoint']}?{q}")


@app.get("/auth/oidc/callback")
async def oidc_callback(req: Request, code: str = "", state: str = "", error: str = ""):
    verifier = req.session.pop("o_verifier", None)
    if error or not code or state != req.session.pop("o_state", None) or not verifier:
        return RedirectResponse("/?signin=oidc-cancelled")
    try:
        conf = await oidc_config()
        async with httpx.AsyncClient(timeout=20) as c:
            tok = await c.post(conf["token_endpoint"], data={
                "grant_type": "authorization_code", "code": code, "redirect_uri": callback_uri(req, "oidc"),
                "client_id": get("oidc.client_id"), "client_secret": get("oidc.client_secret"),
                "code_verifier": verifier})
            tok.raise_for_status()
            info = await c.get(conf["userinfo_endpoint"],
                               headers={"Authorization": f"Bearer {tok.json()['access_token']}"})
            info.raise_for_status()
            u = info.json()
    except (httpx.HTTPError, KeyError, ValueError):
        return RedirectResponse("/?signin=oidc-failed")
    if u.get("email_verified") is False:
        return RedirectResponse("/?signin=oidc-not-allowed")
    email = u.get("email") or ""
    login_name = email or u.get("preferred_username") or u.get("upn") or u.get("sub", "")
    if not login_name:
        return RedirectResponse("/?signin=oidc-failed")
    if get("oidc.allowed") and not allowed_by(get("oidc.allowed"), email, u.get("preferred_username", "")):
        return RedirectResponse("/?signin=oidc-not-allowed")
    groups = u.get("groups") or []
    is_admin = bool(get("oidc.admin_group")) and get("oidc.admin_group") in groups
    row = upsert_user(login_name, "oidc", u.get("name") or login_name, email=email,
                      admin=is_admin if get("oidc.admin_group") else None)
    login_session(req, row)
    return RedirectResponse("/")


# ---- Plex (sign in through plex.tv; limit to people who can see your Plex server)
def plex_client_id() -> str:
    cid = get("plex.client_id")
    if not cid:
        cid = "readhaus-" + secrets.token_hex(8)
        put("plex.client_id", cid)
    return cid


def plex_headers(token: str = "") -> dict:
    h = {"Accept": "application/json", "X-Plex-Product": "Readhaus", "X-Plex-Version": VERSION,
         "X-Plex-Client-Identifier": plex_client_id()}
    return h | ({"X-Plex-Token": token} if token else {})


async def plex_machine_id() -> str:
    url = get("plex.server_url").rstrip("/")
    if not url:
        return ""
    async with httpx.AsyncClient(timeout=10, verify=False) as c:
        r = await c.get(f"{url}/identity", headers={"Accept": "application/json"})
    r.raise_for_status()
    return (r.json().get("MediaContainer") or {}).get("machineIdentifier", "")


@app.get("/auth/plex/login")
async def plex_login(req: Request):
    if not flag("auth.plex"):
        raise HTTPException(404, "Plex sign-in is not enabled")
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post("https://plex.tv/api/v2/pins", params={"strong": "true"}, headers=plex_headers())
    except httpx.HTTPError:
        return RedirectResponse("/?signin=plex-failed")
    if r.status_code >= 300:
        return RedirectResponse("/?signin=plex-failed")
    pin = r.json()
    req.session["p_pin"] = pin["id"]
    q = urlencode({"clientID": plex_client_id(), "code": pin["code"], "context[device][product]": "Readhaus",
                   "forwardUrl": callback_uri(req, "plex")})
    return RedirectResponse(f"https://app.plex.tv/auth#?{q}")


@app.get("/auth/plex/callback")
async def plex_callback(req: Request):
    pin_id = req.session.pop("p_pin", None)
    if not pin_id:
        return RedirectResponse("/?signin=plex-cancelled")
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get(f"https://plex.tv/api/v2/pins/{pin_id}", headers=plex_headers())
            token = (r.json() if r.status_code == 200 else {}).get("authToken")
            if not token:
                return RedirectResponse("/?signin=plex-cancelled")
            me_ = (await c.get("https://plex.tv/api/v2/user", headers=plex_headers(token))).json()
            resources = []
            if get("plex.server_url"):
                rr = await c.get("https://plex.tv/api/v2/resources", headers=plex_headers(token))
                resources = rr.json() if rr.status_code == 200 else []
    except (httpx.HTTPError, ValueError):
        return RedirectResponse("/?signin=plex-failed")
    username, email = me_.get("username") or me_.get("title") or "", me_.get("email") or ""
    if not username:
        return RedirectResponse("/?signin=plex-failed")
    allowed, is_admin = False, False
    if get("plex.server_url"):
        try:
            mid = await plex_machine_id()
        except (httpx.HTTPError, ValueError):
            mid = ""
        mine = [x for x in resources if x.get("clientIdentifier") == mid and "server" in (x.get("provides") or "")]
        allowed, is_admin = bool(mine), bool(mine and mine[0].get("owned"))
    if get("plex.allowed") and allowed_by(get("plex.allowed"), username, email):
        allowed = True
    if not allowed:
        return RedirectResponse("/?signin=plex-not-allowed")
    row = upsert_user(username, "plex", me_.get("friendlyName") or username, email=email, admin=is_admin)
    login_session(req, row)
    return RedirectResponse("/")


# ---------------------------------------------------------------- me
@app.get("/api/me")
async def me(req: Request):
    u = current(req)
    return {"name": u["display_name"], "username": u["username"], "source": u["source"],
            "admin": bool(u["is_admin"]), "kindle": u["kindle"], "kindleReady": bool(get("smtp.host")),
            "kindleSender": get("smtp.sender") or get("smtp.user"),
            # Same non-secret sender info under the names the Kindle setup guide uses. Never host/user/password.
            "smtp_configured": bool(get("smtp.host")), "smtp_from": get("smtp.sender") or get("smtp.user")}


@app.put("/api/me")
async def save_me(req: Request):
    u = current(req)
    kindle = (await req.json()).get("kindle", "").strip()
    with db() as c:
        c.execute("update users set kindle=? where id=?", (kindle, u["id"]))
    return {"kindle": kindle}


@app.put("/api/me/password")
async def change_password(req: Request):
    u = current(req)
    b = await req.json()
    if u["source"] != "local":
        raise HTTPException(400, "Your password is managed by your sign-in provider")
    if not check_pw(b.get("current", ""), u["password_hash"]):
        raise HTTPException(400, "Current password is wrong")
    if len(b.get("new", "")) < 8:
        raise HTTPException(400, "Use at least 8 characters")
    with db() as c:
        c.execute("update users set password_hash=? where id=?", (hash_pw(b["new"]), u["id"]))
    return {"message": "Password changed"}


# ---------------------------------------------------------------- Bindery
def bindery_ready() -> bool:
    return bool(get("bindery.url") and get("bindery.api_key"))


async def bx(method: str, path: str, **kw):
    if not bindery_ready():
        raise HTTPException(503, "Readhaus isn't connected to Bindery yet. An admin can set it up in Settings.")
    async with httpx.AsyncClient(base_url=f"{get('bindery.url').rstrip('/')}/api/v1", timeout=120,
                                 headers={"X-Api-Key": get("bindery.api_key")}) as c:
        try:
            r = await c.request(method, path, **kw)
        except httpx.HTTPError:
            raise HTTPException(502, "Can't reach Bindery")
        if r.status_code >= 400:
            raise HTTPException(r.status_code, bindery_error(r))
        return r.json() if r.content else None


def bindery_error(r) -> str:
    """Bindery's reply as one readable sentence (never a wall of JSON)."""
    try:
        d = r.json()
    except ValueError:
        d = None
    if isinstance(d, dict):
        if d.get("canonicalAuthor"):        # keep enough for ensure_author to spot "already added"
            return f'author-exists:{(d["canonicalAuthor"] or {}).get("id", "")}'
        for k in ("error", "message", "detail", "title"):
            if isinstance(d.get(k), str) and d[k].strip():
                return d[k].strip()[:200]
    t = (r.text or "").strip()
    if t and not t.startswith(("{", "[", "<")):
        return t[:200]
    return f"Bindery couldn't do that right now (error {r.status_code}). Try again in a minute."


async def bindery_options() -> dict:
    roots = await bx("GET", "/rootfolder") or []
    qps = await bx("GET", "/qualityprofile") or []
    mps = await bx("GET", "/metadataprofile") or []
    return {"rootFolders": [{"id": r["id"], "name": r.get("path")} for r in roots],
            "qualityProfiles": [{"id": q["id"], "name": q.get("name")} for q in qps],
            "metadataProfiles": [{"id": m["id"], "name": m.get("name")} for m in mps]}


_ids: dict = {}


async def ids() -> dict:
    """Bindery root folder / profiles: use the admin's choice, else detect once."""
    chosen = {k: get(f"bindery.{k}") for k in ("root_folder_id", "quality_profile_id", "metadata_profile_id")}
    if all(chosen.values()):
        return {k: int(v) for k, v in chosen.items()}
    if not _ids:
        o = await bindery_options()
        ebook = [q for q in o["qualityProfiles"] if "book" in (q["name"] or "").lower() and "audio" not in (q["name"] or "").lower()]
        if not o["rootFolders"]:
            raise HTTPException(503, "Bindery has no root folder yet. Add one in Bindery first.")
        _ids.update(root_folder_id=o["rootFolders"][0]["id"],
                    quality_profile_id=(ebook or o["qualityProfiles"] or [{"id": 1}])[0]["id"],
                    metadata_profile_id=(o["metadataProfiles"] or [{"id": 1}])[0]["id"])
    return {k: int(chosen[k]) if chosen[k] else _ids[k] for k in chosen}


def img(url: str) -> str:
    if not url:
        return ""
    return url if url.startswith("http") else "/img?" + str(httpx.QueryParams({"u": url}))


def percent(v) -> int:
    """Bindery sends a download's percentage as text ("42"), and leaves it empty until it knows."""
    try:
        return max(0, min(100, round(float(str(v or 0).strip().rstrip("%") or 0))))
    except ValueError:
        return 0


def slim_book(b: dict, queue: dict) -> dict:
    q = queue.get(b["id"])
    ep = ebook_path(b) if b.get("status") == "imported" else None
    if ep:
        state = "ready"
    elif q:
        state = "downloading"
    elif b.get("monitored"):
        state = "looking"
    else:
        state = "get"
    a = b.get("author") or {}
    return {"id": b["id"], "foreignId": b.get("foreignBookId", ""), "genres": b.get("genres") or [],
            "title": b["title"], "sortTitle": b.get("sortTitle") or b["title"],
            "year": (b.get("releaseDate") or "")[:4], "image": img(b.get("imageUrl", "")),
            "author": a.get("authorName", ""), "authorSort": a.get("sortName") or a.get("authorName", ""),
            "authorId": b.get("authorId"), "state": state,
            "progress": percent(q.get("percentage")) if q else 0,
            "rating": round(b["averageRating"], 1) if b.get("averageRating") else None,
            "ratings": b.get("ratingsCount") or 0, "added": b.get("createdAt") or "",
            "format": ep.suffix.lstrip(".").upper() if ep else "", "asin": b.get("asin") or ""}


async def queue_map() -> dict:
    q = await bx("GET", "/queue")
    return {i["bookId"]: i for i in (q or {}).get("items", [])
            if i.get("bookId") and i.get("status") not in ("imported", "failed")}


# ---------------------------------------------------------------- Hardcover
_cache: dict = {}
BOOK_FIELDS = "id title slug release_year users_read_count image { url } contributions(limit: 1) { author { name slug } }"


_hc_calls: list = []          # times of recent Hardcover requests (it allows 60 a minute, 10 at once, 5,000 a day)
_hc_gate = asyncio.Lock()
_hc_conc = asyncio.Semaphore(4)


async def _hc_slot():
    async with _hc_gate:
        while True:
            now = time.time()
            _hc_calls[:] = [t for t in _hc_calls if t > now - 60]
            if len(_hc_calls) < 50:
                _hc_calls.append(now)
                return
            await asyncio.sleep(_hc_calls[0] + 60.5 - now)


async def hc(query: str) -> dict:
    token = get("hardcover.token").removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(503, "Book discovery needs a Hardcover token. An admin can add one in Settings.")
    for attempt in range(3):
        await _hc_slot()
        async with _hc_conc, httpx.AsyncClient(timeout=30) as c:
            r = await c.post("https://api.hardcover.app/v1/graphql", json={"query": query},
                             headers={"authorization": f"Bearer {token}"})
        if r.status_code in (401, 403):
            raise HTTPException(503, "The Hardcover token was rejected. It may have expired - an admin can update it in Settings.")
        if r.status_code == 429 or (r.status_code == 200 and "throttl" in r.text[:300].lower()):
            try:
                wait = float(r.headers.get("retry-after") or 0)
            except ValueError:
                wait = 0
            await asyncio.sleep(min(max(wait, 3 * (attempt + 1)), 20))   # Hardcover says slow down: wait, then retry
            continue
        try:
            j = r.json()
        except ValueError:
            j = {}
        if r.status_code == 200 and j.get("data") is not None:
            return j["data"] or {}
        await asyncio.sleep(2 * (attempt + 1))      # error or empty reply: wait and try again
    raise httpx.HTTPError("Hardcover is busy right now")   # callers keep what they had instead of saving blanks


_hc_down: dict = {}


def hc_ok() -> bool:
    """Hardcover is configured and hasn't rejected the token in the last 10 minutes."""
    return bool(get("hardcover.token")) and _hc_down.get("t", 0) < time.time() - 600


def use_fallback() -> bool:
    return not hc_ok() and flag("metadata.fallback")


async def hc_safe(query: str) -> dict | None:
    """Like hc(), but returns None (and remembers the outage) instead of failing, so callers can fall back."""
    if not hc_ok():
        return None
    try:
        return await hc(query)
    except HTTPException:
        _hc_down["t"] = time.time()
        return None
    except httpx.HTTPError:
        return None


# ---- Open Library (no key) ------------------------------------------------
OL = "https://openlibrary.org"
OL_HEADERS = {"User-Agent": f"Readhaus/{VERSION} (+https://github.com/cnewman402/readhaus)"}
_meta: dict = {}   # foreignId -> {title, author, ...} for books that came from Open Library or NYT


async def ol(path: str, **params) -> dict:
    async with httpx.AsyncClient(timeout=20, headers=OL_HEADERS, follow_redirects=True) as c:
        r = await c.get(f"{OL}{path}", params=params)
    r.raise_for_status()
    return r.json()


def ol_book(d: dict) -> dict:
    key = (d.get("key") or "").split("/")[-1]
    authors = d.get("author_name") or []
    akeys = d.get("author_key") or []
    b = {"foreignId": f"ol:{key}", "title": d.get("title", ""), "year": str(d.get("first_publish_year") or ""),
         "image": f"https://covers.openlibrary.org/b/id/{d['cover_i']}-L.jpg" if d.get("cover_i") else "",
         "author": authors[0] if authors else "",
         "authorForeignId": f"ol-author:{akeys[0]}" if akeys else "", "state": "get"}
    _meta[b["foreignId"]] = b
    return b


async def ol_discover() -> dict:
    sections = []
    periods = (("weekly", "Trending this week"), ("monthly", "Trending this month"), ("yearly", "Popular this year"))
    results = await asyncio.gather(*(ol(f"/trending/{p}.json", limit=24) for p, _ in periods), return_exceptions=True)
    for (period, title), d in zip(periods, results):
        if isinstance(d, Exception):
            continue
        books = [ol_book(w) for w in d.get("works") or [] if w.get("key")]
        sections.append({"title": title, "books": books, "source": "openlibrary"})
    seen, authors = set(), []
    for sec in sections:
        for b in sec["books"]:
            if b["authorForeignId"] and b["author"] not in seen:
                seen.add(b["author"])
                olid = b["authorForeignId"].split(":")[1]
                authors.append({"foreignId": b["authorForeignId"], "name": b["author"], "books": None,
                                "image": f"https://covers.openlibrary.org/a/olid/{olid}-M.jpg"})
    return {"sections": sections, "authors": authors[:24]}


async def ol_search(q: str) -> dict:
    d = await ol("/search.json", q=q, limit=24, fields="key,title,author_name,author_key,first_publish_year,cover_i")
    a = await ol("/search/authors.json", q=q, limit=8)
    words = [w for w in q.lower().split() if len(w) > 2]
    authors = [{"foreignId": f"ol-author:{x['key']}", "name": x["name"], "books": x.get("work_count"),
                "image": f"https://covers.openlibrary.org/a/olid/{x['key']}-M.jpg"}
               for x in a.get("docs") or [] if x.get("name") and any(w in x["name"].lower() for w in words)]
    return {"authors": authors[:6], "books": [ol_book(x) for x in d.get("docs") or [] if x.get("key")]}


async def ol_detail(work_id: str) -> dict:
    w = await ol(f"/works/{work_id}.json")
    desc = w.get("description") or ""
    if isinstance(desc, dict):
        desc = desc.get("value", "")
    cached = _meta.get(f"ol:{work_id}", {})
    author = cached.get("author", "")
    if not author and w.get("authors"):
        try:
            akey = w["authors"][0]["author"]["key"]
            author = (await ol(f"{akey}.json")).get("name", "")
        except (httpx.HTTPError, KeyError, ValueError, IndexError):
            pass
    covers = w.get("covers") or []
    return {"title": w.get("title") or cached.get("title", ""), "author": author,
            "description": desc, "genres": (w.get("subjects") or [])[:4],
            "image": cached.get("image") or (f"https://covers.openlibrary.org/b/id/{covers[0]}-L.jpg" if covers else ""),
            "year": cached.get("year", ""), "authorForeignId": cached.get("authorForeignId", "")}


# ---- New York Times Best Sellers (free key) -------------------------------
NYT_LISTS = (("combined-print-and-e-book-fiction", "NYT Best Sellers: Fiction"),
             ("combined-print-and-e-book-nonfiction", "NYT Best Sellers: Nonfiction"))
_nyt: dict = {}


def nyt_title(t: str) -> str:
    small = {"a", "an", "and", "of", "the", "in", "on", "to", "for", "at", "by", "or"}
    words = (t or "").lower().split()
    return " ".join(w if (i and w in small) else w[:1].upper() + w[1:] for i, w in enumerate(words))


async def nyt_sections() -> list:
    key = get("nyt.api_key")
    if not key:
        return []
    if _nyt.get("t", 0) > time.time() - 12 * 3600:
        return _nyt["data"]
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get("https://api.nytimes.com/svc/books/v3/lists/overview.json", params={"api-key": key})
    if r.status_code != 200:
        return []
    res = r.json().get("results") or {}
    lists = {l.get("list_name_encoded"): l for l in res.get("lists") or []}
    out = []
    for enc, title in NYT_LISTS:
        l = lists.get(enc)
        if not l:
            continue
        books = []
        for b in l.get("books") or []:
            isbn = b.get("primary_isbn13") or b.get("primary_isbn10") or ""
            item = {"foreignId": f"nyt:{isbn}", "title": nyt_title(b.get("title", "")), "author": b.get("author", ""),
                    "image": b.get("book_image", ""), "year": "", "rank": b.get("rank"),
                    "weeks": b.get("weeks_on_list") or 0, "description": b.get("description", ""),
                    "publisher": b.get("publisher", ""), "authorForeignId": "", "state": "get"}
            _meta[item["foreignId"]] = item
            books.append(item)
        out.append({"title": title, "books": books, "source": "nyt",
                    "note": f"From The New York Times · week of {res.get('bestsellers_date') or res.get('published_date', '')}"})
    _nyt.update(t=time.time(), data=out)
    return out


async def bindery_match(title: str, author: str) -> dict | None:
    """Find a book in Bindery's own catalogue by title + author (used for Open Library / NYT picks)."""
    items = await bx("GET", "/search/book", params={"term": f"{_main_title(title)} {author}".strip()}) or []
    t, a = _main_title(title), (author or "").lower().split(" ")[-1]
    for b in items:
        bt = _main_title(b.get("title") or "")
        ba = ((b.get("author") or {}).get("authorName") or "").lower()
        if (t in bt or bt in t) and (not a or a in ba):
            return b
    return None


def hc_book(b: dict) -> dict:
    a = ((b.get("contributions") or [{}])[0].get("author") or {})
    return {"foreignId": f"hc:{b['slug']}", "title": b["title"], "year": str(b.get("release_year") or ""),
            "image": (b.get("image") or {}).get("url", ""), "author": a.get("name", ""),
            "authorForeignId": f"hc:{a['slug']}" if a.get("slug") else ""}


# ---------------------------------------------------------------- Apple Books (no key)
# Top Paid chart, publisher covers, ratings and blurbs. Lookups are cached in SQLite and rate limited
# (Apple allows about 20 searches a minute), so pages never wait on Apple.
import re as _re
import html as _html

_apple_q: list = []            # (key, title, author) waiting for a lookup
_apple_seen: set = set()
_apple_last = [0.0]
_apple_lock = asyncio.Lock()


def _norm(t: str) -> str:
    t = _re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", (t or "").lower()).split(":")[0]
    return " ".join(_re.sub(r"[^a-z0-9 ]+", " ", t).split())


def _apple_key(title: str, author: str) -> str:
    return f"{_norm(title)}|{(author or '').lower().split(' ')[-1] if author else ''}"


def _apple_db():
    c = db()
    c.execute("create table if not exists apple_book(key text primary key, cover text, rating real, ratings integer, "
              "description text, genres text, checked real)")
    return c


def apple_cached(title: str, author: str, queue: bool = True) -> sqlite3.Row | None:
    if not title:
        return None
    k = _apple_key(title, author)
    with _apple_db() as c:
        row = c.execute("select * from apple_book where key=?", (k,)).fetchone()
    stale = not row or row["checked"] < time.time() - (30 if row["cover"] else 7) * 86400
    if stale and queue and k not in _apple_seen:
        _apple_seen.add(k)
        _apple_q.append((k, title, author))
    return row if row and row["cover"] else None


def _apple_art(url: str, size: int = 1000) -> str:
    return _re.sub(r"/\d+x\d+bb\.(jpg|png)$", f"/{size}x{size}bb.jpg", url or "")


async def apple_lookup(title: str, author: str) -> sqlite3.Row | None:
    """Search Apple Books for this e-book and save what we find (or that we found nothing)."""
    k = _apple_key(title, author)
    async with _apple_lock:      # one at a time, at most ~17 a minute
        wait = _apple_last[0] + 3.5 - time.time()
        if wait > 0:
            await asyncio.sleep(wait)
        _apple_last[0] = time.time()
        try:
            async with httpx.AsyncClient(timeout=15, follow_redirects=True) as c:
                r = await c.get("https://itunes.apple.com/search", params={
                    "term": f"{title} {author}".strip(), "media": "ebook", "limit": 8,
                    "country": get("apple.country") or "us"})
            res = r.json().get("results", []) if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            res = None
    if res is None:
        print(f"[readhaus] Apple Books lookup failed for {title!r} (status {getattr(r, 'status_code', '?') if 'r' in dir() else '?'})", flush=True)
        return None                 # Apple busy or unreachable: try again another time
    want, last = _norm(title), (author or "").lower().split(" ")[-1]
    hit = next((x for x in res if _norm(x.get("trackName", "")) == want
                and (not last or last in (x.get("artistName") or "").lower())), None)
    with _apple_db() as c:
        c.execute("insert or replace into apple_book values (?,?,?,?,?,?,?)", (
            k, _apple_art(hit.get("artworkUrl100", "")) if hit else "",
            hit.get("averageUserRating") if hit else None, hit.get("userRatingCount") if hit else None,
            hit.get("description", "") if hit else "",
            json.dumps([g for g in (hit.get("genres") or []) if g != "Books"]) if hit else "[]", time.time()))
        return c.execute("select * from apple_book where key=?", (k,)).fetchone()


async def _apple_worker():
    while True:
        await asyncio.sleep(2)
        while _apple_q and flag("apple.covers"):
            k, t, a = _apple_q.pop(0)
            try:
                await apple_lookup(t, a)
            except Exception:
                pass
            _apple_seen.discard(k)


def apple_covers(items: list) -> list:
    """Swap in Apple's publisher cover where we already know it (never waits; unknown books get queued).
    When Apple has no cover for a book, use the cached Amazon/Kindle cover instead (also queued, never waited on)."""
    for it in items:
        if isinstance(it, dict) and it.get("title"):
            row = apple_cached(it["title"], it.get("author", "")) if flag("apple.covers") else None
            if row:
                it["image"] = row["cover"]          # Apple stays the primary cover source
            elif not str(it.get("foreignId", "")).startswith("amazon:"):
                cover = amazon_cached(it["title"], it.get("author", ""), asin=str(it.get("asin") or ""))
                if cover:
                    it["image"] = cover
    return items


def _clean_chart_title(t: str) -> str:
    """'Sunrise on the Reaping (The Hunger Games)' -> 'Sunrise on the Reaping'; drops ': A Novel'."""
    t = _re.sub(r"\s*[\(\[][^\)\]]*[\)\]]\s*$", "", t or "")
    return _re.sub(r":\s*a novel$", "", t, flags=_re.I).strip()


async def apple_top10() -> list:
    """Apple Books Top Paid chart, matched to Hardcover so book pages keep series, pages and ratings."""
    cc = get("apple.country") or "us"
    saved_file = DATA / f"apple-chart-{cc}.json"
    feed = []
    for attempt in range(2):        # Apple's chart server is sometimes slow: try twice
        try:
            async with httpx.AsyncClient(timeout=25, follow_redirects=True) as c:
                r = await c.get(f"https://rss.applemarketingtools.com/api/v2/{cc}/books/top-paid/25/books.json")
            feed = (r.json().get("feed") or {}).get("results", []) if r.status_code == 200 else []
        except (httpx.HTTPError, ValueError) as e:
            print(f"[readhaus] Apple Books chart attempt {attempt + 1} failed: {type(e).__name__}", flush=True)
        if feed:
            break
    if feed:
        try:
            saved_file.write_text(json.dumps({"t": time.time(), "feed": feed}))
        except OSError:
            pass
    else:                            # use the last chart we got (Apple's chart only changes a few times a day)
        try:
            saved = json.loads(saved_file.read_text())
            if saved.get("t", 0) > time.time() - 2 * 86400:
                feed = saved.get("feed") or []
                print("[readhaus] Using the saved Apple Books chart", flush=True)
        except (OSError, ValueError):
            pass

    async def one(x):
        title = _clean_chart_title(x.get("name", ""))
        names = [n.strip() for n in _re.split(r"\s*&\s*|,\s*|\s+and\s+", x.get("artistName", "")) if n.strip()]
        author = names[0] if names else ""
        cover = _apple_art(x.get("artworkUrl100", ""))
        item = None
        mk = f"chart|{_apple_key(title, author)}"
        with _apple_db() as c:
            c.execute("create table if not exists hc_match(key text primary key, data text, checked real)")
            m = c.execute("select * from hc_match where key=?", (mk,)).fetchone()
        if m and m["checked"] > time.time() - (30 if m["data"] else 1) * 86400:
            item = json.loads(m["data"]) if m["data"] else None
        elif hc_ok():
            qq = f"{title.split(':')[0]} {author}".replace('"', " ").replace("\\", " ")
            d = await hc_safe(f'query {{ search(query: "{qq}", query_type: "Book", per_page: 5, page: 1) {{ results }} }}')
            hits = [h["document"] for h in ((((d or {}).get("search") or {}).get("results") or {}).get("hits") or [])]
            lasts = [n.lower().split(" ")[-1] for n in names] or [""]
            h = next((h for h in hits if h.get("slug") and _norm(h.get("title", "")) == _norm(title)
                      and any(ln in (n or "").lower() for n in h.get("author_names") or [] for ln in lasts)), None)
            if h:
                item = {"foreignId": f"hc:{h['slug']}", "title": h.get("title") or title,
                        "author": (h.get("author_names") or [author])[0], "year": str(h.get("release_year") or ""),
                        "authorForeignId": ""}
            if d is not None:      # remember the answer (a miss too), unless Hardcover didn't reply
                with _apple_db() as c:
                    c.execute("insert or replace into hc_match values (?,?,?)",
                              (mk, json.dumps(item) if item else "", time.time()))
        if not item:
            item = {"foreignId": f"apple:{x.get('id')}", "title": title, "author": author,
                    "year": (x.get("releaseDate") or "")[:4], "authorForeignId": ""}
            _meta[item["foreignId"]] = dict(item, image=cover)
        item.update(image=cover, state="get")
        return item

    items = [i for i in await asyncio.gather(*(one(x) for x in feed[:14]), return_exceptions=True) if isinstance(i, dict)]
    seen, out = set(), []
    for i in items:                       # skip box sets and duplicates
        if i["foreignId"] in seen or _re.search(r"box set|collection|\bbooks? \d+-\d+", i["title"], _re.I):
            continue
        seen.add(i["foreignId"])
        out.append(i)
    return [dict(i, rank=n + 1) for n, i in enumerate(out[:10])]


# ---------------------------------------------------------------- Amazon Kindle chart & cover fallback
# Amazon has no public chart feed, so the server reads the public Kindle Best Sellers page a few times a day
# and keeps the last good copy in /data/amazon-chart-us.json. No Amazon account or credentials are used.
AMAZON_CHART_URL = "https://www.amazon.com/gp/bestsellers/digital-text"
AMAZON_CHART_FILE = DATA / "amazon-chart-us.json"
AMAZON_REFRESH = 8 * 3600
_AMZ_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
_amazon_chart: dict = {"t": 0.0, "books": [], "source": ""}
_amazon_lock = asyncio.Lock()
_amazon_q: list = []
_amazon_seen: set = set()
_amazon_last = [0.0]
_amazon_lock_fetch = asyncio.Lock()


def _amz_text(x: str) -> str:
    return " ".join(_html.unescape(_re.sub(r"<[^>]+>", " ", x or "")).split())


def _amz_big_cover(url: str) -> str:
    """Drop Amazon's size/badge modifiers so the cover is the full publisher image."""
    m = _re.search(r"/images/I/([^./]+)", url or "")
    return f"https://m.media-amazon.com/images/I/{m.group(1)}._SL500_.jpg" if m else (url or "")


def parse_amazon_chart(page: str) -> list:
    """Top 10 from the Kindle Best Sellers page: rank, title, author, cover, asin, link."""
    starts = [m.start() for m in _re.finditer(r'id="gridItemRoot"', page)]
    out, seen = [], set()
    for i, s0 in enumerate(starts):
        chunk = page[s0: starts[i + 1] if i + 1 < len(starts) else s0 + 30000]
        am = _re.search(r'data-asin="([A-Z0-9]{10})"', chunk)
        if not am or am.group(1) in seen:
            continue
        asin = am.group(1)
        lines = [_amz_text(x) for x in _re.findall(
            r'<div[^>]*class="[^"]*p13n-sc-css-line-clamp[^"]*"[^>]*>(.*?)</div>', chunk, _re.S)]
        alt = _re.search(r'<img[^>]+alt="([^"]*)"', chunk)
        title = lines[0] if lines and lines[0] else _amz_text(alt.group(1) if alt else "")
        author = lines[1] if len(lines) > 1 else ""
        if not title:
            continue
        img = _re.search(r'<img[^>]+src="([^"]+)"', chunk)
        lm = _re.search(r'href="([^"]*?/dp/[A-Z0-9]{10}[^"]*)"', chunk)
        link = _html.unescape(lm.group(1)) if lm else f"/dp/{asin}"
        if link.startswith("/"):
            link = "https://www.amazon.com" + link
        rm = _re.search(r'zg-bdg-text">#(\d+)<', chunk)
        seen.add(asin)
        out.append({"rank": int(rm.group(1)) if rm else len(out) + 1, "title": title, "author": author,
                    "cover": _amz_big_cover(_html.unescape(img.group(1))) if img else "", "asin": asin, "link": link})
    out.sort(key=lambda b: b["rank"])
    return out[:10]


def _load_amazon_chart():
    try:
        saved = json.loads(AMAZON_CHART_FILE.read_text())
        if saved.get("books"):
            _amazon_chart.update(t=float(saved.get("t", 0)), books=saved["books"], source=saved.get("source", "amazon"))
    except (OSError, ValueError):
        pass


async def refresh_amazon_chart() -> bool:
    """Fetch and cache the Kindle Top 10. On a block or a changed page, keep the last good copy."""
    async with _amazon_lock:
        books, source = [], "amazon"
        status = None
        for attempt in range(4):     # Amazon sometimes answers with a bot-check page; retrying usually gets the real one
            try:
                async with httpx.AsyncClient(timeout=30, follow_redirects=True, headers=_AMZ_HEADERS) as c:
                    r = await c.get(AMAZON_CHART_URL)
                status = r.status_code
                if r.status_code == 200:
                    books = parse_amazon_chart(r.text)
            except (httpx.HTTPError, ValueError) as e:
                print(f"[readhaus] Amazon Kindle chart fetch failed: {type(e).__name__}", flush=True)
            if len(books) >= 5:
                break
            await asyncio.sleep(3 + attempt * 3)
        if len(books) < 5:
            print(f"[readhaus] Amazon Kindle chart unavailable (status {status}, parsed {len(books)})", flush=True)
            books = []
        if not books and get("nyt.api_key"):
            # Amazon blocked or changed: NYT Best Sellers (only if an NYT key is saved in settings)
            try:
                secs = await nyt_sections()
                nyt_books = [b for sec in secs[:1] for b in sec.get("books", [])][:10]
                if nyt_books:
                    books, source = nyt_books, "nyt"
            except Exception as e:  # noqa: BLE001
                print(f"[readhaus] NYT fallback for the Amazon chart failed: {type(e).__name__}", flush=True)
        if not books:
            _amazon_chart["tried"] = time.time()
            return False
        _amazon_chart.update(t=time.time(), books=books, source=source, tried=time.time())
        try:
            AMAZON_CHART_FILE.write_text(json.dumps({"t": _amazon_chart["t"], "source": source, "books": books}))
        except OSError:
            pass
        return True


async def _amazon_chart_loop():
    await asyncio.sleep(5)
    while True:
        if _amazon_chart.get("t", 0) < time.time() - AMAZON_REFRESH:
            try:
                await refresh_amazon_chart()
            except Exception as e:  # noqa: BLE001 - keep the loop alive
                print(f"[readhaus] Amazon chart refresh error: {type(e).__name__}", flush=True)
        await asyncio.sleep(1800)


async def amazon_chart_section() -> dict | None:
    if not _amazon_chart.get("books") and _amazon_chart.get("tried", 0) < time.time() - 600:
        try:
            await asyncio.wait_for(refresh_amazon_chart(), 20)
        except (asyncio.TimeoutError, Exception):  # noqa: BLE001
            pass
    books = _amazon_chart.get("books") or []
    if not books:
        return None
    if _amazon_chart.get("source") == "nyt":
        return {"title": "Top 10 on the NYT list", "note": "New York Times Best Sellers (Amazon chart unavailable)",
                "source": "nyt", "top10": True, "books": [dict(b, rank=i + 1) for i, b in enumerate(books[:10])]}
    out = []
    for i, b in enumerate(books[:10]):
        title = _clean_chart_title(b["title"])
        item = {"foreignId": f"amazon:{b['asin']}", "title": title, "author": b.get("author", ""), "year": "",
                "authorForeignId": "", "image": b.get("cover", ""), "state": "get", "rank": i + 1,
                "asin": b["asin"], "amazonUrl": b.get("link", "")}
        _meta[item["foreignId"]] = dict(item)
        out.append(item)
    return {"title": "Top 10 on Kindle", "note": "Kindle Best Sellers on Amazon right now",
            "source": "amazon", "top10": True, "books": out}


# ---- Amazon/Kindle covers, used only when Apple Books has no cover for a book
def _amazon_db():
    c = db()
    c.execute("create table if not exists amazon_book(key text primary key, cover text, asin text, checked real)")
    return c


def amazon_cached(title: str, author: str, queue: bool = True, asin: str = "") -> str:
    if not title:
        return ""
    k = _apple_key(title, author)
    with _amazon_db() as c:
        row = c.execute("select * from amazon_book where key=?", (k,)).fetchone()
    stale = not row or row["checked"] < time.time() - (30 if row["cover"] else 7) * 86400
    if stale and queue and k not in _amazon_seen:
        _amazon_seen.add(k)
        _amazon_q.append((k, title, author, asin or ""))
    return row["cover"] if row and row["cover"] else ""


def _isbn10(x: str) -> str:
    """ISBN-10 (or an ISBN-13 starting 978 converted to ISBN-10); '' if it isn't one."""
    x = _re.sub(r"[^0-9Xx]", "", x or "").upper()
    if len(x) == 10:
        return x
    if len(x) == 13 and x.startswith("978"):
        core = x[3:12]
        chk = (11 - sum((10 - i) * int(d) for i, d in enumerate(core)) % 11) % 11
        return core + ("X" if chk == 10 else str(chk))
    return ""


async def _amazon_p_cover(c: httpx.AsyncClient, ident: str) -> str:
    """Amazon's public cover image for an ASIN or ISBN-10. Missing images come back as a tiny GIF."""
    if not ident:
        return ""
    url = f"https://m.media-amazon.com/images/P/{ident}.01.LZZZZZZZ.jpg"
    try:
        r = await c.get(url)
    except httpx.HTTPError:
        return ""
    if r.status_code == 200 and (r.headers.get("content-type") or "").startswith("image/jpeg") and len(r.content) > 3000:
        return url
    return ""


async def _ol_isbns(title: str, author: str) -> list:
    """ISBN-10s for this book from Open Library (public, no key), best title match first."""
    try:
        async with httpx.AsyncClient(timeout=20, headers=OL_HEADERS) as c:
            r = await c.get("https://openlibrary.org/search.json", params={
                "title": _main_title(title), "author": author or "", "fields": "title,author_name,isbn", "limit": 5})
        docs = r.json().get("docs", []) if r.status_code == 200 else []
    except (httpx.HTTPError, ValueError):
        return []
    want, last = _main_title(title), (author or "").lower().split(" ")[-1]
    out = []
    if not any(d.get("isbn") for d in docs):
        # Some Open Library records carry no ISBNs; the shorter main title usually finds editions that do
        short = " ".join(want.split()[:3])
        try:
            async with httpx.AsyncClient(timeout=20, headers=OL_HEADERS) as c:
                r = await c.get("https://openlibrary.org/search.json", params={
                    "title": short, "author": author or "", "fields": "title,author_name,isbn", "limit": 5})
            docs = docs + (r.json().get("docs", []) if r.status_code == 200 else [])
        except (httpx.HTTPError, ValueError):
            pass

    def same(dt: str) -> bool:
        dt = _main_title(dt)
        if not dt or not want:
            return False
        # "The Hobbit or There and Back Again" vs Open Library's "The Hobbit"
        return dt == want or (len(dt) >= 6 and want.startswith(dt + " ")) or (len(want) >= 6 and dt.startswith(want + " "))
    docs = sorted(docs, key=lambda d: _main_title(d.get("title", "")) != want)
    for d in docs:
        if not same(d.get("title", "")):
            continue
        if last and not any(last in (n or "").lower() for n in d.get("author_name") or []):
            continue
        for i in d.get("isbn") or []:
            i10 = _isbn10(i)
            if i10 and i10 not in out:
                out.append(i10)
    return out[:6]


async def amazon_lookup(title: str, author: str, asin: str = "", isbn: str = "") -> str:
    """Amazon/Kindle cover for a book Apple Books doesn't have.
    Uses Amazon's public cover-image service by ASIN (Bindery knows it for library books) or by ISBN-10
    (from the cached Kindle chart, or looked up on Open Library). Amazon's search pages often answer 503
    to servers, so they are only a last resort. Result is cached in amazon_book, like apple_book."""
    k = _apple_key(title, author)
    cover, found = "", ""
    ids = []
    if asin and _re.fullmatch(r"[A-Z0-9]{10}", asin.upper()):
        ids.append(asin.upper())
    if isbn and _isbn10(isbn):
        ids.append(_isbn10(isbn))
    want, last = _apple_key(_clean_chart_title(title), author), None
    for b in _amazon_chart.get("books") or []:
        if isinstance(b, dict) and b.get("asin") and _apple_key(_clean_chart_title(b.get("title", "")), b.get("author", "")) == want:
            ids.append(b["asin"])
            if b.get("cover"):
                cover, found = b["cover"], b["asin"]
    async with _amazon_lock_fetch:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers=_AMZ_HEADERS) as c:
            if not cover:
                for i in ids:
                    cover = await _amazon_p_cover(c, i)
                    if cover:
                        found = i
                        break
            if not cover:
                for i in await _ol_isbns(title, author):
                    cover = await _amazon_p_cover(c, i)
                    if cover:
                        found = i
                        break
            if not cover:   # last resort: Amazon's public Kindle search (often blocked for servers)
                try:
                    r = await c.get("https://www.amazon.com/s", params={
                        "k": f"{_main_title(title)} {author}".strip(), "i": "digital-text"})
                    if r.status_code == 200 and "s-search-result" in r.text:
                        cover, found = _parse_amazon_search(r.text, title, author)
                except httpx.HTTPError:
                    pass
    with _amazon_db() as c:
        c.execute("insert or replace into amazon_book values (?,?,?,?)", (k, cover, found, time.time()))
    return cover


async def _amazon_worker():
    while True:
        await asyncio.sleep(2)
        while _amazon_q:
            k, t, a, asin = _amazon_q.pop(0)
            try:
                await amazon_lookup(t, a, asin)
            except Exception:  # noqa: BLE001
                pass
            _amazon_seen.discard(k)


# ---------------------------------------------------------------- Apple Books genre charts (Genres tab)
APPLE_GENRES = {
    9032: "Mysteries & Thrillers", 9003: "Romance", 9020: "Sci-Fi & Fantasy", 9031: "Fiction & Literature",
    9008: "Biographies & Memoirs", 9010: "Children & Teens", 9015: "History", 9002: "Nonfiction",
    9026: "Comics & Graphic Novels", 9009: "Business & Personal Finance", 9025: "Health, Mind & Body",
    9018: "Religion & Spirituality", 9019: "Science & Nature", 9028: "Cookbooks, Food & Wine", 9030: "Parenting",
    9012: "Humor", 9004: "Travel & Adventure", 9034: "Politics & Current Events", 9007: "Arts & Entertainment",
    9024: "Lifestyle & Home", 9027: "Computers & Internet", 9029: "Professional & Technical", 9033: "Reference",
    10120: "Social Science", 10085: "Mathematics",
}
_genres: dict = {}
_genres_lock = asyncio.Lock()
GENRES_FILE = DATA / "genres.json"


def _strip_html(t: str) -> str:
    t = _re.sub(r"<br\s*/?>|</p>", "\n", t or "")
    return _html.unescape(_re.sub(r"<[^>]+>", "", t)).strip()


async def apple_genre_chart(gid: int) -> list:
    cc = get("apple.country") or "us"
    async with httpx.AsyncClient(timeout=25, follow_redirects=True) as c:
        r = await c.get(f"https://itunes.apple.com/{cc}/rss/toppaidebooks/limit=24/genre={gid}/json")
    entries = (r.json().get("feed") or {}).get("entry") or [] if r.status_code == 200 else []
    entries = entries if isinstance(entries, list) else [entries]
    out = []
    for n, e in enumerate(entries):
        try:
            fid = f"apple:{e['id']['attributes']['im:id']}"
            imgs = e.get("im:image") or []
            names = [x.strip() for x in _re.split(r"\s*&\s*|,\s*", (e.get("im:artist") or {}).get("label", "")) if x.strip()]
            item = {"foreignId": fid, "title": _clean_chart_title((e.get("im:name") or {}).get("label", "")),
                    "author": names[0] if names else "", "authors": names,
                    "year": ((e.get("im:releaseDate") or {}).get("label") or "")[:4],
                    "image": _apple_art(imgs[-1]["label"]) if imgs else "", "authorForeignId": "", "state": "get",
                    "rank": n + 1 if n < 10 else None}
        except (KeyError, TypeError, IndexError):
            continue
        _meta[fid] = dict(item, description=_strip_html((e.get("summary") or {}).get("label", "")))
        out.append(item)
    return out


def _load_genres():
    try:
        saved = json.loads(GENRES_FILE.read_text())
        _genres.update(t=float(saved.get("t", 0)), data=saved.get("data") or {})
        for books in _genres["data"].values():
            for b in books:
                _meta.setdefault(b["foreignId"], b)
    except (OSError, ValueError):
        pass


def genre_ids() -> list:
    ids_ = []
    for x in (get("apple.genres") or "").split(","):
        try:
            if int(x) in APPLE_GENRES:
                ids_.append(int(x))
        except ValueError:
            pass
    return ids_


async def refresh_genres():
    if _genres_lock.locked():
        return
    async with _genres_lock:
        data = dict(_genres.get("data") or {})
        ok = 0
        for gid in genre_ids():
            try:
                books = await apple_genre_chart(gid)
            except (httpx.HTTPError, ValueError):
                books = []
            if books:
                data[str(gid)] = books           # a failed genre keeps its last good list
                ok += 1
            await asyncio.sleep(1)               # be gentle with Apple
        _genres.update(t=time.time() - (0 if ok else 5.5 * 3600), data=data)
        try:
            GENRES_FILE.write_text(json.dumps({"t": _genres["t"], "data": data}))
        except OSError:
            pass


@app.get("/api/genres")
async def genres(req: Request):
    current(req)
    wanted = genre_ids()
    have = _genres.get("data") or {}
    if any(str(g) not in have for g in wanted) and not _genres_lock.locked():
        if not have:
            await refresh_genres()               # first visit ever: wait for it once
            have = _genres.get("data") or {}
        else:
            asyncio.create_task(refresh_genres())
    elif _genres.get("t", 0) < time.time() - 6 * 3600 and not _genres_lock.locked():
        asyncio.create_task(refresh_genres())
    out = [{"id": g, "title": APPLE_GENRES[g], "source": "apple", "note": "Top paid on Apple Books",
            "books": apple_covers([dict(b) for b in have.get(str(g), [])])} for g in wanted]
    await mark_library([b for x in out for b in x["books"]])
    return {"genres": [x for x in out if x["books"]], "loading": any(not x["books"] for x in out)}


@app.get("/api/live")
async def live(req: Request):
    """Lightweight state for every book in the library, used to update cards while downloads run."""
    current(req)
    idx = _lib_idx
    if "fid" not in idx:
        try:
            idx = await asyncio.wait_for(asyncio.shield(_lib_task(3)), 5)
        except asyncio.TimeoutError:
            return {"books": []}
    elif idx.get("t", 0) < time.time() - 3:
        _lib_task(3)                     # answers right away; the next poll gets the newer numbers
    return {"books": [{"foreignId": f, **st} for f, st in idx.get("fid", {}).items()]}


@app.get("/api/genres/all")
async def genres_all(req: Request):
    admin(req)
    return [{"id": k, "name": v} for k, v in APPLE_GENRES.items()]


def _main_title(t: str) -> str:
    """'Challenger: A True Story of Heroism...' -> 'challenger' (drops subtitles and series in brackets)."""
    return _norm(_re.split(r"[:(\[]| - ", t or "")[0])


async def hc_find(title: str, names: list) -> dict | None:
    """Match a book to Hardcover by title + any author (cached). Returns a slim book or None."""
    if not title:
        return None
    mk = f"chart2|{_apple_key(title, names[0] if names else '')}"
    with _apple_db() as c:
        c.execute("create table if not exists hc_match(key text primary key, data text, checked real)")
        m = c.execute("select * from hc_match where key=?", (mk,)).fetchone()
    if m and m["checked"] > time.time() - (30 if m["data"] else 1) * 86400:
        return json.loads(m["data"]) if m["data"] else None
    if not hc_ok():
        return None
    main_t = _main_title(title)
    lasts = [n.lower().split(" ")[-1] for n in names if n] or [""]

    def pick(hits):
        def by(h):
            return any(ln in (n or "").lower() for n in h.get("author_names") or [] for ln in lasts)
        exact = [h for h in hits if h.get("slug") and by(h) and _norm(h.get("title", "")) == _norm(title)]
        main = [h for h in hits if h.get("slug") and by(h) and _main_title(h.get("title", "")) == main_t]
        return (exact or main or [None])[0]

    h = None
    for qq in (f"{main_t} {names[0] if names else ''}", main_t):   # with the author, then the title alone
        qq = qq.replace('"', " ").replace("\\", " ")
        d = await hc_safe(f'query {{ search(query: "{qq}", query_type: "Book", per_page: 10, page: 1) {{ results }} }}')
        if d is None:
            return None          # Hardcover busy: don't remember a miss
        h = pick([x["document"] for x in ((((d or {}).get("search") or {}).get("results") or {}).get("hits") or [])])
        if h:
            break
    item = {"foreignId": f"hc:{h['slug']}", "title": h.get("title") or title,
            "author": (h.get("author_names") or names or [""])[0], "year": str(h.get("release_year") or ""),
            "authorForeignId": ""} if h else None
    with _apple_db() as c:
        c.execute("insert or replace into hc_match values (?,?,?)", (mk, json.dumps(item) if item else "", time.time()))
    return item


# ---------------------------------------------------------------- "already in the library" for any shelf
_lib_idx: dict = {}


_lib_lock = asyncio.Lock()


async def lib_index(max_age: float = 20) -> dict:
    """foreignId -> library state, plus title+author -> state (for Apple/NYT books).
    One refresh at a time; if Bindery is slow (busy adding an author), pages use the last copy."""
    if _lib_idx.get("t", 0) > time.time() - max_age:
        return _lib_idx
    if _lib_lock.locked() and "fid" in _lib_idx:
        return _lib_idx
    async with _lib_lock:
        if _lib_idx.get("t", 0) > time.time() - max_age:
            return _lib_idx
        try:
            qm, books = await asyncio.wait_for(asyncio.gather(queue_map(), bindery_all_books()), 60)
        except (HTTPException, asyncio.TimeoutError, httpx.HTTPError):
            _lib_idx["t"] = time.time() - max_age + 5          # try again in a few seconds
            return _lib_idx if "fid" in _lib_idx else {"fid": {}, "key": {}}
        return _build_lib_index(qm, books)


_lib_bg: list = [None]


def _lib_task(max_age: float = 20):
    """One background refresh of the library index at a time."""
    if _lib_bg[0] is None or _lib_bg[0].done():
        _lib_bg[0] = asyncio.create_task(lib_index(max_age))
    return _lib_bg[0]


async def _lib_loop():
    while True:
        try:
            await lib_index()
        except Exception as e:  # noqa: BLE001 - keep the loop alive
            print("[readhaus] library check failed:", e)
        await asyncio.sleep(20)


def _build_lib_index(qm, books) -> dict:
    fid, key = {}, {}
    items = (books or {}).get("items", [])
    mine = []
    for b in items:
        sb = slim_book(b, qm)
        if sb["state"] == "get":
            continue
        mine.append(sb)
        st = {"id": sb["id"], "libraryId": sb["id"], "state": sb["state"], "progress": sb["progress"]}
        if b.get("foreignBookId"):
            fid[b["foreignBookId"]] = st
        key[_apple_key(sb["title"], sb["author"])] = st
    try:
        for sb in merge_calibre(mine, items)[len(mine):]:
            st = {"id": sb["id"], "libraryId": sb["id"], "state": "ready", "progress": 0}
            fid[sb["foreignId"]] = st
            key.setdefault(_apple_key(sb["title"], sb["author"]), st)
    except Exception as e:  # noqa: BLE001 - the Calibre library is optional
        print("[readhaus] Calibre library check failed:", e, flush=True)
    _lib_idx.clear()
    _lib_idx.update(t=time.time(), fid=fid, key=key)
    return _lib_idx


async def mark_library(items: list) -> list:
    """Give shelf books their real state (Read / Downloading / Waiting) instead of 'Get book'."""
    if not bindery_ready() or not items:
        return items
    idx = _lib_idx
    if "fid" not in idx:                                   # very first page after a restart: wait briefly
        try:
            idx = await asyncio.wait_for(asyncio.shield(_lib_task()), 2)
        except asyncio.TimeoutError:
            return items
    elif idx.get("t", 0) < time.time() - 20:
        _lib_task()                                        # refresh in the background; pages never wait
    for it in items:
        st = idx.get("fid", {}).get(it.get("foreignId")) or idx.get("key", {}).get(_apple_key(it.get("title", ""), it.get("author", "")))
        if st:
            it.update(st)
    return items


DISCOVER_FILE = DATA / "discover.json"
_discover_lock = asyncio.Lock()


def _load_discover_cache():
    try:
        saved = json.loads(DISCOVER_FILE.read_text())
        if saved.get("data", {}).get("sections"):
            _cache.update(t=float(saved.get("t", 0)), data=saved["data"])
            for sec in saved["data"]["sections"]:
                for b in sec["books"]:
                    if str(b.get("foreignId", "")).startswith(("apple:", "nyt:", "amazon:")):
                        _meta.setdefault(b["foreignId"], b)
    except (OSError, ValueError):
        pass


async def refresh_discover() -> dict | None:
    """Rebuild Discover once at a time, keep it in memory and on disk (so restarts stay instant)."""
    if _discover_lock.locked():
        async with _discover_lock:
            return _cache.get("data")
    async with _discover_lock:
        try:
            data, fresh_for = await build_discover()
        except (httpx.HTTPError, ValueError):
            if _cache.get("data"):
                _cache["t"] = time.time() - 5.5 * 3600      # keep the saved shelves, try again in 30 minutes
                return _cache["data"]
            raise HTTPException(503, "Hardcover is busy right now - try again in a minute.")
        old = _cache.get("data") or {}
        prev = {sec["title"]: sec for sec in old.get("sections", [])}
        missing = 0
        for i, sec in enumerate(data["sections"]):
            if not sec["books"]:
                missing += 1
                if prev.get(sec["title"], {}).get("books"):
                    data["sections"][i] = prev[sec["title"]]        # keep the last good version of this shelf
        # Apple's chart didn't come back this time: keep the last Apple Top 10 rather than switching lists
        if flag("apple.charts") and data["sections"] and prev.get("Top 10 this week", {}).get("source") == "apple" \
                and data["sections"][0].get("title") == "Top 10 this week" and data["sections"][0].get("source") != "apple":
            data["sections"][0] = prev["Top 10 this week"]
            missing += 1
        if not data.get("authors") and old.get("authors"):
            data["authors"], missing = old["authors"], missing + 1
        if missing:
            fresh_for = 300                                            # something came back empty: retry in 5 minutes
        if any(sec["books"] for sec in data["sections"]):
            _cache.update(t=time.time() - (6 * 3600 - fresh_for), data=data)
            try:
                DISCOVER_FILE.write_text(json.dumps({"t": _cache["t"], "data": data}))
            except OSError:
                pass
        return data


@app.get("/api/discover")
async def discover(req: Request):
    current(req)
    if _cache.get("data"):
        if _cache.get("t", 0) < time.time() - 6 * 3600 and not _discover_lock.locked():
            asyncio.create_task(refresh_discover())      # serve the saved shelves now, refresh in the background
        return await _with_amazon_chart(await _with_covers(_cache["data"]))
    return await _with_amazon_chart(await _with_covers(await refresh_discover() or {"sections": [], "authors": []}))


async def _with_amazon_chart(data: dict) -> dict:
    """Put the Amazon Kindle Top 10 beside the Apple Top 10 (right after it)."""
    try:
        sec = await amazon_chart_section()
    except Exception as e:  # noqa: BLE001
        print(f"[readhaus] Amazon chart section error: {type(e).__name__}", flush=True)
        sec = None
    if not sec:
        return data
    sections = [s for s in data.get("sections", []) if s.get("source") != "amazon" or not s.get("amazonChart")]
    sec["amazonChart"] = True
    pos = next((i + 1 for i, s in enumerate(sections) if s.get("top10")), 0)
    sections.insert(pos, sec)
    return {**data, "sections": sections}


async def _with_covers(data: dict) -> dict:
    out = {**data, "sections": [{**sec, "books": apple_covers([dict(b) for b in sec["books"]])} for sec in data["sections"]]}
    await mark_library([b for sec in out["sections"] for b in sec["books"]])
    return out


async def build_discover() -> tuple[dict, int]:
    """Returns (data, seconds it stays fresh)."""
    nyt, me = await asyncio.gather(nyt_sections(), hc_safe("query { me { username } }") if hc_ok() else asyncio.sleep(0))
    if not hc_ok() or me is None:
        if not flag("metadata.fallback"):
            raise HTTPException(503, "Book discovery needs a Hardcover token. An admin can add one in Settings.")
        data = await ol_discover()
        if not nyt and data["sections"] and data["sections"][0]["title"] == "Trending this week":
            sec = data["sections"][0]
            data["sections"].insert(0, {"title": "Top 10 this week", "note": "Most-read on Open Library this week",
                                        "source": "openlibrary", "top10": True,
                                        "books": [dict(b, rank=i + 1) for i, b in enumerate(sec["books"][:10])]})
            sec["books"] = sec["books"][10:] or sec["books"]
        data["sections"] = nyt[:1] + data["sections"][:1] + nyt[1:] + data["sections"][1:]
        return data, 3600          # retry Hardcover within the hour
    today = dt.date.today()

    async def ids_for(days, limit):
        r = await hc(f'query {{ books_trending(from: "{today - dt.timedelta(days=days)}", to: "{today}", '
                     f'limit: {limit}, offset: 0) {{ ids }} }}')
        return r.get("books_trending", {}).get("ids", [])

    async def books_for(ids_):
        if not ids_:
            return []
        bs = (await hc(f"query {{ books(where: {{id: {{_in: {ids_}}}}}) {{ {BOOK_FIELDS} }} }}")).get("books", [])
        bs.sort(key=lambda b: ids_.index(b["id"]) if b["id"] in ids_ else 999)
        return bs

    async def nothing():
        return []

    async def apple_chart():
        if nyt or not flag("apple.charts"):
            return []
        try:
            return await apple_top10()
        except (httpx.HTTPError, ValueError) as e:
            print(f"[readhaus] Apple Books chart unavailable: {type(e).__name__}: {e}", flush=True)
            return []

    apple_top, month_ids, week_ids, new_r, classics_r, authors_r = await asyncio.gather(
        apple_chart(), ids_for(30, 30), ids_for(7, 25) if not nyt else nothing(),
        hc(f"query {{ books(order_by: {{users_read_count: desc}}, limit: 24, "
           f"where: {{release_year: {{_gte: {today.year - 1}}}}}) {{ {BOOK_FIELDS} }} }}"),
        hc(f"query {{ books(order_by: {{users_read_count: desc}}, limit: 24) {{ {BOOK_FIELDS} }} }}"),
        hc("query { authors(order_by: {users_count: desc}, limit: 24) { name slug books_count image { url } } }"))
    trending, pb = await asyncio.gather(books_for(month_ids), books_for(week_ids))
    new, classics, authors = new_r.get("books", []), classics_r.get("books", []), authors_r.get("authors", [])
    popular = []
    top_note = "Most-read on Hardcover this week"
    if len(apple_top) >= 5:      # "Top 10": Apple Books Top Paid chart
        popular, top_note, pb = apple_top, "Top paid on Apple Books right now", []
        seen = {b["foreignId"] for b in popular}
        trending = [b for b in trending if f"hc:{b.get('slug')}" not in seen] or trending
    if pb:   # fallback "Top 10": a ranked best-seller-style shelf from Hardcover's last 7 days
        popular = [dict(hc_book(b), rank=i + 1) for i, b in enumerate([b for b in pb if b.get("slug")][:10])]
        seen = {b["foreignId"] for b in popular}
        trending = [b for b in trending if f"hc:{b.get('slug')}" not in seen] or trending
    hcs_ = [
        {"title": "Trending this month", "books": [hc_book(b) for b in trending if b.get("slug")][:24], "source": "hardcover"},
        {"title": "Popular new releases", "books": [hc_book(b) for b in new if b.get("slug")], "source": "hardcover"},
        {"title": "All-time favorites", "books": [hc_book(b) for b in classics if b.get("slug")], "source": "hardcover"},
    ]
    if popular:
        nyt = [{"title": "Top 10 this week", "books": popular, "source": "apple" if apple_top else "hardcover",
                "top10": True, "note": top_note}]
    data = {"sections": nyt[:1] + hcs_[:1] + hcs_[1:2] + nyt[1:] + hcs_[2:], "authors": [{"foreignId": f"hc:{a['slug']}", "name": a["name"], "books": a.get("books_count"),
                    "image": (a.get("image") or {}).get("url", "")} for a in authors if a.get("slug")]}
    return data, 6 * 3600


# ---------------------------------------------------------------- search & authors
@app.get("/api/search")
async def search(req: Request, q: str):
    current(req)
    if use_fallback():
        return await ol_search_lib(q)
    try:
        return await hc_search(q)
    except HTTPException as e:
        if e.status_code != 503 or not flag("metadata.fallback"):
            raise
        _hc_down["t"] = time.time()
        return await ol_search_lib(q)


async def ol_search_lib(q: str) -> dict:
    try:
        res = await ol_search(q)
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Couldn't reach Open Library")
    try:
        books = await bindery_all_books()
        lib = {((b.get("title") or "").lower(), ((b.get("author") or {}).get("authorName") or "").lower()): b
               for b in (books or {}).get("items", [])}
        for b in res["books"]:
            lb = lib.get((b["title"].lower(), b["author"].lower()))
            if lb:
                b.update(id=lb["id"], libraryId=lb["id"], state=slim_book(lb, {})["state"])
    except HTTPException:
        pass
    return res


async def hc_search(q: str) -> dict:
    qq = q.replace('"', " ").replace("\\", " ")

    async def hcs(kind: str, n: int):
        d = await hc(f'query {{ search(query: "{qq}", query_type: "{kind}", per_page: {n}, page: 1) {{ results }} }}')
        return [h["document"] for h in (((d.get("search") or {}).get("results") or {}).get("hits") or [])]
    lib = {}
    try:
        books = await bindery_all_books()
        lib = {b["foreignBookId"]: b for b in (books or {}).get("items", [])}
    except HTTPException:
        pass
    words = [w for w in q.lower().split() if len(w) > 2]
    out_a = [{"foreignId": f"hc:{a['slug']}", "name": a["name"], "image": (a.get("image") or {}).get("url", ""),
              "books": a.get("books_count")} for a in await hcs("Author", 8)
             if a.get("slug") and any(w in a["name"].lower() for w in words)]
    out_b = []
    for b in await hcs("Book", 24):
        if not b.get("slug"):
            continue
        fid = f"hc:{b['slug']}"
        lb = lib.get(fid) or {}
        out_b.append({"foreignId": fid, "title": b.get("title"), "libraryId": lb.get("id"), "id": lb.get("id"),
                      "state": slim_book(lb, {})["state"] if lb else "get",
                      "author": ", ".join((b.get("author_names") or [])[:1]),
                      "image": (b.get("image") or {}).get("url", ""), "year": str(b.get("release_year") or "")})
    return {"authors": out_a[:6], "books": out_b}


async def library_authors() -> list:
    a = await bx("GET", "/author")
    return a if isinstance(a, list) else (a or {}).get("items", [])


@app.get("/api/authors")
async def authors(req: Request):
    current(req)
    return sorted([{"id": x["id"], "name": x["authorName"], "image": img(x.get("imageUrl", "")),
                    "following": x.get("monitorNewItems") == "all"} for x in await library_authors()],
                  key=lambda x: x["name"])


@app.post("/api/authors")
async def add_author(req: Request):
    current(req)
    b = await req.json()
    return {"id": await ensure_author(b["name"], b.get("foreignId", ""))}


_author_locks: dict = {}


async def ensure_author(name: str, fid: str = "") -> int:
    """The Bindery id of this author, adding them (not following new books) if they aren't in the library yet.
    Two quick clicks on the same author wait for each other instead of adding the author twice."""
    lock = _author_locks.setdefault(name.lower(), asyncio.Lock())
    async with lock:
        return await _ensure_author(name, fid)


async def _ensure_author(name: str, fid: str = "") -> int:
    for x in await library_authors():
        if (fid and x["foreignAuthorId"] == fid) or x["authorName"].lower() == name.lower():
            return x["id"]
    if not fid.startswith("hc:"):   # Open Library / NYT / unknown: find the same author in Bindery's catalogue
        found = await bx("GET", "/search/author", params={"term": name}) or []
        found = found if isinstance(found, list) else found.get("results", [])
        match = next((x for x in found if (x.get("authorName") or x.get("name") or "").lower() == name.lower()), None)
        if not match:
            raise HTTPException(404, f"Couldn't find {name} in Bindery's catalogue")
        fid = match.get("foreignAuthorId") or match.get("foreignId")
        for x in await library_authors():
            if x["foreignAuthorId"] == fid:
                return x["id"]
    i = await ids()
    try:
        r = await bx("POST", "/author", json={"foreignAuthorId": fid, "authorName": name,
                                              "monitored": True, "searchOnAdd": False, "monitorNewItems": "none",
                                              "rootFolderId": i["root_folder_id"], "qualityProfileId": i["quality_profile_id"],
                                              "metadataProfileId": i["metadata_profile_id"]})
    except HTTPException as e:
        if str(e.detail).startswith("author-exists:"):      # Bindery already has this author (maybe under another name)
            aid = str(e.detail).split(":", 1)[1]
            if aid.isdigit():
                return int(aid)
            for x in await library_authors():
                if x["authorName"].lower() == name.lower():
                    return x["id"]
        raise
    return r["id"]


@app.get("/api/authors/{aid}")
async def author(req: Request, aid: int):
    current(req)
    a = await bx("GET", f"/author/{aid}")
    books = await bindery_all_books({"authorId": aid})
    qm = await queue_map()
    items = [slim_book(b, qm) for b in (books or {}).get("items", []) if not b.get("excluded")]
    items.sort(key=lambda b: (b["year"] or "0000"), reverse=True)
    apple_covers(items)
    return {"id": a["id"], "name": a["authorName"], "image": img(a.get("imageUrl", "")),
            "bio": (a.get("description") or "")[:700], "following": a.get("monitorNewItems") == "all",
            "loading": not items and not (a.get("lastSync") or {}).get("completedAt"), "books": items}


@app.put("/api/authors/{aid}/follow")
async def follow(req: Request, aid: int):
    current(req)
    on = (await req.json()).get("following", True)
    a = await bx("GET", f"/author/{aid}")
    a.pop("lastSync", None)
    a.update(monitored=True, monitorNewItems="all" if on else "none")
    await bx("PUT", f"/author/{aid}", json=a)
    return {"following": on}


async def enrich(items: list[dict]):
    """Add genres (and a rating when Bindery has none) from Hardcover, cached in the database."""
    import json
    with db() as c:
        c.execute("create table if not exists book_extra(foreign_id text primary key, genres text, rating real, "
                  "ratings integer, fetched_at real)")
        rows = {r["foreign_id"]: r for r in c.execute("select * from book_extra")}
    stale = time.time() - 30 * 86400
    need = [i["foreignId"][3:] for i in items if i["foreignId"].startswith("hc:")
            and (i["foreignId"] not in rows or rows[i["foreignId"]]["fetched_at"] < stale)]
    if need and get("hardcover.token"):
        for chunk in [need[n:n + 100] for n in range(0, len(need), 100)]:
            slugs = ", ".join('"' + s.replace('"', "") + '"' for s in chunk)
            try:
                d = await hc(f"query {{ books(where: {{slug: {{_in: [{slugs}]}}}}) {{ slug rating ratings_count cached_tags }} }}")
            except HTTPException:
                break
            with db() as c:
                for hb in d.get("books") or []:
                    tags = (hb.get("cached_tags") or {}).get("Genre") or []
                    genres = [g["tag"] for g in tags[:5] if isinstance(g, dict) and g.get("tag")]
                    c.execute("insert or replace into book_extra values (?,?,?,?,?)",
                              (f"hc:{hb['slug']}", json.dumps(genres), hb.get("rating"), hb.get("ratings_count") or 0,
                               time.time()))
                for s in chunk:  # remember misses too, so we don't ask again every time
                    c.execute("insert or ignore into book_extra values (?,?,?,?,?)", (f"hc:{s}", "[]", None, 0, time.time()))
        with db() as c:
            rows = {r["foreign_id"]: r for r in c.execute("select * from book_extra")}
    for i in items:
        r = rows.get(i["foreignId"])
        if r:
            i["genres"] = i["genres"] or json.loads(r["genres"] or "[]")
            if not i["rating"] and r["rating"]:
                i["rating"], i["ratings"] = round(r["rating"], 1), r["ratings"] or 0


# ---------------------------------------------------------------- Calibre-Web / Calibre library
# Books added through Calibre-Web (for example dropped into its ingest folder) live in a Calibre
# library. When that library is mounted here (read-only is fine), Readhaus lists its books in
# My Books next to Bindery's, leaving out books Bindery already has.
CALIBRE_DIR = Path(os.environ.get("CALIBRE_LIBRARY_DIR", "/calibre-library"))
CALIBRE_ID_BASE = 1_000_000_000          # Readhaus id for Calibre book N is -(CALIBRE_ID_BASE + N)
CALIBRE_FORMATS = ["EPUB", "KEPUB", "AZW3", "MOBI", "PDF", "AZW", "FB2", "CBZ", "TXT"]
_calibre: dict = {"sig": None, "books": [], "checked": 0.0}
_calibre_lock = __import__("threading").Lock()


def is_calibre_id(bid) -> bool:
    try:
        return int(bid) <= -CALIBRE_ID_BASE
    except (TypeError, ValueError):
        return False


def _calibre_sig():
    sig = []
    for name in ("metadata.db", "metadata.db-wal"):
        try:
            st = (CALIBRE_DIR / name).stat()
            sig.append((st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append(None)
    return tuple(sig) if sig[0] else None


def _calibre_connect():
    """Open metadata.db read-only. If SQLite can't use the write-ahead log on a read-only mount,
    open the main file as immutable and replay a copy of the log ourselves."""
    src = CALIBRE_DIR / "metadata.db"
    try:
        c = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=5)
        c.execute("select count(*) from books").fetchone()
        return c, None
    except sqlite3.Error:
        pass
    import shutil, tempfile
    tmp = Path(tempfile.mkdtemp(prefix="readhaus-calibre-"))
    shutil.copy2(src, tmp / "metadata.db")
    wal = CALIBRE_DIR / "metadata.db-wal"
    if wal.exists():
        shutil.copy2(wal, tmp / "metadata.db-wal")
    c = sqlite3.connect(tmp / "metadata.db", timeout=5)
    c.execute("select count(*) from books").fetchone()      # checkpoints the copied log into the copy
    c.close()
    c = sqlite3.connect(f"file:{tmp / 'metadata.db'}?mode=ro&immutable=1", uri=True)
    return c, tmp


def _calibre_author(names: str) -> str:
    """Calibre stores 'Last| First' and joins several authors with ' & '."""
    out = []
    for a in (names or "").split(" & "):
        a = a.strip()
        if "|" in a:
            last, first = [x.strip() for x in a.split("|", 1)]
            a = f"{first} {last}".strip()
        if a:
            out.append(a)
    return " & ".join(out)


def _read_calibre() -> list[dict]:
    c, tmp = _calibre_connect()
    try:
        c.row_factory = sqlite3.Row
        rows = c.execute("""
            select b.id, b.title, b.path, b.has_cover, b.timestamp, b.pubdate, b.series_index,
                   (select group_concat(a.name, ' & ') from books_authors_link l join authors a on a.id=l.author
                      where l.book=b.id) as authors,
                   (select group_concat(s.name) from books_series_link l join series s on s.id=l.series
                      where l.book=b.id) as series,
                   (select text from comments m where m.book=b.id) as description
            from books b order by b.id""").fetchall()
        files: dict = {}
        for d in c.execute("select book, format, name from data"):
            files.setdefault(d["book"], {})[d["format"].upper()] = d["name"]
        ids: dict = {}
        for i in c.execute("select book, type, val from identifiers"):
            ids.setdefault(i["book"], {})[(i["type"] or "").lower()] = i["val"]
    finally:
        c.close()
        if tmp:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
    out = []
    root = CALIBRE_DIR.resolve()
    for r in rows:
        folder = (CALIBRE_DIR / (r["path"] or "")).resolve()
        try:
            folder.relative_to(root)
        except ValueError:
            continue
        avail = {}
        for fmt, name in (files.get(r["id"]) or {}).items():
            p = folder / f"{name}.{fmt.lower()}"
            if p.is_file():
                avail[fmt] = p
        if not avail:
            continue                                   # no readable file (still being imported, or removed)
        ident = ids.get(r["id"]) or {}
        isbn = _isbn10(ident.get("isbn", ""))
        asin = ident.get("amazon", "") or ""
        if not asin and _re.fullmatch(r"B[0-9A-Z]{9}", ident.get("mobi-asin", "") or ""):
            asin = ident["mobi-asin"]
        cover = folder / "cover.jpg"
        pub = (r["pubdate"] or "")[:4]
        author = _calibre_author(r["authors"] or "")
        if author.lower() == "unknown":
            author = ""
        out.append({
            "cid": r["id"], "title": r["title"] or "", "author": author,
            "added": (r["timestamp"] or "").replace(" ", "T"), "year": pub if pub and pub != "0101" else "",
            "series": (f"{r['series']} #{r['series_index']:g}" if r["series"] else ""),
            "description": _strip_html(r["description"] or ""), "isbn": isbn, "asin": asin,
            "files": avail, "cover": cover if r["has_cover"] and cover.is_file() else None,
        })
    return out


def calibre_books() -> list[dict]:
    """All books in the Calibre library, cached until metadata.db (or its log) changes.
    The files are only stat'ed at most every 5 seconds."""
    if not (CALIBRE_DIR / "metadata.db").is_file():
        return []
    now = time.time()
    if _calibre["sig"] is not None and now - _calibre["checked"] < 5:
        return _calibre["books"]
    with _calibre_lock:
        sig = _calibre_sig()
        _calibre["checked"] = now
        if sig == _calibre["sig"]:
            return _calibre["books"]
        try:
            books = _read_calibre()
        except (sqlite3.Error, OSError) as e:
            print("[readhaus] couldn't read the Calibre library:", e, flush=True)
            return _calibre["books"]
        _calibre.update(sig=sig, books=books)
        return books


def calibre_book(bid: int) -> dict:
    cid = -int(bid) - CALIBRE_ID_BASE
    for b in calibre_books():
        if b["cid"] == cid:
            return b
    raise HTTPException(404, "That book isn't in the Calibre library any more.")


def calibre_file(b: dict) -> Path:
    for fmt in CALIBRE_FORMATS:
        if fmt in b["files"]:
            return b["files"][fmt]
    raise HTTPException(404, "There's no e-book file for this book.")


# ---- matching books across the two libraries
def _match_title(t: str) -> str:
    t = (t or "").lower().replace("\u2019", "'")
    t = _re.sub(r"\(\d[\d-]{8,16}[\dx]\)", " ", t)                 # ISBNs written into the title
    t = _re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", t)                   # series notes and the like
    t = t.split(":")[0]
    t = _re.sub(r"^.*?\b\d{1,2}\s*-\s*", "", t) if _re.match(r"^[a-z][a-z.' ]*\s\d{1,2}\s*-\s*", t) else t
    t = _re.sub(r"\b(hardcover|paperback|kindle edition|a novel|novellas?)\b", " ", t)
    t = " ".join(_re.sub(r"[^a-z0-9 ]+", " ", t.replace("'", "")).split())
    return _re.sub(r"^(the|a|an)\s+", "", t)


def _match_surnames(a: str) -> set:
    a = (a or "").replace("|", ",")
    names = set()
    for person in _re.split(r"\s+&\s+|\s+and\s+|;", a):
        person = person.strip()
        if "," in person:                                   # "Grisham, John"
            person = person.split(",", 1)[0]
            words = _re.sub(r"[^a-z ]+", " ", person.lower()).split()
            if words:
                names.add(words[-1])
            continue
        words = _re.sub(r"[^a-z ]+", " ", person.lower()).split()
        words = [w for w in words if w not in ("jr", "sr", "ii", "iii")]
        if words:
            names.add(words[-1])
    return names


def _same_book(t1: str, a1: str, t2: str, a2: str) -> bool:
    if not t1 or t1 != t2:
        return False
    s1, s2 = _match_surnames(a1), _match_surnames(a2)
    return not s1 or not s2 or bool(s1 & s2)


def _bindery_isbns(b: dict) -> set:
    found = set()
    for k in ("isbn", "isbn13", "isbn10"):
        if b.get(k):
            found.add(_isbn10(str(b[k])))
    for k in ("isbns", "isbnList"):
        for v in b.get(k) or []:
            found.add(_isbn10(str(v)))
    found.discard("")
    return found


def calibre_slim(b: dict) -> dict:
    f = calibre_file(b)
    rid = -(CALIBRE_ID_BASE + b["cid"])
    return {"id": rid, "foreignId": f"calibre:{b['cid']}", "genres": [], "title": b["title"], "sortTitle": b["title"],
            "year": b["year"], "image": f"/api/calibre/{b['cid']}/cover" if b["cover"] else "",
            "author": b["author"], "authorSort": b["author"], "authorId": None, "state": "ready", "progress": 0,
            "rating": None, "ratings": 0, "added": b["added"], "format": f.suffix.lstrip(".").upper(),
            "asin": b["asin"], "source": "calibre"}


def merge_calibre(mine: list[dict], bindery_all: list[dict]) -> list[dict]:
    """Add Calibre books that aren't already in the Bindery library (by ISBN, else title + author),
    and only one copy of each Calibre duplicate."""
    cal = calibre_books()
    if not cal:
        return mine
    # Only books Bindery actually has as files count: a Bindery entry that's still "wanted"
    # shouldn't hide a copy that is readable in Calibre.
    shown = {m.get("id") for m in mine}
    known_isbn, known = set(), []
    for b in bindery_all:
        if b.get("id") in shown:
            known_isbn |= _bindery_isbns(b)
    for m in mine:
        known.append((_match_title(m.get("title", "")), m.get("author", "")))
    extra, seen = [], []
    for b in cal:
        t = _match_title(b["title"])
        if b["isbn"] and b["isbn"] in known_isbn:
            continue
        if any(_same_book(t, b["author"], kt, ka) for kt, ka in known):
            continue
        if any(_same_book(t, b["author"], st, sa) for st, sa in seen):
            continue
        seen.append((t, b["author"]))
        extra.append(calibre_slim(b))
    return mine + extra


async def bindery_all_books(params: dict | None = None) -> dict:
    """Every Bindery book. Bindery returns at most 500 per request, so read every page."""
    items, offset = [], 0
    while True:
        d = await bx("GET", "/book", params={**(params or {}), "limit": 500, "offset": offset})
        if isinstance(d, list):
            return {"items": d}
        page = (d or {}).get("items", [])
        items.extend(page)
        offset += len(page)
        if not page or offset >= int((d or {}).get("total") or 0) or offset > 100000:
            return {**(d or {}), "items": items}


@app.get("/api/library")
async def library(req: Request):
    current(req)
    qm = await queue_map()
    b = await bindery_all_books()
    items = (b or {}).get("items", [])
    mine = [x for x in (slim_book(x, qm) for x in items) if x["state"] != "get"]
    await enrich(mine)
    try:
        mine = await asyncio.to_thread(merge_calibre, mine, items)
    except Exception as e:  # noqa: BLE001 - the Calibre library is optional
        print("[readhaus] Calibre library check failed:", e, flush=True)
    mine.sort(key=lambda x: ({"downloading": 0, "looking": 1, "ready": 2}[x["state"]], x["id"] < 0, -abs(x["id"])))
    return apple_covers(mine)


@app.get("/api/book")
async def book_detail(req: Request, foreignId: str = "", id: int = 0):
    current(req)
    if is_calibre_id(id) or (not id and foreignId.startswith("calibre:")):
        return await asyncio.to_thread(calibre_detail, id or -(CALIBRE_ID_BASE + int(foreignId[8:] or 0)))
    out = await _book_detail(foreignId, id)
    if foreignId.startswith(("apple:", "amazon:")) and not id and out.get("title"):
        m = _meta.get(foreignId) or {}
        hcb = await hc_find(out["title"], m.get("authors") or [out.get("author", "")])
        if hcb:        # the same book on Hardcover: add series, pages, rating and genres
            h = await _book_detail(hcb["foreignId"], 0)
            for k in ("series", "pages", "rating", "ratings", "genres", "year"):
                if h.get(k) and not out.get(k):
                    out[k] = h[k]
            if len(h.get("description") or "") > len(out.get("description") or ""):
                out["description"] = h["description"]
            if h.get("id"):
                out.update(id=h["id"], authorId=h.get("authorId"), state=h["state"], progress=h["progress"])
    if out.get("title") and (flag("apple.covers") or flag("apple.details")):
        row = apple_cached(out["title"], out.get("author", ""), queue=False)
        if row is None:
            try:
                row = await asyncio.wait_for(apple_lookup(out["title"], out.get("author", "")), 6)
            except asyncio.TimeoutError:
                row = None
            row = row if row and row["cover"] else None
        if row:
            if flag("apple.covers"):
                out["image"] = row["cover"]
        elif not foreignId.startswith("amazon:"):
            cover = amazon_cached(out["title"], out.get("author", ""), queue=False)
            if not cover:
                try:
                    cover = await asyncio.wait_for(amazon_lookup(out["title"], out.get("author", "")), 8)
                except asyncio.TimeoutError:
                    cover = ""
            if cover:
                out["image"] = cover
        if row and flag("apple.details"):
            desc = out.get("description") or ""
            if len(desc) < 120 and row["description"]:
                out["description"] = _html.unescape(_re.sub(r"<br\s*/?>", "\n", row["description"]))
                out["description"] = _re.sub(r"<[^>]+>", "", out["description"]).strip()
            if not out.get("rating") and row["rating"]:
                out["rating"], out["ratings"] = row["rating"], row["ratings"]
            if not out.get("genres"):
                out["genres"] = json.loads(row["genres"] or "[]")[:4]
    return out


async def _book_detail(foreignId: str, id: int) -> dict:
    if foreignId.startswith(("ol:", "nyt:", "apple:", "amazon:")) and not id:
        m = dict(_meta.get(foreignId, {}))
        if foreignId.startswith("ol:"):
            try:
                m |= {k: v for k, v in (await ol_detail(foreignId[3:])).items() if v}
            except (httpx.HTTPError, ValueError):
                pass
        if not m:
            raise HTTPException(404, "Book not found - try opening it from Discover or search again")
        out = {"foreignId": foreignId, "id": None, "title": m.get("title", ""), "author": m.get("author", ""),
               "authorId": None, "authorForeignId": m.get("authorForeignId", ""), "year": m.get("year", ""),
               "image": m.get("image", ""), "description": m.get("description", ""), "pages": None, "rating": None,
               "ratings": None, "series": "", "genres": m.get("genres") or [], "state": "get", "progress": 0,
               "rank": m.get("rank"), "weeks": m.get("weeks"), "publisher": m.get("publisher", "")}
        try:  # already in the library?
            match = await bindery_match(out["title"], out["author"])
            if match and match.get("libraryBookId"):
                lb = await bx("GET", f"/book/{match['libraryBookId']}")
                s_ = slim_book(lb, await queue_map())
                out.update(id=lb["id"], authorId=lb.get("authorId"), state=s_["state"], progress=s_["progress"])
        except HTTPException:
            pass
        return out
    lb = None
    if id:
        lb = await bx("GET", f"/book/{id}")
        foreignId = lb.get("foreignBookId", "")
    elif foreignId:
        books = await bindery_all_books()
        lb = next((b for b in (books or {}).get("items", []) if b.get("foreignBookId") == foreignId), None)
    out = {"foreignId": foreignId, "id": (lb or {}).get("id"), "title": (lb or {}).get("title", ""),
           "author": ((lb or {}).get("author") or {}).get("authorName", ""), "authorId": (lb or {}).get("authorId"),
           "authorForeignId": "", "year": ((lb or {}).get("releaseDate") or "")[:4],
           "image": img((lb or {}).get("imageUrl", "")), "description": (lb or {}).get("description", ""),
           "pages": None, "rating": None, "ratings": None, "series": "", "genres": (lb or {}).get("genres") or [],
           "state": "get", "progress": 0}
    if lb:
        s = slim_book(lb, await queue_map())
        out.update(state=s["state"], progress=s["progress"])
    if foreignId.startswith("hc:") and hc_ok():
        slug = foreignId[3:].replace('"', "")
        d = await hc_safe(f'query {{ books(where: {{slug: {{_eq: "{slug}"}}}}, limit: 1) {{ title description pages '
                     f'release_year rating ratings_count image {{ url }} contributions(limit: 1) {{ author {{ name slug }} }} '
                     f'book_series(limit: 1) {{ position series {{ name }} }} cached_tags }} }}')
        hb = ((d or {}).get("books") or [None])[0]
        if hb:
            a = ((hb.get("contributions") or [{}])[0].get("author") or {})
            bs = (hb.get("book_series") or [{}])[0] or {}
            tags = hb.get("cached_tags") or {}
            genres = [g.get("tag") for g in (tags.get("Genre") or [])[:4] if isinstance(g, dict) and g.get("tag")]
            out.update(title=out["title"] or hb.get("title", ""), author=out["author"] or a.get("name", ""),
                       authorForeignId=f"hc:{a['slug']}" if a.get("slug") else "",
                       year=out["year"] or str(hb.get("release_year") or ""),
                       image=out["image"] or (hb.get("image") or {}).get("url", ""),
                       description=hb.get("description") or out["description"], pages=hb.get("pages"),
                       rating=round(hb["rating"], 1) if hb.get("rating") else None, ratings=hb.get("ratings_count"),
                       series=(f"{bs['series']['name']} #{bs['position'] if bs.get('position') is not None else ''}".rstrip(" #")
                               if bs.get("series") else ""),
                       genres=genres or out["genres"])
    return out


# ---------------------------------------------------------------- getting books
async def grab(book_id: int) -> dict:
    b = await bx("GET", f"/book/{book_id}")
    if b.get("status") == "imported" and ebook_path(b):
        return {"state": "ready", "message": "Already in the library - ready to read."}
    if not b.get("monitored") or b.get("mediaType") != "ebook":
        b["monitored"] = True
        b["mediaType"] = "ebook"     # Readhaus is for e-books: never let a request grab the audiobook
        await bx("PUT", f"/book/{book_id}", json=b)
    res = await bx("POST", f"/book/{book_id}/search")
    results = (res or {}).get("results") or []
    if not results:
        return {"state": "looking", "message": "Not available yet - we'll keep looking and grab it automatically."}
    r = results[0]
    try:
        await bx("POST", "/queue/grab", json={"guid": r.get("guid"), "title": r.get("title"),
                                             "nzbUrl": r.get("nzbUrl") or r.get("downloadUrl"),
                                             "indexerId": r.get("indexerId"), "bookId": book_id})
    except HTTPException as e:
        if e.status_code != 409:
            raise
    return {"state": "downloading", "message": "Downloading - usually ready in about a minute."}


@app.post("/api/books/{bid}/get")
async def get_book(req: Request, bid: int):
    current(req)
    _lib_idx["t"] = 0
    return {**await grab(bid), "bookId": bid}


@app.delete("/api/books/{bid}/want")
async def stop_waiting(req: Request, bid: int):
    """Take a book off the waiting list. Nothing is deleted: Bindery just stops looking, and anyone can get it again."""
    current(req)
    if is_calibre_id(bid):
        raise HTTPException(409, "That book is already in the library.")
    b = await bx("GET", f"/book/{bid}")
    state = slim_book(b, await queue_map())["state"]
    if state in ("ready", "downloading"):
        raise HTTPException(409, "That book is already in the library." if state == "ready" else "That book is already downloading.")
    if b.get("monitored"):
        await bx("PUT", f"/book/{bid}", json={"monitored": False})
    _lib_idx["t"] = 0
    return {"state": "get", "message": f"Removed “{b.get('title', 'that book')}” from the waiting list."}


async def find_in_library(fid: str, title: str, author: str) -> int | None:
    """Bindery's id for a book that's already in the library (e.g. its author was added earlier)."""
    if not title:
        return None
    try:
        res = await bx("GET", "/search/book", params={"term": f"{title} {author}".strip()})
    except HTTPException:
        return None
    res = res if isinstance(res, list) else (res or {}).get("results", [])
    for x in res:
        if x.get("libraryBookId") and (x.get("foreignBookId") == fid or
                                       (x.get("title", "").lower() == title.lower() and fid.startswith(("ol:", "nyt:", "apple:", "amazon:")))):
            return x["libraryBookId"]
    return None


@app.post("/api/books/get")
async def get_by_foreign(req: Request):
    """From search/discover: add the single book (and its author) then grab it."""
    current(req)
    b = await req.json()
    bid = b.get("libraryId")
    fid, author_id = b["foreignId"], ""
    if not bid and fid.startswith(("ol:", "nyt:", "apple:", "amazon:")):
        m = _meta.get(fid) or {}
        if fid.startswith("ol:") and not m.get("author"):
            try:
                m = {**m, **await ol_detail(fid[3:])}
            except (httpx.HTTPError, ValueError):
                pass
        match = await bindery_match(m.get("title", ""), m.get("author", "")) if m else None
        if match:
            bid = match.get("libraryBookId")
            fid = match.get("foreignBookId")
            who = match.get("author") or {}
            b["title"], b["author"] = match.get("title") or b.get("title"), who.get("authorName") or b.get("author")
            author_id = who.get("foreignAuthorId") or ""
        else:
            hcb = await hc_find(m.get("title", ""), m.get("authors") or [m.get("author", "")]) if m else None
            if not hcb:
                raise HTTPException(404, "Couldn't find that edition to download. Try the search box with the book's title.")
            fid = hcb["foreignId"]
            b.setdefault("title", hcb["title"]); b.setdefault("author", hcb["author"])
    if not bid:
        bid = await find_in_library(fid, b.get("title", ""), b.get("author", ""))
    if not bid:
        i = await ids()
        body = {"foreignBookId": fid, "monitored": True, "rootFolderId": i["root_folder_id"],
                "qualityProfileId": i["quality_profile_id"], "metadataProfileId": i["metadata_profile_id"]}
        if b.get("author"):     # lets Bindery file the book when its own lookup can't tell who wrote it
            body["authorName"] = b["author"]
        if author_id:
            body["foreignAuthorId"] = author_id
        async with httpx.AsyncClient(base_url=f"{get('bindery.url').rstrip('/')}/api/v1", timeout=120,
                                     headers={"X-Api-Key": get("bindery.api_key")}) as c:
            resp = await c.post("/author/book", json=body)
            r = resp.json() if resp.content else {}
            if resp.status_code >= 400 and not r.get("existingBook") and "author" in str(r.get("error", "")).lower() \
                    and b.get("author"):
                # Bindery couldn't look the author up from the book alone: add the author first, then retry
                await ensure_author(b["author"], b.get("authorForeignId") or "")
                for _ in range(10):     # Bindery loads the author's catalogue in the background
                    bid = await find_in_library(fid, b.get("title", ""), b["author"])
                    if bid:
                        break
                    await asyncio.sleep(2)
                if not bid:
                    resp = await c.post("/author/book", json=body)
                    r = resp.json() if resp.content else {}
        if not bid:
            if resp.status_code >= 400 and not r.get("existingBook"):
                raise HTTPException(resp.status_code, bindery_error(resp) if not str(bindery_error(resp)).startswith("author-exists")
                                    else "Bindery is still adding this author. Try again in a minute.")
            bid = (r.get("existingBook") or {}).get("id") or r.get("id") or (r.get("book") or {}).get("id")
    if not bid:
        raise HTTPException(502, "Couldn't add that book")
    _lib_idx["t"] = 0
    return {**await grab(bid), "bookId": bid}


LIBRARY_DIR = Path(os.environ.get("LIBRARY_DIR", "/books"))


def ebook_path(b: dict) -> Path | None:
    """The e-book file for a Bindery book, or None. Skips audiobooks; looks inside folders."""
    for raw in (b.get("ebookFilePath"), b.get("filePath")):
        if not raw:
            continue
        p = Path(raw)
        try:
            p.resolve().relative_to(LIBRARY_DIR.resolve())
        except ValueError:
            continue
        if p.is_file() and p.suffix.lower() in EBOOK_ORDER:
            return p
        if p.is_dir():
            files = [f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in EBOOK_ORDER]
            if files:
                files.sort(key=lambda f: (EBOOK_ORDER.index(f.suffix.lower()), -f.stat().st_size))
                return files[0]
    return None


def book_file(b: dict) -> Path:
    # Bindery reports paths inside its own container; LIBRARY_DIR must be the same folder mounted here.
    p = ebook_path(b)
    if not p:
        raise HTTPException(404, "There's no e-book file for this book yet (only an audiobook, or nothing).")
    return p


EBOOK_ORDER = [".epub", ".kepub", ".azw3", ".mobi", ".pdf", ".azw", ".fb2", ".cbz", ".txt"]


# ---------------------------------------------------------------- e-books only guard
AUDIO_EXT = {".mp3", ".m4a", ".m4b", ".flac", ".aac", ".ogg", ".opus", ".wma"}
AUDIO_WORDS = ["audiobook", "audio book", "m4b", "unabridged", "narrated"]
_guard: dict = {}


async def ebook_guard() -> dict:
    """Keep Bindery e-book only: indexer categories, defaults, reject words, per-book media type.
    Safe to run repeatedly: it only changes what drifted (for example after a Prowlarr re-sync)."""
    fixed, checks = [], []
    for i in await bx("GET", "/indexer") or []:
        cats = i.get("categories") or []
        if any(3000 <= c < 4000 for c in cats):
            i["categories"] = [c for c in cats if not 3000 <= c < 4000] or [7020]
            await bx("PUT", f"/indexer/{i['id']}", json=i)
            fixed.append(f"Removed audiobook categories from {i.get('name', 'an indexer')}")
    checks.append("Indexers search e-book categories only")
    for key, want in (("default.media_type", "ebook"), ("default.media_type_strict", "true")):
        try:
            cur = (await bx("GET", f"/setting/{key}") or {}).get("value")
        except HTTPException:
            cur = None
        if cur != want:
            await bx("PUT", f"/setting/{key}", json={"value": want})
            fixed.append(f"Set Bindery {key} to {want}")
    checks.append("New books default to e-book")
    try:
        rw = (await bx("GET", "/setting/search.rejectWords") or {}).get("value") or ""
    except HTTPException:
        rw = ""
    missing = [w for w in AUDIO_WORDS if w.lower() not in rw.lower()]
    if missing:
        await bx("PUT", "/setting/search.rejectWords", json={"value": ",".join(x for x in [rw.strip(","), *missing] if x)})
        fixed.append("Added audiobook words to Bindery's reject list")
    checks.append("Audiobook releases are rejected")
    books = await bx("GET", "/book") or []
    books = books if isinstance(books, list) else books.get("items", [])
    n = 0
    for b in books:
        if b.get("mediaType") not in (None, "ebook"):
            b["mediaType"] = "ebook"
            await bx("PUT", f"/book/{b['id']}", json=b)
            n += 1
    if n:
        fixed.append(f"Switched {n} book(s) to e-book")
    checks.append("Every book is set to e-book")
    if get("sab.url") and get("sab.api_key"):
        try:
            async with httpx.AsyncClient(timeout=20) as c:
                base = get("sab.url").rstrip("/") + "/api"
                q = {"apikey": get("sab.api_key"), "output": "json"}
                misc = (await c.get(base, params={**q, "mode": "get_config", "section": "misc"})).json()["config"]["misc"]
                have = {e.lower().lstrip(".") for e in misc.get("unwanted_extensions") or []}
                want = {e.lstrip(".") for e in AUDIO_EXT}
                if not want <= have or int(misc.get("unwanted_extensions_mode") or 0) != 0 \
                        or int(misc.get("action_on_unwanted_extensions") or 0) != 2:
                    for k, v in (("unwanted_extensions", ",".join(sorted(have | want))), ("unwanted_extensions_mode", "0"),
                                 ("action_on_unwanted_extensions", "2")):
                        await c.get(base, params={**q, "mode": "set_config", "section": "misc", "keyword": k, "value": v})
                    fixed.append("Told SABnzbd to abort downloads that contain audio files")
            checks.append("SABnzbd aborts downloads with audio files")
        except (httpx.HTTPError, KeyError, ValueError):
            checks.append("SABnzbd: couldn't check (address or API key?)")
    audio = []
    try:
        audio = [str(f.relative_to(LIBRARY_DIR)) for f in LIBRARY_DIR.rglob("*") if f.is_file() and f.suffix.lower() in AUDIO_EXT]
    except OSError:
        pass
    _guard.clear()
    _guard.update(at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), checks=checks, fixed=fixed,
                  audioFiles=len(audio), audioSample=audio[:5])
    return dict(_guard)


async def _guard_loop():
    while True:
        await asyncio.sleep(30)
        try:
            if flag("library.ebook_only") and bindery_ready():
                await ebook_guard()
        except Exception as e:     # never let the guard take the app down
            _guard.update(error=str(e)[:200])
        await asyncio.sleep(30 * 60)


@app.on_event("startup")
async def _start_guard():
    asyncio.create_task(_guard_loop())
    asyncio.create_task(_lib_loop())
    asyncio.create_task(_apple_worker())
    _load_amazon_chart()
    asyncio.create_task(_amazon_chart_loop())
    asyncio.create_task(_amazon_worker())
    _load_discover_cache()
    _load_genres()
    if _cache.get("t", 0) < time.time() - 6 * 3600:
        asyncio.create_task(_warm_discover())


async def _warm_discover():
    try:
        await refresh_discover()
    except Exception:
        pass


@app.get("/api/admin/ebook-guard")
async def guard_status(req: Request):
    admin(req)
    return {"enabled": flag("library.ebook_only"), **_guard}


def calibre_detail(bid: int) -> dict:
    b = calibre_book(bid)
    sb = calibre_slim(b)
    out = {"foreignId": sb["foreignId"], "id": sb["id"], "title": b["title"], "author": b["author"],
           "authorId": None, "authorForeignId": "", "year": b["year"], "image": sb["image"],
           "description": b["description"], "pages": None, "rating": None, "ratings": None,
           "series": b["series"], "genres": [], "state": "ready", "progress": 0, "format": sb["format"],
           "source": "calibre"}
    apple_covers([out])
    if not out["image"] and b["cover"]:
        out["image"] = sb["image"]
    return out


@app.get("/api/calibre/{cid}/cover")
async def calibre_cover(req: Request, cid: int):
    current(req)
    b = calibre_book(-(CALIBRE_ID_BASE + cid))
    if not b["cover"]:
        raise HTTPException(404, "No cover")
    return FileResponse(b["cover"], media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/books/{bid}/download")
async def download(req: Request, bid: int):
    current(req)
    if is_calibre_id(bid):
        b = calibre_book(bid)
        p = calibre_file(b)
        return FileResponse(p, filename=p.name, media_type=mimetypes.guess_type(p.name)[0] or "application/octet-stream")
    p = book_file(await bx("GET", f"/book/{bid}"))
    return FileResponse(p, filename=p.name, media_type=mimetypes.guess_type(p.name)[0] or "application/octet-stream")


BRAND_NAME = "Readhaus"
BRAND_TAGLINE = "Your household's library, at home."


def smtp_sender() -> str:
    """Bare sender address (smtp.sender, falling back to smtp.user)."""
    raw = (get("smtp.sender") or get("smtp.user") or "").strip()
    return parseaddr(raw)[1] or raw


def send_mail(to: str, subject: str, body: str, attachment: Path | None = None, html: str | None = None):
    """Send mail through the server-wide SMTP settings.

    body is the plain-text part. With html, the message is multipart/alternative (plain + HTML);
    with an attachment it is multipart/mixed (plus the alternative part when html is given).
    """
    host = get("smtp.host")
    if not host:
        raise HTTPException(503, "Email isn't set up yet. An admin can add SMTP details in Settings.")
    sender = smtp_sender()
    m = EmailMessage()
    m["From"] = formataddr((BRAND_NAME, sender)) if sender else BRAND_NAME
    m["To"], m["Subject"] = to, subject
    m.set_content(body)
    if html:
        m.add_alternative(html, subtype="html")
    if attachment:
        maintype, subtype = {".epub": ("application", "epub+zip"), ".txt": ("text", "plain")}.get(
            attachment.suffix.lower(), ("application", "octet-stream"))
        m.add_attachment(attachment.read_bytes(), maintype=maintype, subtype=subtype, filename=attachment.name)
    port, sec = int(get("smtp.port") or 587), get("smtp.security")
    try:
        if sec == "ssl":
            s = smtplib.SMTP_SSL(host, port, timeout=60, context=ssl.create_default_context())
        else:
            s = smtplib.SMTP(host, port, timeout=60)
            if sec == "starttls":
                s.starttls(context=ssl.create_default_context())
        with s:
            if get("smtp.user"):
                s.login(get("smtp.user"), get("smtp.password"))
            # Envelope MAIL FROM stays the bare address even though the From header has a display name.
            s.send_message(m, from_addr=sender or None)
    except (smtplib.SMTPException, OSError) as e:
        raise HTTPException(502, f"Couldn't send email: {e}")


def mail_timestamp() -> str:
    try:
        now = dt.datetime.now(ZoneInfo(os.environ.get("TZ") or "America/Chicago"))
    except Exception:
        now = dt.datetime.now().astimezone()
    clock = now.strftime("%I:%M %p").lstrip("0")
    return f"{now.strftime('%B')} {now.day}, {now.year} at {clock} {now.tzname() or ''}".rstrip()


SERIF = "Georgia,'Iowan Old Style','Palatino Linotype',serif"
SANS = "Arial,Helvetica,sans-serif"


def branded_email_html(kicker: str, heading: str, paragraphs: list[str], details: list[tuple[str, str]]) -> str:
    """Table-based, inline-CSS HTML email in Readhaus colors (navy header, Readhaus blue accents)."""
    e = _html.escape
    paras = "".join(
        f'<p style="margin:0 0 14px;font-family:{SERIF};font-size:16px;line-height:1.6;color:#0F1B2D;">{p}</p>'
        for p in paragraphs)
    rows = "".join(
        f'<tr><td style="padding:7px 14px 7px 0;font-family:{SANS};font-size:13px;color:#55657A;'
        f'white-space:nowrap;vertical-align:top;">{e(k)}</td>'
        f'<td style="padding:7px 0;font-family:Consolas,Menlo,monospace;font-size:13px;color:#0F1B2D;'
        f'vertical-align:top;overflow-wrap:anywhere;">{e(v).replace('@', '@<wbr>')}</td></tr>' for k, v in details)
    detail_block = ('<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" '
                    'style="margin:8px 0 4px;background:#F5F8FC;border:1px solid #DCE4EE;border-radius:10px;">'
                    '<tr><td style="padding:8px 16px;"><table role="presentation" cellpadding="0" cellspacing="0" border="0">'
                    f'{rows}</table></td></tr></table>') if rows else ""
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><title>{e(heading)}</title></head>
<body style="margin:0;padding:0;background:#F5F8FC;">
<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="background:#F5F8FC;">
<tr><td align="center" style="padding:28px 12px;">
<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="max-width:560px;background:#FFFFFF;border:1px solid #DCE4EE;border-radius:14px;overflow:hidden;">
  <tr><td style="background:#12233F;padding:22px 28px;">
    <table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>
      <td style="vertical-align:middle;padding-right:12px;">
        <div style="width:36px;height:36px;border-radius:9px;background:#2456A6;text-align:center;line-height:36px;font-family:Georgia,serif;font-size:20px;color:#F5F8FC;">&#8962;</div>
      </td>
      <td style="vertical-align:middle;">
        <div style="font-family:{SERIF};font-size:24px;font-weight:bold;color:#EEF3FA;letter-spacing:.2px;">readhaus</div>
        <div style="font-family:{SANS};font-size:12px;color:#8EC1FF;margin-top:2px;">{e(BRAND_TAGLINE)}</div>
      </td>
    </tr></table>
  </td></tr>
  <tr><td style="height:4px;background:#2456A6;font-size:0;line-height:0;">&nbsp;</td></tr>
  <tr><td style="padding:28px 28px 22px;">
    <div style="font-family:{SANS};font-size:12px;font-weight:bold;letter-spacing:1.2px;text-transform:uppercase;color:#2456A6;margin-bottom:8px;">{e(kicker)}</div>
    <h1 style="margin:0 0 16px;font-family:{SERIF};font-size:24px;line-height:1.25;font-weight:normal;color:#0F1B2D;">{e(heading)}</h1>
    {paras}
    {detail_block}
  </td></tr>
  <tr><td style="padding:16px 28px 20px;border-top:1px solid #DCE4EE;">
    <div style="font-family:{SANS};font-size:12px;line-height:1.5;color:#55657A;">Sent by {e(BRAND_NAME)} &middot; {e(BRAND_TAGLINE)}<br>This is an automatic message; there is no need to reply.</div>
  </td></tr>
</table>
</td></tr></table>
</body></html>"""


def branded_email_text(heading: str, paragraphs: list[str], details: list[tuple[str, str]]) -> str:
    lines = [BRAND_NAME.upper(), BRAND_TAGLINE, "", heading, "=" * len(heading), ""]
    for para in paragraphs:
        lines += [_html.unescape(re.sub(r"<[^>]+>", "", para)), ""]
    lines += [f"{k}: {v}" for k, v in details]
    lines += ["", "--", f"Sent by {BRAND_NAME} · {BRAND_TAGLINE}"]
    return "\n".join(lines) + "\n"


@app.post("/api/books/{bid}/kindle")
async def kindle(req: Request, bid: int):
    u = current(req)
    if not u["kindle"]:
        raise HTTPException(400, "Add your Kindle email in Settings first")
    if is_calibre_id(bid):
        cb = calibre_book(bid)
        p = calibre_file(cb)
        await asyncio.to_thread(send_mail, u["kindle"], cb["title"] or p.stem, "Sent from Readhaus", p)
        return {"message": f"Sent to {u['kindle']}"}
    p = book_file(await bx("GET", f"/book/{bid}"))
    await asyncio.to_thread(send_mail, u["kindle"], p.stem, "Sent from Readhaus", p)
    return {"message": f"Sent to {u['kindle']}"}


_kindle_test_at: dict[int, float] = {}
KINDLE_TEST_COVER = Path(__file__).parent / "static" / "kindle-test-cover.png"
KINDLE_TEST_TITLE = f"{BRAND_NAME} — Send to Kindle Test"


def build_kindle_test_epub(path: Path, sender: str, to: str, stamp: str):
    """Write a tiny, valid EPUB 3 (with EPUB 2 fallbacks) test book with the Readhaus logo cover."""
    import uuid, zipfile
    e = _html.escape
    uid = f"urn:uuid:{uuid.uuid4()}"
    modified = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    container = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""
    opf = f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" xml:lang="en">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="bookid">{uid}</dc:identifier>
    <dc:title>{e(KINDLE_TEST_TITLE)}</dc:title>
    <dc:creator>{e(BRAND_NAME)}</dc:creator>
    <dc:language>en</dc:language>
    <meta property="dcterms:modified">{modified}</meta>
    <meta name="cover" content="cover-image"/>
  </metadata>
  <manifest>
    <item id="cover-image" href="cover.png" media-type="image/png" properties="cover-image"/>
    <item id="cover" href="cover.xhtml" media-type="application/xhtml+xml"/>
    <item id="welcome" href="welcome.xhtml" media-type="application/xhtml+xml"/>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
  </manifest>
  <spine toc="ncx">
    <itemref idref="cover" linear="yes"/>
    <itemref idref="welcome"/>
  </spine>
</package>
"""
    cover = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="en" xml:lang="en">
<head><title>Cover</title>
<style type="text/css">html, body { margin: 0; padding: 0; background: #12233F; text-align: center; }
img { max-width: 100%; max-height: 100%; }</style></head>
<body epub:type="cover"><div><img src="cover.png" alt="Readhaus — Send to Kindle Test"/></div></body>
</html>
"""
    welcome = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="en" xml:lang="en">
<head><title>Send to Kindle Test</title>
<style type="text/css">
body {{ margin: 6% 8%; text-align: center; font-family: serif; }}
.logo {{ width: 38%; max-width: 320px; margin: 0 auto 1.2em; }}
.logo img {{ width: 100%; }}
h1 {{ font-size: 1.6em; margin: 0 0 .2em; }}
.tag {{ font-style: italic; margin: 0 0 1.6em; }}
p {{ line-height: 1.5; text-align: left; }}
table {{ margin: 1.4em auto 0; border-collapse: collapse; text-align: left; }}
td {{ padding: .3em .6em; vertical-align: top; }}
td.k {{ font-weight: bold; white-space: nowrap; }}
</style></head>
<body epub:type="bodymatter">
<div class="logo"><img src="cover.png" alt="Readhaus"/></div>
<h1>Send to Kindle is connected</h1>
<p class="tag">{e(BRAND_TAGLINE)}</p>
<p>Success! If you're reading this on your Kindle, Send to Kindle is connected for this {e(BRAND_NAME)} library.
Books you send from {e(BRAND_NAME)} with "Send to Kindle" will arrive on this device the same way.</p>
<table>
<tr><td class="k">Sent from</td><td>{e(sender)}</td></tr>
<tr><td class="k">Sent to</td><td>{e(to)}</td></tr>
<tr><td class="k">Sent</td><td>{e(stamp)}</td></tr>
</table>
</body>
</html>
"""
    nav = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="en" xml:lang="en">
<head><title>Contents</title></head>
<body>
<nav epub:type="toc" id="toc"><h1>Contents</h1>
<ol><li><a href="cover.xhtml">Cover</a></li><li><a href="welcome.xhtml">Send to Kindle is connected</a></li></ol>
</nav>
</body>
</html>
"""
    ncx = f"""<?xml version="1.0" encoding="UTF-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head><meta name="dtb:uid" content="{uid}"/></head>
  <docTitle><text>{e(KINDLE_TEST_TITLE)}</text></docTitle>
  <navMap>
    <navPoint id="np-1" playOrder="1"><navLabel><text>Cover</text></navLabel><content src="cover.xhtml"/></navPoint>
    <navPoint id="np-2" playOrder="2"><navLabel><text>Send to Kindle is connected</text></navLabel><content src="welcome.xhtml"/></navPoint>
  </navMap>
</ncx>
"""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        for name, data in [("META-INF/container.xml", container), ("OEBPS/content.opf", opf),
                           ("OEBPS/cover.xhtml", cover), ("OEBPS/welcome.xhtml", welcome),
                           ("OEBPS/nav.xhtml", nav), ("OEBPS/toc.ncx", ncx)]:
            z.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/cover.png", KINDLE_TEST_COVER.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)


@app.post("/api/me/kindle-test")
async def kindle_test(req: Request):
    """Send a tiny EPUB test book with the Readhaus logo cover to the signed-in user's Kindle, using the server-wide SMTP settings."""
    u = current(req)
    try:
        body = await req.json()
    except Exception:
        body = {}
    to = str((body or {}).get("kindle") or u["kindle"] or "").strip()
    if not get("smtp.host"):
        raise HTTPException(503, "Sending to Kindle isn't set up on this server yet.")
    if not to:
        raise HTTPException(400, "Enter your Kindle email address first.")
    if len(to) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", to):
        raise HTTPException(400, "That doesn't look like an email address.")
    now = time.monotonic()
    last = _kindle_test_at.get(u["id"], 0)
    if now - last < 30:
        raise HTTPException(429, f"Please wait {int(30 - (now - last)) + 1} seconds before sending another test.")
    _kindle_test_at[u["id"]] = now
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "Readhaus-Kindle-Test.epub"
        sender, stamp = smtp_sender() or "(not set)", mail_timestamp()
        build_kindle_test_epub(f, sender, to, stamp)
        paras = ["This is a Send to Kindle test from your Readhaus library.",
                 "The attached test book <strong>Readhaus — Send to Kindle Test</strong> (Readhaus-Kindle-Test.epub) should appear on your Kindle in a few minutes, with the Readhaus logo as its cover. "
                 "If it does, Send to Kindle is connected for this library.",
                 f"If it doesn't arrive, make sure <strong>{_html.escape(sender)}</strong> is on your Amazon "
                 "Approved Personal Document E-mail List."]
        text_paras = [x.replace("<strong>", "").replace("</strong>", "") for x in paras]
        details = [("Sender address", sender), ("Kindle address", to), ("Sent", stamp)]
        try:
            await asyncio.to_thread(
                send_mail, to, f"{BRAND_NAME} — Send to Kindle test",
                branded_email_text("Send to Kindle test", text_paras, details), f,
                branded_email_html("Send to Kindle", "Send to Kindle test", paras, details))
        except HTTPException:
            _kindle_test_at.pop(u["id"], None)
            raise
    return {"ok": True, "to": to,
            "message": f"Test sent to {to}. The test book “Readhaus — Send to Kindle Test” should appear on your Kindle in a few minutes, with the Readhaus logo cover. "
                       f"If it doesn't, make sure {get('smtp.sender') or get('smtp.user') or 'the sender address'} is on your "
                       "Amazon Approved Personal Document E-mail List."}


@app.get("/img")
async def image(req: Request, u: str):
    current(req)
    if not u.startswith("/api/v1/images"):
        raise HTTPException(400)
    async with httpx.AsyncClient(timeout=30, headers={"X-Api-Key": get("bindery.api_key")}) as c:
        r = await c.get(f"{get('bindery.url').rstrip('/')}{u}")
    return Response(r.content, media_type=r.headers.get("content-type", "image/jpeg"),
                    headers={"Cache-Control": "private, max-age=604800"})


# ---------------------------------------------------------------- admin: settings
def next_jan1(today: dt.date | None = None) -> dt.date:
    today = today or dt.date.today()
    return dt.date(today.year + 1, 1, 1)


@app.get("/api/admin/settings")
async def admin_settings(req: Request):
    admin(req)
    values = {}
    for k, (_, _, secret) in SETTINGS.items():
        v = get(k)
        values[k] = {"set": bool(v)} if secret else v
    days = (next_jan1() - dt.date.today()).days
    return {"values": values, "googleRedirectUri": google_redirect_uri(req),
            "oidcRedirectUri": callback_uri(req, "oidc"), "plexCallbackUri": callback_uri(req, "plex"),
            "hardcoverTokenUrl": HARDCOVER_TOKEN_URL,
            "hardcoverExpires": str(next_jan1()), "hardcoverDaysLeft": days, "version": VERSION,
            "seenAs": str(req.base_url).rstrip("/"), "https": req.url.scheme == "https"}


@app.put("/api/admin/settings")
async def save_settings(req: Request):
    admin(req)
    b = await req.json()
    for k, v in b.items():
        if k not in SETTINGS:
            raise HTTPException(400, f"Unknown setting {k}")
        if SETTINGS[k][2] and (v is None or v == ""):
            continue  # blank secret = keep the saved one
        put(k, str(v).strip() if not isinstance(v, bool) else ("true" if v else "false"))
    _ids.clear()
    _cache["t"] = 0          # settings changed: refresh Discover in the background on the next visit
    _genres["t"] = 0
    _oidc_conf.clear()
    _nyt.clear()
    _hc_down.clear()
    if not any(flag(f"auth.{m}") for m in ("local", "emby", "jellyfin", "google", "oidc", "plex")):
        put("auth.local", "true")  # never lock everyone out
    return {"message": "Settings saved"}


@app.get("/api/admin/bindery/options")
async def admin_bindery_options(req: Request):
    admin(req)
    o = await bindery_options()
    o["detected"] = await ids()
    return o


@app.post("/api/admin/test/{what}")
async def admin_test(req: Request, what: str):
    u = admin(req)
    try:
        if what == "bindery":
            o = await bindery_options()
            return {"ok": True, "message": f"Connected to Bindery: {len(o['rootFolders'])} root folder(s), "
                                           f"{len(o['qualityProfiles'])} quality profile(s)."}
        if what == "hardcover":
            _hc_down.clear()
            d = await hc("query { me { username } }")
            me_ = (d.get("me") or [{}])
            name = (me_[0] if isinstance(me_, list) else me_).get("username", "")
            return {"ok": bool(name), "message": f"Connected to Hardcover as {name}." if name else "Hardcover didn't accept the token."}
        if what == "shelfmark":
            srcs = await _sm("GET", "/api/release-sources")
            on = [str(s.get("display_name") or s.get("name")) for s in srcs if isinstance(s, dict) and s.get("enabled")] \
                if isinstance(srcs, list) else []
            return {"ok": bool(on), "message": f"Connected to Shelfmark. Sources on: {', '.join(on)}." if on
                    else "Connected to Shelfmark, but no sources are turned on there yet."}
        if what == "sab":
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.get(get("sab.url").rstrip("/") + "/api", params={"mode": "version", "output": "json",
                                                                         "apikey": get("sab.api_key")})
                q = await c.get(get("sab.url").rstrip("/") + "/api", params={"mode": "get_config", "section": "misc",
                                                                         "output": "json", "apikey": get("sab.api_key")})
            if q.status_code >= 400 or "config" not in q.text:
                return {"ok": False, "message": "SABnzbd didn't accept that API key."}
            return {"ok": True, "message": f"Connected to SABnzbd {r.json().get('version', '')}."}
        if what == "ebookguard":
            r = await ebook_guard()
            msg = "All good: Bindery is e-book only." if not r["fixed"] else "Fixed: " + "; ".join(r["fixed"]) + "."
            if r["audioFiles"]:
                msg += f" {r['audioFiles']} audio file(s) are still in the library."
            return {"ok": not r["audioFiles"], "message": msg}
        if what == "nyt":
            if not get("nyt.api_key"):
                return {"ok": False, "message": "Paste your NYT API key first."}
            _nyt.clear()
            secs = await nyt_sections()
            n = sum(len(x["books"]) for x in secs)
            return {"ok": bool(n), "message": f"Connected to the NYT Books API: {n} best sellers this week."
                    if n else "The NYT didn't accept that key (or the Books API isn't enabled for it)."}
        if what in ("emby", "jellyfin"):
            label = what.capitalize()
            url = get(f"{what}.url").rstrip("/")
            if not url:
                return {"ok": False, "message": f"Enter your {label} address first."}
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.get(f"{url}/emby/System/Info/Public" if what == "emby" else f"{url}/System/Info/Public")
            info = r.json() if r.status_code == 200 else {}
            return {"ok": bool(info), "message": f"Found {label} server {info.get('ServerName', '')} "
                                                 f"(version {info.get('Version', '?')})." if info else f"No {label} server answered at that address."}
        if what == "oidc":
            if not (get("oidc.issuer") and get("oidc.client_id")):
                return {"ok": False, "message": "Enter the issuer URL and client ID first."}
            _oidc_conf.clear()
            conf = await oidc_config()
            return {"ok": True, "message": f"Found your provider at {conf.get('issuer')}. Try it from the sign-in page."}
        if what == "plex":
            if not get("plex.server_url"):
                ok = bool(get("plex.allowed"))
                return {"ok": ok, "message": "No server set: only the Plex accounts in the allow list can sign in."
                        if ok else "Enter your Plex server address (or an allow list of Plex usernames)."}
            mid = await plex_machine_id()
            return {"ok": bool(mid), "message": "Found your Plex server. People who can see it can sign in."
                    if mid else "No Plex server answered at that address."}
        if what == "smtp":
            to = (await req.json()).get("to") or u["email"] or u["kindle"]
            if not to:
                return {"ok": False, "message": "Enter an address to send the test to."}
            sender = smtp_sender() or "(not set)"
            stamp = mail_timestamp()
            paras = ["Good news: outgoing email from your Readhaus server is set up and working.",
                     "Send to Kindle can now deliver books from your library to your household's Kindles."]
            details = [("Sender address", sender), ("Sent to", to), ("Sent", stamp)]
            await asyncio.to_thread(
                send_mail, to, f"{BRAND_NAME} — Email delivery is working",
                branded_email_text("Email delivery is working", paras, details), None,
                branded_email_html("Email test", "Email delivery is working", paras, details))
            return {"ok": True, "message": f"Test email sent to {to}."}
        if what == "google":
            ok = bool(get("google.client_id") and get("google.client_secret") and get("google.allowed"))
            return {"ok": ok, "message": "Google sign-in is configured. Try it from the sign-in page."
                    if ok else "Add the client ID, client secret and at least one allowed email or @domain."}
    except HTTPException as e:
        return {"ok": False, "message": str(e.detail)}
    except httpx.HTTPError:
        return {"ok": False, "message": "Couldn't reach it from the Readhaus server."}
    raise HTTPException(404)


@app.get("/api/admin/health")
async def admin_health(req: Request):
    admin(req)
    warnings = []
    if not bindery_ready():
        warnings.append({"level": "error", "area": "bindery", "message": "Not connected to Bindery."})
    if flag("library.ebook_only") and _guard.get("audioFiles"):
        warnings.append({"level": "warn", "area": "ebookguard",
                         "message": f"{_guard['audioFiles']} audiobook file(s) found in the library. Readhaus only serves e-books."})
    if flag("library.ebook_only") and _guard.get("fixed"):
        warnings.append({"level": "info", "area": "ebookguard", "message": "E-books only: Readhaus undid a change in Bindery. "
                         + "; ".join(_guard["fixed"]) + "."})
    if not get("hardcover.token"):
        warnings.append({"level": "error", "area": "hardcover", "message": "No Hardcover token: Discover and search won't work."})
    else:
        days = (next_jan1() - dt.date.today()).days
        if days <= 30:
            warnings.append({"level": "warn", "area": "hardcover",
                             "message": f"Hardcover tokens expire every January 1 ({days} days left). Make a new one and paste it here after it expires."})
    if get("hardcover.token") and not hc_ok():
        warnings.append({"level": "warn", "area": "hardcover", "message": "Hardcover rejected the token" +
                         (" - using Open Library for now." if flag("metadata.fallback") else ".")})
    if not get("hardcover.token") and flag("metadata.fallback"):
        warnings[:] = [w for w in warnings if w["area"] != "hardcover"]
        warnings.append({"level": "info", "area": "openlibrary", "message": "No Hardcover token - Discover and search use Open Library (less data on new books)."})
    if not get("nyt.api_key"):
        pass   # NYT signups are invite-only now; "Top 10" covers this without a key
    if not get("smtp.host"):
        warnings.append({"level": "info", "area": "smtp", "message": "Send to Kindle is off until email (SMTP) is set up."})
    return {"warnings": warnings}


# ---------------------------------------------------------------- admin: users
@app.get("/api/admin/users")
async def admin_users(req: Request):
    admin(req)
    with db() as c:
        rows = c.execute("select id, username, display_name, source, email, is_admin, created_at from users order by username").fetchall()
    return [dict(r) | {"is_admin": bool(r["is_admin"])} for r in rows]


@app.post("/api/admin/users")
async def admin_add_user(req: Request):
    admin(req)
    b = await req.json()
    name, pw = (b.get("username") or "").strip(), b.get("password") or ""
    if len(name) < 2 or len(pw) < 8:
        raise HTTPException(400, "Username and a password of at least 8 characters are required")
    with db() as c:
        if c.execute("select 1 from users where username=?", (name,)).fetchone():
            raise HTTPException(409, "That username is taken")
        c.execute("insert into users(username, display_name, source, password_hash, is_admin) values (?,?,?,?,?)",
                  (name, b.get("displayName") or name, "local", hash_pw(pw), int(bool(b.get("admin")))))
    return {"message": f"Added {name}"}


@app.put("/api/admin/users/{uid}")
async def admin_edit_user(req: Request, uid: int):
    me_ = admin(req)
    b = await req.json()
    with db() as c:
        row = c.execute("select * from users where id=?", (uid,)).fetchone()
        if not row:
            raise HTTPException(404)
        if "admin" in b:
            if uid == me_["id"] and not b["admin"]:
                raise HTTPException(400, "You can't remove your own admin rights")
            c.execute("update users set is_admin=? where id=?", (int(bool(b["admin"])), uid))
        if b.get("password"):
            if row["source"] != "local":
                raise HTTPException(400, "Only local accounts have a Readhaus password")
            if len(b["password"]) < 8:
                raise HTTPException(400, "Use at least 8 characters")
            c.execute("update users set password_hash=? where id=?", (hash_pw(b["password"]), uid))
    return {"message": "Saved"}


@app.delete("/api/admin/users/{uid}")
async def admin_delete_user(req: Request, uid: int):
    me_ = admin(req)
    if uid == me_["id"]:
        raise HTTPException(400, "You can't remove yourself")
    with db() as c:
        c.execute("delete from users where id=?", (uid,))
    return {"message": "Removed"}


@app.get("/healthz")
async def healthz():
    return {"ok": True}



# ---------------------------------------------------------------- Shelfmark (optional second engine)
# Shelfmark (github.com/calibrain/shelfmark) searches the release sources its admin set up there and saves
# finished books to its own output folder. Readhaus lists what it finds and queues the copy a reader picks.
# Its API key is an admin key and release data can hold indexer links, so both stay on the server: the
# browser only ever gets a random token for each result.
SM_TOKEN_TTL = 50 * 60        # Shelfmark itself forgets search results after an hour
SM_SEARCH_TIMEOUT = 55        # stays under the usual 60 s reverse-proxy limit
SM_LIMIT = 40
_sm_found: dict[str, dict] = {}
_sm_jobs: dict[str, dict] = {}
_SM_AUDIO = re.compile(r"\b(audio ?books?|mp3|m4b|m4a|flac|aac|ogg|opus|unabridged|abridged)\b", re.I)
_SM_FORMAT = re.compile(r"\b(epub|azw3|mobi|pdf|fb2|cbz|cbr|djvu)\b", re.I)
_SM_STATES = {"queued": "queued", "resolving": "queued", "locating": "queued", "downloading": "downloading",
              "complete": "ready", "error": "failed", "cancelled": "failed"}


def shelfmark_on() -> bool:
    return flag("shelfmark.enabled") and bool(get("shelfmark.url"))


async def _sm(method: str, path: str, timeout: float = 15, **kw):
    if not get("shelfmark.url"):
        raise HTTPException(409, "Enter the Shelfmark address first.")
    headers = {"X-Api-Key": get("shelfmark.api_key")} if get("shelfmark.api_key") else {}
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.request(method, get("shelfmark.url").rstrip("/") + path, headers=headers, **kw)
    except httpx.TimeoutException:
        raise HTTPException(504, "Shelfmark took too long to answer. Try again in a minute.")
    except (httpx.HTTPError, httpx.InvalidURL):
        raise HTTPException(502, "Couldn't reach Shelfmark.")
    if r.status_code in (401, 403):
        raise HTTPException(502, "Shelfmark didn't accept the API key.")
    try:
        body = r.json()
    except ValueError:
        raise HTTPException(502, "Shelfmark sent an answer Readhaus couldn't read.")
    if r.status_code >= 400:
        print(f"shelfmark: {method} {path} answered HTTP {r.status_code}", flush=True)
        raise HTTPException(502, "Shelfmark couldn't do that right now. Try again in a minute.")
    return body


def _sm_prune():
    now = time.time()
    for store, ttl in ((_sm_found, SM_TOKEN_TTL), (_sm_jobs, 86400)):
        for k in [k for k, v in store.items() if now - v["t"] > ttl]:
            del store[k]
        while len(store) > 4000:
            del store[next(iter(store))]


def _sm_is_audio(r: dict) -> bool:
    return r.get("content_type") == "audiobook" or bool(_SM_AUDIO.search(f"{r.get('title') or ''} {r.get('format') or ''}"))


def _sm_rank(name: str, fmt: str, title: str, author: str) -> float:
    """Higher = more likely to be the book that was asked for."""
    words = lambda t: re.findall(r"[a-z0-9]+", t.lower().replace("'", "").replace("’", ""))
    have, want, who = words(name), words(title), words(author)
    score = 4.0 if f" {' '.join(want)} " in f" {' '.join(have)} " else 2.0 * len(set(want) & set(have)) / max(1, len(set(want)))
    if who and who[-1] in have:
        score += 3
    score += {"EPUB": 2, "AZW3": 1, "MOBI": 1, "CBZ": -2, "CBR": -2}.get(fmt, 0)
    if re.search(r"\b(comics?|graphic novel|manga|magazine)\b", name.replace(".", " "), re.I):
        score -= 3
    noise = {"epub", "mobi", "azw3", "pdf", "retail", "ebook", "the", "a", "an", "by"} | set(want) | set(who)
    return score - 0.15 * min(12, sum(1 for w in have if w not in noise))


@app.get("/api/shelfmark/status")
async def shelfmark_status(req: Request):
    current(req)
    return {"enabled": shelfmark_on()}


@app.get("/api/shelfmark/releases")
async def shelfmark_releases(req: Request, title: str = "", author: str = ""):
    u = current(req)
    if not shelfmark_on():
        raise HTTPException(409, "Shelfmark isn't turned on.")
    title, author = title.strip()[:200], author.strip()[:200]
    if len(title) < 2:
        raise HTTPException(400, "Enter a title to look for.")
    d = await _sm("GET", "/api/releases", SM_SEARCH_TIMEOUT, params={
        "provider": "manual", "book_id": "readhaus", "title": title, "author": author, "content_type": "ebook"})
    _sm_prune()
    found, seen, hidden = [], set(), 0
    for r in (d.get("releases") if isinstance(d, dict) else None) or []:
        if not isinstance(r, dict) or not r.get("source") or not r.get("source_id"):
            continue
        if flag("library.ebook_only") and _sm_is_audio(r):
            hidden += 1
            continue
        name = str(r.get("title") or title)
        same = (name.lower(), str(r.get("size") or ""))
        if same in seen:          # the same post listed by more than one indexer
            continue
        seen.add(same)
        m = _SM_FORMAT.search(name)
        fmt = str(r.get("format") or (m.group(1) if m else "")).upper()
        found.append((_sm_rank(name, fmt, title, author), name, fmt, r))
    found.sort(key=lambda f: -f[0])
    items = []
    for _, name, fmt, r in found[:SM_LIMIT]:
        tok = secrets.token_urlsafe(18)
        _sm_found[tok] = {"t": time.time(), "uid": u["id"], "release": r, "title": title if author else name, "author": author}
        items.append({"token": tok, "title": name, "format": fmt, "size": str(r.get("size") or ""),
                      "source": str(r.get("indexer") or r.get("source"))})
    return {"items": items, "hiddenAudio": hidden}


@app.post("/api/shelfmark/download")
async def shelfmark_download(req: Request):
    u = current(req)
    if not shelfmark_on():
        raise HTTPException(409, "Shelfmark isn't turned on.")
    b = await req.json()
    tok = str(b.get("token") or "") if isinstance(b, dict) else ""
    _sm_prune()
    f = _sm_found.get(tok)
    if not f or f["uid"] != u["id"]:
        raise HTTPException(410, "That result has expired. Search again.")
    if tok not in _sm_jobs:
        payload = f["release"] | {"title": f["title"], "content_type": "ebook"}
        if f["author"]:
            payload["author"] = f["author"]
        await _sm("POST", "/api/releases/download", 30, json=payload)
        _sm_jobs[tok] = {"t": time.time(), "uid": u["id"], "sid": str(f["release"]["source_id"])}
    return {"message": f"Getting “{f['title']}”", "job": tok}


@app.get("/api/shelfmark/job")
async def shelfmark_job(req: Request, id: str = ""):
    u = current(req)
    j = _sm_jobs.get(id)
    if not j or j["uid"] != u["id"]:
        raise HTTPException(404, "That download isn't being tracked any more.")
    d = await _sm("GET", "/api/status")
    for state, tasks in (d.items() if isinstance(d, dict) else ()):
        if isinstance(tasks, dict) and j["sid"] in tasks:
            try:
                pct = max(0, min(100, round(float(tasks[j["sid"]].get("progress") or 0))))
            except (TypeError, ValueError):
                pct = 0
            return {"state": _SM_STATES.get(state, "queued"), "progress": pct}
    return {"state": "unknown", "progress": 0}


# ---------------------------------------------------------------- book sources (optional OPDS feeds & custom providers)
# Optional extra places readers can find books: a built-in public-domain catalog (Project Gutenberg),
# any OPDS 1.2 / 2.0 catalog the admin adds, and generic custom HTTP providers. Everything is off by
# default, and normal search, Discover, Bindery, Calibre-Web and Send to Kindle are untouched when off.
import xml.etree.ElementTree as _ET
from urllib.parse import quote as _quote, urljoin as _urljoin, urlparse as _urlparse, parse_qsl as _parse_qsl, urlunparse as _urlunparse

SOURCES_PD_KEY = "sources.standard_ebooks_enabled"     # built-in public-domain source on/off
SOURCES_OPDS_KEY = "sources.opds_feeds"
SOURCES_CUSTOM_KEY = "sources.custom_providers"
PD_NAME = "Project Gutenberg"
PD_FEED = "https://www.gutenberg.org/ebooks/search.opds/"
PD_SEARCH = "https://www.gutenberg.org/ebooks/search.opds/?query={query}"
SOURCE_TIMEOUT = 10
SOURCE_MAX_FEED = 8 * 1024 * 1024
SOURCE_MAX_FILE = 60 * 1024 * 1024
SOURCE_SEARCH_BUDGET = 15
SOURCE_UA = f"Readhaus/{VERSION} (+https://github.com/cnewman402/readhaus)"
SOURCE_LINK_TTL = 6 * 3600


def _sget(key: str, default: str = "") -> str:
    with db() as c:
        row = c.execute("select value from settings where key=?", (key,)).fetchone()
    return row[0] if row is not None and row[0] != "" else default


def _slist(key: str) -> list[dict]:
    try:
        v = json.loads(_sget(key, "[]"))
        return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []
    except ValueError:
        return []


def pd_enabled() -> bool:
    return _sget(SOURCES_PD_KEY, "false").strip().lower() in ("1", "true", "yes", "on")


def _clean_url(u, label: str, required: bool = True) -> str:
    u = str(u or "").strip()
    if not u:
        if required:
            raise HTTPException(400, f"{label} is required")
        return ""
    p = _urlparse(u)
    if p.scheme not in ("http", "https") or not p.netloc:
        raise HTTPException(400, f"{label} must start with http:// or https://")
    if len(u) > 2000:
        raise HTTPException(400, f"{label} is too long")
    return u


def _as_bool(v, default=True) -> bool:
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _new_id() -> str:
    return secrets.token_hex(6)


def _merge_secret(entry: dict, old: dict, field: str):
    """Blank or missing = keep the saved secret; clear_<field>: true = remove it."""
    if _as_bool(entry.get(f"clear_{field}"), False):
        return ""
    v = entry.get(field)
    if v is None or str(v).strip() == "":
        return old.get(field, "") or ""
    return str(v).strip()


def _save_sources(b: dict):
    _save_presets(b)
    if "ingest_dir" in b:
        v = str(b.get("ingest_dir") or "").strip()
        if v and not v.startswith("/"):
            raise HTTPException(400, "The import folder must be an absolute path inside the Readhaus container, like /cwa-ingest")
        put(SOURCES_INGEST_KEY, v)
    if "opds_feeds" in b:
        feeds = b["opds_feeds"]
        if not isinstance(feeds, list) or len(feeds) > 50:
            raise HTTPException(400, "OPDS feeds must be a list of up to 50 entries")
        old = {f.get("id"): f for f in _slist(SOURCES_OPDS_KEY)}
        out = []
        for i, f in enumerate(feeds, 1):
            if not isinstance(f, dict):
                raise HTTPException(400, "Each OPDS feed must be an object")
            prev = old.get(f.get("id"), {})
            name = str(f.get("name") or "").strip()[:120]
            url = _clean_url(f.get("url"), f"Feed URL for OPDS feed {i}")
            if not name:
                name = _urlparse(url).hostname or f"OPDS feed {i}"
            out.append({
                "id": prev.get("id") or _new_id(),
                "name": name,
                "url": url,
                "search_url": _clean_url(f.get("search_url"), f"Search URL for {name}", required=False),
                "username": str(f.get("username") or "").strip()[:200],
                "password": _merge_secret(f, prev, "password"),
                "token": _merge_secret(f, prev, "token"),
                "enabled": _as_bool(f.get("enabled"), True),
            })
        put(SOURCES_OPDS_KEY, json.dumps(out))
    if "custom_providers" in b:
        provs = b["custom_providers"]
        if not isinstance(provs, list) or len(provs) > 50:
            raise HTTPException(400, "Custom providers must be a list of up to 50 entries")
        old = {p.get("id"): p for p in _slist(SOURCES_CUSTOM_KEY)}
        out = []
        for i, p in enumerate(provs, 1):
            if not isinstance(p, dict):
                raise HTTPException(400, "Each custom provider must be an object")
            prev = old.get(p.get("id"), {})
            url = _clean_url(p.get("url"), f"URL for custom provider {i}")
            name = str(p.get("name") or "").strip()[:120] or (_urlparse(url).hostname or f"Provider {i}")
            sp = str(p.get("search_path") or "").strip()[:2000]
            if sp and not (sp.startswith("/") or sp.startswith("?") or sp.startswith("http://") or sp.startswith("https://")
                           or "{query}" in sp):
                sp = "/" + sp
            if sp.startswith(("http://", "https://")):
                _clean_url(sp, f"Search path for {name}")
            hdr = str(p.get("auth_header") or "").strip()[:100]
            if hdr and not re.fullmatch(r"[A-Za-z0-9!#$%&'*+.^_\x60|~-]+", hdr):
                raise HTTPException(400, f"The auth header name for {name} isn't a valid HTTP header name")
            out.append({
                "id": prev.get("id") or _new_id(),
                "name": name,
                "url": url,
                "search_path": sp,
                "auth_header": hdr,
                "api_key": _merge_secret(p, prev, "api_key"),
                "enabled": _as_bool(p.get("enabled"), True),
                "notes": str(p.get("notes") or "").strip()[:500],
            })
        put(SOURCES_CUSTOM_KEY, json.dumps(out))


def _sources_public() -> dict:
    feeds = [{k: f.get(k, "") for k in ("id", "name", "url", "search_url", "username")}
             | {"enabled": bool(f.get("enabled", True)), "has_password": bool(f.get("password")),
                "has_token": bool(f.get("token"))} for f in _slist(SOURCES_OPDS_KEY)]
    provs = [{k: p.get(k, "") for k in ("id", "name", "url", "search_path", "auth_header", "notes")}
             | {"enabled": bool(p.get("enabled", True)), "has_api_key": bool(p.get("api_key"))}
             for p in _slist(SOURCES_CUSTOM_KEY)]
    return {"standard_ebooks_enabled": preset_on("gutenberg"),
            "public_domain": {"name": PD_NAME, "url": PD_FEED, "enabled": preset_on("gutenberg")},
            "presets": _presets_public(), "ingest": ingest_status(),
            "ingest_dir": _sget(SOURCES_INGEST_KEY, ""), "ingest_env": os.environ.get("INGEST_DIR", ""),
            "opds_feeds": feeds, "custom_providers": provs}


@app.get("/api/admin/sources")
async def admin_sources(req: Request):
    admin(req)
    return _sources_public()


@app.put("/api/admin/sources")
async def admin_save_sources(req: Request):
    admin(req)
    b = await req.json()
    if not isinstance(b, dict):
        raise HTTPException(400, "Expected an object")
    _save_sources(b)
    return {"message": "Book sources saved"} | _sources_public()


# ---------------- HTTP helpers
async def _src_fetch(url: str, headers: dict | None = None, auth=None, limit: int = SOURCE_MAX_FEED):
    """GET with a 10 s timeout and a size cap. Returns (status, content_type, bytes, final_url)."""
    h = {"User-Agent": SOURCE_UA, "Accept": "application/atom+xml, application/opds+json, application/json;q=0.9, */*;q=0.5"}
    h.update(headers or {})
    async with httpx.AsyncClient(timeout=SOURCE_TIMEOUT, follow_redirects=True, headers=h, auth=auth) as c:
        async with c.stream("GET", url) as r:
            buf = bytearray()
            async for chunk in r.aiter_bytes():
                buf += chunk
                if len(buf) > limit:
                    raise HTTPException(502, "The response was too large")
            return r.status_code, (r.headers.get("content-type") or "").lower(), bytes(buf), str(r.url)


def _opds_auth(feed: dict):
    headers, auth = {}, None
    if feed.get("token"):
        headers["Authorization"] = "Bearer " + feed["token"]
    if feed.get("username") or feed.get("password"):
        auth = httpx.BasicAuth(feed.get("username") or "", feed.get("password") or "")
    return headers, auth


def _prov_headers(p: dict) -> dict:
    key, name = p.get("api_key") or "", (p.get("auth_header") or "").strip()
    if not key:
        return {}
    name = name or "Authorization"
    if name.lower() == "authorization" and " " not in key:
        key = "Bearer " + key
    return {name: key}


def _http_problem(status: int, what: str = "catalog") -> str:
    if status in (401, 403):
        return f"The {what} refused access (HTTP {status}). Check the username, password, token or API key."
    if status == 404:
        return f"Nothing was found at that address (HTTP 404)."
    return f"The {what} answered with HTTP {status}."


def _net_problem(e: Exception) -> str:
    if isinstance(e, httpx.TimeoutException):
        return f"Timed out after {SOURCE_TIMEOUT} seconds."
    if isinstance(e, HTTPException):
        return str(e.detail)
    if isinstance(e, httpx.InvalidURL):
        return "That address isn't a valid URL."
    return "Couldn't reach that address from the Readhaus server."


# ---------------- OPDS parsing (stdlib only)
def _ln(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _txt(el) -> str:
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def _fill_template(tpl: str, q: str) -> str:
    enc = _quote(q, safe="")
    tpl = tpl.replace("{searchTerms?}", enc).replace("{searchTerms}", enc).replace("{query}", enc)
    tpl = tpl.replace("{?query}", "?query=" + enc).replace("{&query}", "&query=" + enc)
    return tpl


def _has_placeholder(tpl: str) -> bool:
    return any(p in tpl for p in ("{searchTerms", "{query}", "{?query}", "{&query}"))


def _parse_atom(body: bytes, base: str) -> dict:
    try:
        root = _ET.fromstring(body)
    except _ET.ParseError:
        raise ValueError("not XML")
    if _ln(root.tag) != "feed":
        raise ValueError("not an Atom feed")
    title, search, entries = "", "", []
    for ch in root:
        n = _ln(ch.tag)
        if n == "title" and not title:
            title = _txt(ch)
        elif n == "link" and ch.get("rel") == "search" and not search:
            search = _urljoin(base, ch.get("href", ""))
            search_type = (ch.get("type") or "").lower()
            if "opensearchdescription" in search_type:
                search = "osd:" + search
        elif n == "entry":
            entries.append(_atom_entry(ch, base))
    return {"title": title, "search": search, "entries": entries, "format": "opds1"}


def _atom_entry(e, base: str) -> dict:
    d = {"title": "", "author": "", "image": "", "links": [], "detail": "", "summary": ""}
    content_text = ""
    for ch in e:
        n = _ln(ch.tag)
        if n == "title":
            d["title"] = _txt(ch)
        elif n == "author":
            for a in ch:
                if _ln(a.tag) == "name" and _txt(a):
                    d["author"] = (d["author"] + ", " if d["author"] else "") + _txt(a)
        elif n in ("summary",) and not d["summary"]:
            d["summary"] = _txt(ch)[:600]
        elif n == "content":
            content_text = _txt(ch)
        elif n == "link":
            rel, href, typ = ch.get("rel") or "", ch.get("href") or "", (ch.get("type") or "").lower()
            if not href:
                continue
            full = href if href.startswith("data:") else _urljoin(base, href)
            if "acquisition" in rel:
                d["links"].append({"href": full, "type": typ, "title": ch.get("title") or ""})
            elif "image" in rel and not href.startswith("data:"):
                if not d["image"] or rel.endswith("/image"):
                    d["image"] = full
            elif (rel in ("subsection", "alternate") and "atom" in typ) or "profile=opds-catalog" in typ and rel == "subsection":
                if not d["detail"]:
                    d["detail"] = full
            elif not rel and "atom" in typ and not d["detail"]:
                d["detail"] = full
    if not d["author"] and content_text and len(content_text) <= 120 and not re.fullmatch(r"[\d,]+ downloads?", content_text):
        d["author"] = content_text
    if not d["summary"] and content_text and len(content_text) > 120:
        d["summary"] = content_text[:600]
    return d


def _jlist(v) -> list:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def _jnames(v) -> str:
    names = []
    for a in _jlist(v):
        if isinstance(a, str):
            names.append(a)
        elif isinstance(a, dict):
            nm = a.get("name")
            if isinstance(nm, dict):
                nm = nm.get("en") or next(iter(nm.values()), "")
            if nm:
                names.append(str(nm))
    return ", ".join(names[:3])


def _jtitle(v) -> str:
    if isinstance(v, dict):
        v = v.get("en") or next(iter(v.values()), "")
    return str(v or "")


def _parse_opds2(body: bytes, base: str) -> dict:
    try:
        doc = json.loads(body)
    except ValueError:
        raise ValueError("not JSON")
    if not isinstance(doc, dict):
        raise ValueError("not an OPDS 2 feed")
    search = ""
    for l in _jlist(doc.get("links")):
        if isinstance(l, dict) and "search" in _jlist(l.get("rel")) and l.get("href"):
            search = _urljoin(base, _fill_keep(l["href"]))
            if l.get("templated") and not _has_placeholder(search):
                pass
            break
    entries = []
    for p in _jlist(doc.get("publications")):
        if not isinstance(p, dict):
            continue
        m = p.get("metadata") or {}
        d = {"title": _jtitle(m.get("title")), "author": _jnames(m.get("author")), "image": "", "links": [], "detail": "",
             "summary": str(m.get("description") or "")[:600]}
        for l in _jlist(p.get("links")):
            if isinstance(l, dict) and l.get("href") and (not l.get("rel") or any("acquisition" in str(r) for r in _jlist(l.get("rel")))):
                d["links"].append({"href": _urljoin(base, l["href"]), "type": str(l.get("type") or "").lower(),
                                   "title": str(l.get("title") or "")})
        for im in _jlist(p.get("images")):
            if isinstance(im, dict) and im.get("href"):
                d["image"] = _urljoin(base, im["href"])
                break
        entries.append(d)
    for g in _jlist(doc.get("groups")):
        if isinstance(g, dict):
            for p in _jlist(g.get("publications")):
                if isinstance(p, dict):
                    sub = _parse_opds2(json.dumps({"publications": [p]}).encode(), base)
                    entries.extend(sub["entries"])
    if not entries:
        for nv in _jlist(doc.get("navigation")):
            if isinstance(nv, dict) and nv.get("href"):
                entries.append({"title": _jtitle(nv.get("title")), "author": "", "image": "", "links": [],
                                "detail": _urljoin(base, nv["href"]) if "json" in str(nv.get("type") or "json") or True else "",
                                "summary": ""})
    return {"title": _jtitle((doc.get("metadata") or {}).get("title")), "search": search, "entries": entries, "format": "opds2"}


def _fill_keep(h: str) -> str:
    return h


def parse_opds(body: bytes, ctype: str, base: str) -> dict:
    s = body.lstrip()[:1]
    if "json" in ctype or s in (b"{", b"["):
        return _parse_opds2(body, base)
    return _parse_atom(body, base)


async def _osd_template(url: str, headers: dict, auth) -> str:
    try:
        st, ct, body, final = await _src_fetch(url, headers, auth, limit=512 * 1024)
        if st != 200:
            return ""
        root = _ET.fromstring(body)
    except (httpx.HTTPError, HTTPException, _ET.ParseError, ValueError):
        return ""
    best = ""
    for u in root.iter():
        if _ln(u.tag) == "Url" and u.get("template"):
            t = (u.get("type") or "").lower()
            if not best or "atom" in t or "opds" in t:
                best = _urljoin(url, u.get("template"))
                if "atom" in t or "opds" in t:
                    break
    return best


def _pick_epub(links: list) -> dict | None:
    epubs = [l for l in links if "epub" in l["type"]]
    if epubs:
        # prefer editions with images when a catalog offers both
        def rank(l):
            h = (l["href"] + " " + l["title"]).lower()
            return ("noimages" in h or "no images" in h, "epub3" in h)
        epubs.sort(key=rank)
        return epubs[0]
    return None


def _pick_other(links: list) -> dict | None:
    for want in ("kepub", "mobipocket", "azw", "pdf"):
        for l in links:
            if want in l["type"]:
                return l
    return links[0] if links else None


# ---------------- signed download links (the browser never sees source credentials)
def _sign_link(payload: dict) -> str:
    raw = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
    sig = hmac.new(_secret().encode(), raw.encode(), hashlib.sha256).hexdigest()[:32]
    return raw + "." + sig


def _unsign_link(tok: str) -> dict:
    try:
        raw, sig = tok.rsplit(".", 1)
        good = hmac.new(_secret().encode(), raw.encode(), hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(sig, good):
            raise ValueError
        p = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    except Exception:
        raise HTTPException(400, "That download link isn't valid")
    if time.time() - float(p.get("t", 0)) > SOURCE_LINK_TTL:
        raise HTTPException(410, "That download link has expired. Search again.")
    return p


def _source_for(kind: str, sid: str) -> dict | None:
    if kind == "pd":
        return {"id": "pd", "name": PD_NAME, "enabled": preset_on("gutenberg")} if preset_on("gutenberg") else None
    if kind == "preset":
        if sid not in PRESET_IDS or not preset_on(sid):
            return None
        return _se_feed() if sid == "standard_ebooks" else {"id": sid}
    key = SOURCES_OPDS_KEY if kind == "opds" else SOURCES_CUSTOM_KEY
    for s in _slist(key):
        if s.get("id") == sid and s.get("enabled", True):
            return s
    return None


def _result_item(e: dict, kind: str, sid: str) -> dict:
    epub = _pick_epub(e["links"])
    other = None if epub else _pick_other(e["links"])
    link = epub or other
    item = {"title": e["title"], "author": e["author"], "image": e["image"] if e["image"].startswith(("http://", "https://")) else "",
            "summary": e.get("summary", ""), "format": "", "download": "", "kindle": ""}
    if link:
        ext = ".epub" if epub else (mimetypes.guess_extension(link["type"].split(";")[0]) or "")
        item["format"] = "EPUB" if epub else (link["type"].split("/")[-1].split(";")[0].upper() or "File")
        tok = _sign_link({"k": kind, "s": sid, "u": link["href"], "n": e["title"], "x": ext, "t": int(time.time())})
        item["download"] = "/api/sources/file?t=" + _quote(tok, safe="")
        item["token"] = tok
    if not link and e.get("detail") and e["detail"].startswith(("http://", "https://")):
        d = e["detail"]
        # Project Gutenberg per-book feeds map to the book's web page; other catalogs get the feed's HTML alternate if known
        m = re.match(r"^(https?://www\.gutenberg\.org/ebooks/\d+)\.opds$", d)
        item["open_url"] = m.group(1) if m else ""
    else:
        item.setdefault("open_url", "")
    return item


async def _resolve_details(entries: list, headers: dict, auth, limit: int = 12) -> list:
    """Catalogs like Project Gutenberg list search hits as links to a per-book feed: open the first few."""
    todo = [e for e in entries if not e["links"] and e["detail"]][:limit]
    sem = asyncio.Semaphore(4)

    async def one(e):
        async with sem:
            try:
                st, ct, body, final = await _src_fetch(e["detail"], headers, auth)
                if st != 200:
                    return
                d = parse_opds(body, ct, final)
                inner = [x for x in d["entries"] if x["links"]]
                if inner:
                    x = dict(inner[0])
                    # a book can be split over several entries (e.g. editions with and without images): keep every link
                    x["links"] = [l for xi in inner for l in xi["links"]]
                    x["image"] = next((xi["image"] for xi in inner if xi["image"]), "")
                    e["links"] = x["links"]
                    e["image"] = x["image"] or e["image"]
                    e["author"] = x["author"] or e["author"]
                    e["summary"] = x["summary"] or e["summary"]
                    e["title"] = e["title"] or x["title"]
            except (httpx.HTTPError, HTTPException, ValueError):
                return
    await asyncio.gather(*(one(e) for e in todo))
    return entries


async def opds_search(feed: dict, q: str, kind: str = "opds", limit: int = 12) -> list[dict]:
    headers, auth = _opds_auth(feed)
    root_url = feed["url"]
    target = ""
    if feed.get("search_url"):
        su = feed["search_url"]
        target = _fill_template(su, q) if _has_placeholder(su) else su + ("&" if "?" in su else "?") + "q=" + _quote(q, safe="")
    else:
        st, ct, body, final = await _src_fetch(root_url, headers, auth)
        if st != 200:
            raise HTTPException(502, _http_problem(st))
        d = parse_opds(body, ct, final)
        s = d["search"]
        if s.startswith("osd:"):
            s = await _osd_template(s[4:], headers, auth)
        if s:
            target = _fill_template(s, q) if _has_placeholder(s) else s + ("&" if "?" in s else "?") + "q=" + _quote(q, safe="")
        else:
            words = [w for w in q.lower().split() if w]
            hits = [e for e in d["entries"] if all(w in (e["title"] + " " + e["author"]).lower() for w in words)]
            hits = await _resolve_details(hits, headers, auth)
            return [_result_item(e, kind, feed["id"]) for e in hits[:limit] if e["title"]]
    st, ct, body, final = await _src_fetch(target, headers, auth)
    if st != 200:
        raise HTTPException(502, _http_problem(st))
    d = parse_opds(body, ct, final)
    # skip catalog navigation rows (Authors / Subjects / Bookshelves lists) that aren't books
    def _is_book_row(e):
        if e["links"] or not e["detail"]:
            return True
        if re.search(r"/ebooks/\d+\.opds", e["detail"]):
            return True
        return not re.search(r"/(authors?|subjects?|bookshelves|categor(y|ies))/", e["detail"])
    entries = [e for e in d["entries"] if e["title"] and _is_book_row(e)]
    entries = await _resolve_details(entries, headers, auth)
    return [_result_item(e, kind, feed["id"]) for e in entries[:limit]]


# ---------------- custom providers
def provider_search_url(p: dict, q: str) -> str:
    base, sp = p["url"], (p.get("search_path") or "").strip()
    enc = _quote(q, safe="")
    if not sp:
        if "{query}" in base:
            return base.replace("{query}", enc)
        return base + ("&" if "?" in base else "?") + "q=" + enc
    if sp.startswith(("http://", "https://")):
        u = sp
    elif sp.startswith("?"):
        u = base.split("?")[0] + sp
    else:
        u = base.rstrip("/") + "/" + sp.lstrip("/")
    return u.replace("{query}", enc) if "{query}" in u else u + ("&" if "?" in u else "?") + "q=" + enc


def _prov_items(doc) -> list:
    if isinstance(doc, list):
        return [x for x in doc if isinstance(x, dict)]
    if isinstance(doc, dict):
        for k in ("results", "books", "items", "data", "docs", "entries", "publications"):
            v = doc.get(k)
            if isinstance(v, list):
                return [x for x in v if isinstance(x, dict)]
            if isinstance(v, dict):
                inner = _prov_items(v)
                if inner:
                    return inner
    return []


def _prov_link(x: dict, base: str) -> tuple[str, str]:
    """Return (epub_or_file_url, page_url) from common JSON shapes."""
    cands = []
    for k in ("epub", "epub_url", "epubUrl", "download_url", "downloadUrl", "download"):
        v = x.get(k)
        if isinstance(v, str) and v:
            cands.append((v, "epub" if "epub" in k else ""))
    fm = x.get("formats")
    if isinstance(fm, dict):
        for t, v in fm.items():
            if isinstance(v, str):
                cands.append((v, t.lower()))
    for l in _jlist(x.get("links")):
        if isinstance(l, dict) and l.get("href"):
            cands.append((l["href"], str(l.get("type") or "").lower() + " " + str(l.get("rel") or "")))
        elif isinstance(l, str):
            cands.append((l, ""))
    file_url = ""
    for v, t in cands:
        if "epub" in t or v.lower().split("?")[0].endswith(".epub"):
            file_url = v
            break
    if not file_url:
        for v, t in cands:
            if t and "html" not in t:
                file_url = v
                break
    page = ""
    for k in ("url", "link", "page", "href"):
        v = x.get(k)
        if isinstance(v, str) and v and v != file_url:
            page = v
            break
    fix = lambda u: _urljoin(base, u) if u and not u.startswith(("http://", "https://")) else u
    return fix(file_url), fix(page)


async def provider_search(p: dict, q: str, limit: int = 12) -> dict:
    url = provider_search_url(p, q)
    st, ct, body, final = await _src_fetch(url, _prov_headers(p) | {"Accept": "application/json, */*;q=0.5"})
    out = {"items": [], "open_url": "", "status_code": st}
    if st != 200:
        raise HTTPException(502, _http_problem(st, "provider"))
    doc = None
    if "json" in ct or body.lstrip()[:1] in (b"{", b"["):
        try:
            doc = json.loads(body)
        except ValueError:
            doc = None
    if doc is None and body.lstrip()[:1] == b"<" and b"<feed" in body[:2000]:
        try:
            d = parse_opds(body, ct, final)
            entries = [e for e in d["entries"] if e["title"]]
            entries = await _resolve_details(entries, _prov_headers(p), None)
            out["items"] = [_result_item(e, "custom", p["id"]) for e in entries[:limit]]
            return out
        except (ValueError, _ET.ParseError):
            pass
    if isinstance(doc, dict) and isinstance(doc.get("publications"), list):
        try:
            d = _parse_opds2(body, final)
            out["items"] = [_result_item(e, "custom", p["id"]) for e in d["entries"][:limit] if e["title"]]
            return out
        except ValueError:
            pass
    if doc is None:
        if urlparse_http(final):
            out["open_url"] = final
        return out
    for x in _prov_items(doc)[:limit]:
        title = _jtitle(x.get("title") or x.get("name"))
        if not title:
            continue
        author = _jnames(x.get("author") or x.get("authors") or x.get("author_name"))
        file_url, page = _prov_link(x, final)
        img_ = x.get("cover") or x.get("image") or x.get("cover_url") or ""
        if isinstance(img_, dict):
            img_ = img_.get("url") or ""
        item = {"title": title, "author": author, "image": img_ if isinstance(img_, str) and img_.startswith(("http://", "https://")) else "",
                "summary": "", "format": "", "download": "", "open_url": page if page.startswith(("http://", "https://")) else ""}
        if file_url.startswith(("http://", "https://")):
            is_epub = file_url.lower().split("?")[0].endswith(".epub") or "epub" in json.dumps(x.get("formats") or "").lower()
            tok = _sign_link({"k": "custom", "s": p["id"], "u": file_url, "n": title, "x": ".epub" if is_epub else "", "t": int(time.time())})
            item["download"] = "/api/sources/file?t=" + _quote(tok, safe="")
            item["token"] = tok
            item["format"] = "EPUB" if is_epub else "File"
        out["items"].append(item)
    return out


def urlparse_http(u: str) -> bool:
    return _urlparse(u).scheme in ("http", "https")


def sources_enabled() -> bool:
    return any(preset_on(p) for p in PRESET_IDS) or any(f.get("enabled", True) for f in _slist(SOURCES_OPDS_KEY)) \
        or any(p.get("enabled", True) for p in _slist(SOURCES_CUSTOM_KEY))


@app.get("/api/sources/search")
async def sources_search(req: Request, q: str = ""):
    current(req)
    q = q.strip()
    if not sources_enabled():
        return {"enabled": False, "groups": []}
    if not q:
        return {"enabled": True, "groups": []}
    jobs = []
    for pr in PRESETS:
        if preset_on(pr["id"]):
            jobs.append(("preset", pr["id"], pr["name"], preset_search(pr["id"], q)))
    for f in _slist(SOURCES_OPDS_KEY):
        if f.get("enabled", True):
            jobs.append(("opds", f["id"], f.get("name") or "OPDS feed", opds_search(f, q)))
    for p in _slist(SOURCES_CUSTOM_KEY):
        if p.get("enabled", True):
            jobs.append(("custom", p["id"], p.get("name") or "Provider", provider_search(p, q)))
    async def bounded(coro):
        return await asyncio.wait_for(coro, SOURCE_SEARCH_BUDGET)
    results = await asyncio.gather(*(bounded(j[3]) for j in jobs), return_exceptions=True)
    groups = []
    for (kind, sid, name, _), r in zip(jobs, results):
        g = {"kind": kind, "id": sid, "name": name, "items": [], "open_url": "", "error": ""}
        if isinstance(r, asyncio.TimeoutError):
            g["error"] = f"{name} took longer than {SOURCE_SEARCH_BUDGET} seconds and was skipped."
        elif isinstance(r, BaseException):
            g["error"] = str(r.detail) if isinstance(r, HTTPException) and r.status_code == 400 else \
                (_net_problem(r) if not isinstance(r, ValueError) else "That source didn't return a catalog Readhaus could read.")
        elif isinstance(r, dict):
            g["items"], g["open_url"] = r["items"], r.get("open_url", "")
        else:
            g["items"] = r
        groups.append(g)
    return {"enabled": True, "groups": groups, "kindleReady": bool(current(req)["kindle"] and get("smtp.host"))}


async def _source_file(tok: str) -> tuple[bytes, str, str]:
    p = _unsign_link(tok)
    src = _source_for(p.get("k", ""), p.get("s", ""))
    if not src:
        raise HTTPException(404, "That book source is no longer available")
    url = p.get("u", "")
    if not urlparse_http(url):
        raise HTTPException(400, "That download link isn't valid")
    if p["k"] == "custom":
        headers, auth = _prov_headers(src), None
    elif p["k"] == "opds" or (p["k"] == "preset" and p.get("s") == "standard_ebooks"):
        headers, auth = _opds_auth(src)
    else:
        headers, auth = {}, None
    try:
        st, ct, body, final = await _src_fetch(url, headers | {"Accept": "*/*"}, auth, limit=SOURCE_MAX_FILE)
    except (httpx.HTTPError, HTTPException) as e:
        raise HTTPException(502, _net_problem(e))
    if st != 200:
        raise HTTPException(502, _http_problem(st, "source"))
    if "html" in ct and not body[:2] == b"PK":
        raise HTTPException(502, "The source returned a web page instead of a book file.")
    ext = p.get("x") or (".epub" if body[:2] == b"PK" else mimetypes.guess_extension(ct.split(";")[0]) or ".bin")
    name = re.sub(r'[\\/:*?"<>|\r\n]+', " ", p.get("n") or "book").strip()[:120] or "book"
    media = "application/epub+zip" if ext == ".epub" else (ct.split(";")[0] or "application/octet-stream")
    return body, name + ext, media


@app.get("/api/sources/file")
async def sources_file(req: Request, t: str = ""):
    current(req)
    body, filename, media = await _source_file(t)
    from urllib.parse import quote as _q
    return Response(body, media_type=media, headers={
        "Content-Disposition": f"attachment; filename=\"{filename.encode('ascii', 'ignore').decode() or 'book'}\"; filename*=UTF-8''{_q(filename)}"})


@app.post("/api/sources/kindle")
async def sources_kindle(req: Request):
    u = current(req)
    if not u["kindle"]:
        raise HTTPException(400, "Add your Kindle email in Settings first")
    b = await req.json()
    body, filename, media = await _source_file(str(b.get("token") or ""))
    if not filename.lower().endswith(".epub"):
        raise HTTPException(400, "Only EPUB files can be sent to a Kindle from here. Use Get EPUB / Download instead.")
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / filename
        p.write_bytes(body)
        await asyncio.to_thread(send_mail, u["kindle"], p.stem, "Sent from Readhaus", p)
    return {"message": f"Sent to {u['kindle']}"}


# ---------------- admin: test a source
def _draft_entry(kind: str, b: dict) -> dict:
    """Build the entry to test: the values typed in the form, with saved secrets filled in when left blank."""
    draft = b.get("entry") if isinstance(b.get("entry"), dict) else {}
    sid = b.get("id") or draft.get("id")
    saved = {}
    if sid:
        saved = next((x for x in _slist(SOURCES_OPDS_KEY if kind == "opds" else SOURCES_CUSTOM_KEY) if x.get("id") == sid), {})
    e = dict(saved)
    for k, v in draft.items():
        if k in ("password", "token", "api_key") and (v is None or str(v).strip() == ""):
            continue
        e[k] = v
    return e


@app.post("/api/admin/sources/test")
async def admin_sources_test(req: Request):
    admin(req)
    b = await req.json()
    kind = str(b.get("kind") or "").strip()
    if kind == "preset" or (kind in ("public_domain", "pd", "gutenberg") and b.get("preset")):
        pid = str(b.get("preset") or b.get("id") or "")
        return await preset_test(pid, b.get("entry") if isinstance(b.get("entry"), dict) else None)
    if kind in ("public_domain", "pd", "gutenberg"):
        return await preset_test("gutenberg")
        feed = {"id": "pd", "url": PD_FEED, "search_url": PD_SEARCH}
        try:
            st, ct, body, final = await _src_fetch(PD_FEED)
            if st != 200:
                return {"ok": False, "message": _http_problem(st)}
            d = parse_opds(body, ct, final)
            hits = await opds_search(feed, "pride and prejudice", "pd", limit=5)
            eps = sum(1 for h in hits if h["download"])
            return {"ok": True, "title": d["title"] or PD_NAME, "entries_count": len(d["entries"]), "search_supported": True,
                    "message": f"Connected to {PD_NAME}: {len(d['entries'])} books listed, search works, "
                               f"and {eps} of {len(hits)} sample results have an EPUB."}
        except (httpx.HTTPError, HTTPException, ValueError) as e:
            return {"ok": False, "message": _net_problem(e) if not isinstance(e, ValueError) else f"{PD_NAME} didn't return an OPDS catalog."}
    if kind == "opds":
        f = _draft_entry("opds", b)
        try:
            url = _clean_url(f.get("url"), "Feed URL")
        except HTTPException as e:
            return {"ok": False, "message": str(e.detail)}
        headers, auth = _opds_auth(f)
        try:
            st, ct, body, final = await _src_fetch(url, headers, auth)
            if st != 200:
                return {"ok": False, "status_code": st, "message": _http_problem(st)}
            try:
                d = parse_opds(body, ct, final)
            except ValueError:
                return {"ok": False, "status_code": st, "message": "That address answered, but it isn't an OPDS catalog (no Atom feed or OPDS JSON)."}
            search_ok = bool(f.get("search_url") or d["search"])
            fmt = "OPDS 2.0 JSON" if d["format"] == "opds2" else "OPDS 1.2"
            n = len(d["entries"])
            title = d["title"] or f.get("name") or "OPDS catalog"
            return {"ok": True, "status_code": st, "title": title, "entries_count": n, "search_supported": search_ok,
                    "message": f"Connected to “{title}” ({fmt}): {n} entr{'y' if n == 1 else 'ies'}"
                               + (", search supported." if search_ok else ", no search link advertised (Readhaus will filter the catalog listing).")}
        except (httpx.HTTPError, HTTPException) as e:
            return {"ok": False, "message": _net_problem(e)}
    if kind in ("custom", "provider"):
        p = _draft_entry("custom", b)
        try:
            base = _clean_url(p.get("url"), "Provider URL")
        except HTTPException as e:
            return {"ok": False, "message": str(e.detail)}
        p["url"] = base
        target = provider_search_url(p, "test") if (p.get("search_path") or "{query}" in base) else base
        try:
            st, ct, body, final = await _src_fetch(target, _prov_headers(p) | {"Accept": "application/json, */*;q=0.5"})
        except (httpx.HTTPError, HTTPException) as e:
            return {"ok": False, "message": _net_problem(e)}
        if st in (401, 403):
            return {"ok": False, "status_code": st, "message": _http_problem(st, "provider")}
        if st >= 500 or st == 404:
            return {"ok": False, "status_code": st, "message": _http_problem(st, "provider")}
        note = ""
        if "json" in ct or body.lstrip()[:1] in (b"{", b"["):
            try:
                n = len(_prov_items(json.loads(body)))
                note = f" It returned JSON with {n} result(s) for a test search." if target != base else f" It returned JSON with {n} item(s)."
            except ValueError:
                note = ""
        elif "html" in ct:
            note = " It returned a web page; readers will get a link to open its search."
        return {"ok": True, "status_code": st, "message": f"Reached {p.get('name') or _urlparse(base).hostname} (HTTP {st}).{note}"}
    raise HTTPException(400, "kind must be public_domain, opds or custom")



# ---------------- Legal & open-access presets
SOURCES_PRESETS_KEY = "sources.presets"
SE_FEED = "https://standardebooks.org/feeds/opds"
PRESETS = [
    {"id": "gutenberg", "name": "Project Gutenberg", "site": "https://www.gutenberg.org/",
     "desc": "Over 75,000 free public-domain e-books, with EPUB downloads. No account needed."},
    {"id": "standard_ebooks", "name": "Standard Ebooks", "site": "https://standardebooks.org/",
     "desc": "Carefully produced public-domain e-books. Its OPDS feed needs a free Standard Ebooks Patrons Circle email address as the username (leave the password empty)."},
    {"id": "openlibrary", "name": "Internet Archive / Open Library", "site": "https://openlibrary.org/",
     "desc": "Searches Open Library and offers EPUB downloads for books the Internet Archive makes fully available (public domain). Borrow-only books are linked, not downloaded."},
    {"id": "doab", "name": "DOAB (Directory of Open Access Books)", "site": "https://www.doabooks.org/",
     "desc": "Open-licensed scholarly books. Search works; DOAB's book pages block automated downloads, so results link to the book page on DOAB."},
    {"id": "openstax", "name": "OpenStax", "site": "https://openstax.org/",
     "desc": "Free, open-licensed textbooks from Rice University, with PDF downloads."},
    {"id": "arxiv", "name": "arXiv", "site": "https://arxiv.org/",
     "desc": "Open-access research papers in physics, math, computer science and other fields, with PDF downloads."},
    {"id": "pmc", "name": "PubMed Central", "site": "https://pmc.ncbi.nlm.nih.gov/",
     "desc": "Open-access biomedical research articles. Results link to the article on PubMed Central, where the PDF is available."},
]
PRESET_IDS = [p["id"] for p in PRESETS]


def _presets_saved() -> dict:
    try:
        v = json.loads(_sget(SOURCES_PRESETS_KEY, "{}"))
        v = v if isinstance(v, dict) else {}
    except ValueError:
        v = {}
    # earlier builds stored the built-in public-domain toggle on its own
    if "gutenberg" not in v and pd_enabled():
        v["gutenberg"] = {"enabled": True}
    return v


def preset_cfg(pid: str) -> dict:
    c = _presets_saved().get(pid)
    return c if isinstance(c, dict) else {}


def preset_on(pid: str) -> bool:
    return _as_bool(preset_cfg(pid).get("enabled"), False)


def _save_presets(b: dict):
    if "presets" not in b and "standard_ebooks_enabled" not in b:
        return
    saved = _presets_saved()
    if "standard_ebooks_enabled" in b and "presets" not in b:
        saved["gutenberg"] = dict(saved.get("gutenberg") or {}) | {"enabled": _as_bool(b["standard_ebooks_enabled"], False)}
    items = b.get("presets", [])
    if isinstance(items, dict):
        items = [dict(v or {}, id=k) for k, v in items.items()]
    if not isinstance(items, list):
        raise HTTPException(400, "presets must be a list")
    for it in items:
        if not isinstance(it, dict) or it.get("id") not in PRESET_IDS:
            raise HTTPException(400, "Unknown book source preset")
        pid = it["id"]
        cur = dict(saved.get(pid) or {})
        if "enabled" in it:
            cur["enabled"] = _as_bool(it["enabled"], False)
        if pid == "standard_ebooks":
            if "username" in it:
                cur["username"] = str(it.get("username") or "").strip()[:200]
            cur["password"] = _merge_secret(it, cur, "password")
        saved[pid] = cur
    put(SOURCES_PRESETS_KEY, json.dumps(saved))
    g = saved.get("gutenberg") or {}
    put(SOURCES_PD_KEY, "true" if _as_bool(g.get("enabled"), False) else "false")


def _presets_public() -> list[dict]:
    out = []
    for p in PRESETS:
        c = preset_cfg(p["id"])
        row = dict(p) | {"enabled": _as_bool(c.get("enabled"), False)}
        if p["id"] == "standard_ebooks":
            row |= {"username": c.get("username", ""), "has_password": bool(c.get("password")),
                    "needs_login": not c.get("username")}
        out.append(row)
    return out


def _se_feed() -> dict:
    c = preset_cfg("standard_ebooks")
    return {"id": "standard_ebooks", "url": SE_FEED, "username": c.get("username", ""), "password": c.get("password", "")}


def _file_item(kind: str, sid: str, title: str, author: str, image: str, url: str, ext: str, open_url: str = "") -> dict:
    item = {"title": title, "author": author, "image": image if image.startswith(("http://", "https://")) else "",
            "summary": "", "format": "", "download": "", "open_url": open_url if open_url.startswith(("http://", "https://")) else ""}
    if url:
        tok = _sign_link({"k": kind, "s": sid, "u": url, "n": title, "x": ext, "t": int(time.time())})
        item |= {"download": "/api/sources/file?t=" + _quote(tok, safe=""), "token": tok,
                 "format": ext.lstrip(".").upper() or "File"}
    return item


def _atom_entries_basic(body: bytes, base: str) -> list[dict]:
    root = _ET.fromstring(body)
    out = []
    for e in root:
        if _ln(e.tag) != "entry":
            continue
        d = {"title": "", "authors": [], "links": [], "id": "", "summary": ""}
        for ch in e:
            n = _ln(ch.tag)
            if n == "title":
                d["title"] = _txt(ch)
            elif n == "author":
                for a in ch:
                    if _ln(a.tag) == "name" and _txt(a):
                        d["authors"].append(_txt(a))
            elif n == "id":
                d["id"] = _txt(ch)
            elif n == "summary":
                d["summary"] = _txt(ch)
            elif n == "link" and ch.get("href"):
                d["links"].append({"rel": ch.get("rel") or "", "type": (ch.get("type") or "").lower(),
                                   "href": _urljoin(base, ch.get("href")), "title": ch.get("title") or ""})
        out.append(d)
    return out


async def preset_search(pid: str, q: str, limit: int = 10) -> list[dict]:
    enc = _quote(q, safe="")
    if pid == "gutenberg":
        items = await opds_search({"id": "pd", "url": PD_FEED, "search_url": PD_SEARCH}, q, "pd", limit=limit)
        for it in items:
            it.setdefault("open_url", "")
        return items
    if pid == "standard_ebooks":
        f = _se_feed()
        if not f["username"]:
            raise HTTPException(400, "Add your Standard Ebooks Patrons Circle email address to use this source.")
        return await opds_search(f, q, "preset", limit=limit)
    if pid == "openlibrary":
        url = ("https://openlibrary.org/search.json?limit=20&fields=key,title,author_name,ia,ebook_access,cover_i&q=" + enc)
        st, ct, body, final = await _src_fetch(url)
        if st != 200:
            raise HTTPException(502, _http_problem(st, "Open Library"))
        docs = json.loads(body).get("docs") or []
        pub = [d for d in docs if d.get("ebook_access") == "public" and d.get("ia")][:6]
        rest = [d for d in docs if d not in pub]
        sem = asyncio.Semaphore(3)

        async def epub_for(d):
            ids = d.get("ia") or []
            async with sem:
                for ia in ids[:3]:
                    try:
                        s2, _, b2, _ = await _src_fetch(f"https://archive.org/metadata/{_quote(ia)}", limit=4 * 1024 * 1024)
                        if s2 != 200:
                            continue
                        m = json.loads(b2)
                        if str((m.get("metadata") or {}).get("access-restricted-item", "")).lower() == "true":
                            continue
                        names = [f.get("name", "") for f in m.get("files") or [] if not f.get("private")]
                        ep = next((n for n in names if n.lower().endswith(".epub")), "")
                        if ep:
                            return f"https://archive.org/download/{_quote(ia)}/{_quote(ep)}"
                    except (httpx.HTTPError, HTTPException, ValueError):
                        continue
            return ""
        links = await asyncio.gather(*(epub_for(d) for d in pub))
        out = []
        for d, ep in zip(pub, links):
            cover = f"https://covers.openlibrary.org/b/id/{d['cover_i']}-M.jpg" if d.get("cover_i") else ""
            page = "https://openlibrary.org" + d.get("key", "")
            out.append(_file_item("preset", pid, d.get("title", ""), ", ".join((d.get("author_name") or [])[:2]), cover, ep, ".epub", page))
        for d in rest:
            if len(out) >= limit:
                break
            if not d.get("title"):
                continue
            cover = f"https://covers.openlibrary.org/b/id/{d['cover_i']}-M.jpg" if d.get("cover_i") else ""
            it = _file_item("preset", pid, d["title"], ", ".join((d.get("author_name") or [])[:2]), cover, "", "",
                            "https://openlibrary.org" + d.get("key", ""))
            if d.get("ebook_access") == "borrowable":
                it["note"] = "Borrow from the Internet Archive"
            out.append(it)
        return [o for o in out if o["title"]][:limit]
    if pid == "doab":
        url = "https://directory.doabooks.org/open-search/?format=atom&query=" + enc
        st, ct, body, final = await _src_fetch(url)
        if st != 200:
            raise HTTPException(502, _http_problem(st, "DOAB"))
        out = []
        for e in _atom_entries_basic(body, final):
            if not e["title"] or e["title"] == "Untitled":
                continue
            page = next((l["href"] for l in e["links"] if l["rel"] in ("alternate", "")), "")
            author = ", ".join(e["authors"][:2])
            if not author and e["summary"].startswith(e["title"]):
                tail = e["summary"][len(e["title"]):].strip()
                cand = tail.split("  ")[0]
                if cand and len(cand) < 80 and "," in cand:
                    author = cand
            out.append(_file_item("preset", pid, e["title"], author, "", "", "", page))
            if len(out) >= limit:
                break
        return out
    if pid == "openstax":
        url = ("https://openstax.org/apps/cms/api/v2/pages/?type=books.Book&limit=200"
               "&fields=title,slug,pdf_url,cover_url,authors,book_state")
        st, ct, body, final = await _src_fetch(url)
        if st != 200:
            raise HTTPException(502, _http_problem(st, "OpenStax"))
        words = [w for w in q.lower().split() if w]
        out = []
        for b in json.loads(body).get("items") or []:
            if b.get("book_state") != "live":
                continue
            authors = [((a.get("value") or {}).get("name") or "") for a in b.get("authors") or [] if isinstance(a, dict)]
            hay = (b.get("title", "") + " " + " ".join(authors)).lower()
            if not all(w in hay for w in words):
                continue
            page = (b.get("meta") or {}).get("html_url", "")
            cover = b.get("cover_url") or ""
            out.append(_file_item("preset", pid, b.get("title", ""), ", ".join(a for a in authors[:2] if a),
                                  "" if cover.endswith(".svg") else cover, b.get("pdf_url") or "", ".pdf", page))
            if len(out) >= limit:
                break
        return out
    if pid == "arxiv":
        terms = "+AND+".join("all:" + _quote(w, safe="") for w in q.split()[:6])
        url = f"https://export.arxiv.org/api/query?max_results={limit}&search_query={terms}"
        st, ct, body, final = await _src_fetch(url)
        if st != 200:
            raise HTTPException(502, _http_problem(st, "arXiv"))
        out = []
        for e in _atom_entries_basic(body, final):
            if not e["title"] or e["title"].lower() == "error":
                continue
            pdf = next((l["href"] for l in e["links"] if l["title"] == "pdf" or l["type"] == "application/pdf"), "")
            page = next((l["href"] for l in e["links"] if l["rel"] == "alternate"), e["id"])
            out.append(_file_item("preset", pid, e["title"], ", ".join(e["authors"][:3]), "", pdf, ".pdf", page))
        return out
    if pid == "pmc":
        url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pmc&retmode=json&sort=relevance&retmax=" + str(limit) + "&term=" + enc
        st, ct, body, final = await _src_fetch(url)
        if st != 200:
            raise HTTPException(502, _http_problem(st, "PubMed Central"))
        ids = (json.loads(body).get("esearchresult") or {}).get("idlist") or []
        if not ids:
            return []
        st, ct, body, final = await _src_fetch("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pmc&retmode=json&id=" + ",".join(ids))
        if st != 200:
            raise HTTPException(502, _http_problem(st, "PubMed Central"))
        res = json.loads(body).get("result") or {}
        out = []
        for i in ids:
            r = res.get(i) or {}
            if not r.get("title"):
                continue
            pmcid = next((a.get("value") for a in r.get("articleids") or [] if a.get("idtype") in ("pmcid", "pmc")), f"PMC{i}")
            authors = [a.get("name", "") for a in r.get("authors") or [] if a.get("name")]
            journal = r.get("source") or ""
            it = _file_item("preset", pid, r["title"].rstrip("."), ", ".join(authors[:3]), "", "", "",
                            f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/")
            it["note"] = journal
            out.append(it)
        return out
    raise HTTPException(400, "Unknown book source preset")


async def preset_test(pid: str, draft: dict | None = None) -> dict:
    if pid not in PRESET_IDS:
        raise HTTPException(400, "Unknown book source preset")
    name = next(p["name"] for p in PRESETS if p["id"] == pid)
    try:
        if pid == "standard_ebooks":
            f = _se_feed()
            if draft:
                if draft.get("username") is not None and str(draft.get("username")).strip():
                    f["username"] = str(draft["username"]).strip()
                if draft.get("password"):
                    f["password"] = str(draft["password"])
            if not f["username"]:
                st, _, _, _ = await _src_fetch(SE_FEED)
                return {"ok": False, "status_code": st, "title": name, "entries_count": 0, "search_supported": False,
                        "message": "Standard Ebooks asks for a login (HTTP %d). Enter your Patrons Circle email address, save, and test again." % st}
            headers, auth = _opds_auth(f)
            st, ct, body, final = await _src_fetch(SE_FEED, headers, auth)
            if st != 200:
                return {"ok": False, "status_code": st, "message": "Standard Ebooks didn't accept that login (HTTP %d). Use your Patrons Circle email address as the username and leave the password empty." % st}
            d = parse_opds(body, ct, final)
            n = len(d["entries"])
            return {"ok": True, "status_code": st, "title": d["title"] or name, "entries_count": n, "search_supported": bool(d["search"]),
                    "message": f"Connected to Standard Ebooks: {n} entries in “{d['title'] or 'the catalog'}”."}
        sample = {"gutenberg": "pride and prejudice", "openlibrary": "pride and prejudice", "doab": "climate",
                  "openstax": "biology", "arxiv": "electron", "pmc": "asthma"}[pid]
        if pid == "gutenberg":
            st, ct, body, final = await _src_fetch(PD_FEED)
            if st != 200:
                return {"ok": False, "status_code": st, "message": _http_problem(st)}
            d = parse_opds(body, ct, final)
            hits = await preset_search(pid, sample, 5)
            eps = sum(1 for h in hits if h.get("download"))
            return {"ok": True, "title": PD_NAME, "entries_count": len(d["entries"]), "search_supported": True,
                    "message": f"Connected to Project Gutenberg: search works, and {eps} of {len(hits)} sample results have an EPUB."}
        hits = await preset_search(pid, sample, 6)
        dl = sum(1 for h in hits if h.get("download"))
        links = sum(1 for h in hits if h.get("open_url"))
        if not hits:
            return {"ok": False, "title": name, "entries_count": 0, "search_supported": True,
                    "message": f"{name} answered, but a sample search for “{sample}” returned nothing."}
        extra = f"{dl} with a download" if dl else f"{links} with a link to the source"
        return {"ok": True, "title": name, "entries_count": len(hits), "search_supported": True,
                "message": f"Connected to {name}: a sample search for “{sample}” found {len(hits)} results, {extra}."}
    except (httpx.HTTPError, HTTPException, ValueError, _ET.ParseError) as e:
        return {"ok": False, "message": _net_problem(e) if not isinstance(e, (ValueError, _ET.ParseError))
                else f"{name} returned something Readhaus couldn't read."}


# ---------------- import into the library ingest folder
SOURCES_INGEST_KEY = "sources.ingest_dir"


def ingest_dir() -> Path | None:
    raw = _sget(SOURCES_INGEST_KEY, "") or os.environ.get("INGEST_DIR", "")
    if raw.strip():
        return Path(raw)
    # Calibre-Web-Automated's ingest folder, when it is mounted into Readhaus at the usual path
    auto = Path("/cwa-ingest")
    return auto if auto.is_dir() else None


def ingest_status() -> dict:
    d = ingest_dir()
    if not d:
        return {"configured": False, "writable": False, "path": "",
                "message": "No import folder is set. Add the folder Calibre-Web watches for new books."}
    ok = d.is_dir() and os.access(d, os.W_OK)
    return {"configured": True, "writable": ok, "path": str(d),
            "message": "Imports are saved here, and Calibre-Web picks them up from this folder." if ok
            else "That folder doesn't exist or isn't writable by Readhaus."}


def _safe_filename(title: str) -> str:
    name = re.sub(r"[\\/:*?\"<>|\r\n\t]+", " ", title or "book")
    name = re.sub(r"\s+", " ", name).strip(" .")[:120]
    return name or "book"


@app.get("/api/sources/status")
async def sources_status(req: Request):
    u = current(req)
    ing = ingest_status()
    return {"enabled": sources_enabled(), "importReady": ing["configured"] and ing["writable"],
            "kindleReady": bool(u["kindle"] and get("smtp.host"))}


@app.post("/api/sources/import")
async def sources_import(req: Request):
    current(req)
    b = await req.json()
    ing = ingest_status()
    if not ing["configured"]:
        raise HTTPException(409, "Import isn't set up yet. An admin can set the import folder under Admin settings, Book sources.")
    if not ing["writable"]:
        raise HTTPException(503, "The import folder isn't available or isn't writable by Readhaus.")
    body, filename, media = await _source_file(str(b.get("token") or ""))
    if body[:4] == b"%PDF":
        ext = ".pdf"
    elif body[:2] == b"PK":
        ext = ".epub"
    else:
        raise HTTPException(415, "That file isn't an EPUB or PDF, so it wasn't imported.")
    folder = ingest_dir()
    base = _safe_filename(filename.rsplit(".", 1)[0])
    target = folder / (base + ext)
    n = 2
    while target.exists() and n < 100:
        target = folder / f"{base} ({n}){ext}"
        n += 1
    tmp = folder / f".{target.name}.readhaus-part"
    try:
        tmp.write_bytes(body)
        os.replace(tmp, target)
    except OSError as e:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise HTTPException(500, f"Couldn't save the file to the import folder: {e.strerror or e}")
    return {"message": f"Imported “{base}” ({ext[1:].upper()}). It will appear in the library once Calibre-Web has added it.",
            "filename": target.name}

app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="static")
