"""Readhaus stack helper: sets up and connects the apps in stack/docker-compose.yml.

  python stack.py init      runs once before the other apps start: folders, passwords and starter settings
  python stack.py connect   keeps running: connects the apps, then watches for new indexers and settings

It only fills in what is missing. Anything you change later in an app is left alone.
"""
import hashlib, json, os, secrets, sqlite3, sys, time
from pathlib import Path

import httpx

STACK = Path(os.environ.get("STACK_DIR", "/stack"))
CONFIG = STACK / "config"
STATE_FILE = CONFIG / "helper" / "state.json"
UID, GID = int(os.environ.get("PUID") or 1000), int(os.environ.get("PGID") or 1000)
PORTS = {k: os.environ.get(k) or d for k, d in (("READHAUS_PORT", "8090"), ("SABNZBD_PORT", "8080"), ("PROWLARR_PORT", "9696"),
                                                ("BINDERY_PORT", "8787"), ("CALIBRE_PORT", "8083"), ("SHELFMARK_PORT", "8084"))}
USER = "admin"
PROWLARR, SAB, BINDERY, SHELFMARK = "http://prowlarr:9696", "http://sabnzbd:8080", "http://bindery:8787", "http://shelfmark:8084"


def say(msg: str):
    print(msg, flush=True)


def load() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save(state: dict):
    tmp = STATE_FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(state, f, indent=1)
    if os.getuid() == 0:
        os.chown(tmp, UID, GID)
    os.replace(tmp, STATE_FILE)


# ---------------------------------------------------------------- before the apps start
def write_new(path: Path, text: str):
    """Write a starter file, but never touch one that is already there."""
    if path.exists():
        return
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chown(path, UID, GID)


def init():
    folders = [CONFIG / n for n in ("helper", "readhaus", "bindery", "prowlarr", "sabnzbd", "shelfmark", "calibre-web")]
    folders += [STACK / n for n in ("books", "calibre-library", "calibre-import", "downloads", "downloads/incomplete", "downloads/complete",
                                    "downloads/complete/books", "downloads/complete/shelfmark")]
    for d in [CONFIG] + folders:
        if not d.exists():
            d.mkdir(parents=True)
            os.chown(d, UID, GID)
    s = load()
    s.setdefault("password", secrets.token_urlsafe(12))
    for k in ("prowlarr_key", "sab_key", "sab_nzb_key"):
        s.setdefault(k, secrets.token_hex(16))
    s.setdefault("shelfmark_key", secrets.token_hex(32))
    save(s)
    write_new(CONFIG / "prowlarr" / "config.xml",
              f"<Config>\n  <Port>9696</Port>\n  <BindAddress>*</BindAddress>\n  <ApiKey>{s['prowlarr_key']}</ApiKey>\n"
              "  <AuthenticationMethod>Forms</AuthenticationMethod>\n  <AuthenticationRequired>Enabled</AuthenticationRequired>\n"
              "  <LogLevel>info</LogLevel>\n</Config>\n")
    write_new(CONFIG / "sabnzbd" / "sabnzbd.ini", f"""__version__ = 19
__encoding__ = utf-8
[misc]
host = 0.0.0.0
port = 8080
username = {USER}
password = {s['password']}
api_key = {s['sab_key']}
nzb_key = {s['sab_nzb_key']}
host_whitelist = sabnzbd,
download_dir = /downloads/incomplete
complete_dir = /downloads/complete
[categories]
[[*]]
name = *
order = 0
pp = 3
script = None
dir = ""
newzbin = ""
priority = 0
[[books]]
name = books
order = 1
pp = ""
script = Default
dir = books
newzbin = ""
priority = -100
[[shelfmark]]
name = shelfmark
order = 2
pp = ""
script = Default
dir = shelfmark
newzbin = ""
priority = -100
""")
    write_new(CONFIG / "shelfmark" / "keys.env", f"SHELFMARK_API_KEY={s['shelfmark_key']}\nPROWLARR_API_KEY={s['prowlarr_key']}\n"
                                                 f"SABNZBD_API_KEY={s['sab_key']}\n")
    say("Folders, passwords and starter settings are ready.")


# ---------------------------------------------------------------- connecting the apps
class NotYet(Exception):
    """An app isn't ready. Try again on the next round."""


def call(c: httpx.Client, method: str, url: str, ok=(200, 201, 202, 204), **kw):
    try:
        r = c.request(method, url, **kw)
    except httpx.HTTPError as e:
        raise NotYet(f"{url.split('/')[2]} isn't answering ({type(e).__name__})")
    if r.status_code not in ok:
        raise NotYet(f"{method} {url.split('?')[0]} answered HTTP {r.status_code}")
    try:
        return r.json() if r.content else None
    except ValueError:
        return None


def items(d) -> list:
    return d if isinstance(d, list) else (d or {}).get("items", []) if isinstance(d, dict) else []


def readhaus_db() -> sqlite3.Connection:
    p = CONFIG / "readhaus" / "readhaus.db"
    if not p.exists():
        raise NotYet("Readhaus is still starting")
    return sqlite3.connect(p, timeout=30)


def readhaus_defaults(values: dict):
    """Fill in Readhaus settings nobody has set yet."""
    c = readhaus_db()
    try:
        with c:
            for k, v in values.items():
                c.execute("insert or ignore into settings(key, value) values(?,?)", (k, v))
    except sqlite3.OperationalError as e:
        raise NotYet(f"Readhaus is still starting ({e})")
    finally:
        c.close()


def readhaus_get(sql: str) -> str:
    c = readhaus_db()
    try:
        row = c.execute(sql).fetchone()
        return str(row[0]) if row and row[0] is not None else ""
    except sqlite3.OperationalError as e:
        raise NotYet(f"Readhaus is still starting ({e})")
    finally:
        c.close()


def setup_prowlarr(c: httpx.Client, s: dict):
    h = {"X-Api-Key": s["prowlarr_key"]}
    if s.get("prowlarr_done"):
        return
    host = call(c, "GET", f"{PROWLARR}/api/v1/config/host", headers=h)
    host.update(username=USER, password=s["password"], passwordConfirmation=s["password"], authenticationMethod="forms",
                authenticationRequired="enabled", analyticsEnabled=False)
    call(c, "PUT", f"{PROWLARR}/api/v1/config/host/{host['id']}", headers=h, json=host)
    s["prowlarr_done"] = True
    save(s)
    say("Prowlarr is ready.")


def setup_bindery(c: httpx.Client, s: dict) -> dict:
    if not s.get("bindery_key"):
        with httpx.Client(timeout=30) as b:
            done = call(b, "POST", f"{BINDERY}/api/v1/auth/setup", ok=(200, 409), json={"username": USER, "password": s["password"]})
            if not (done or {}).get("ok"):   # set up on an earlier run: sign in instead
                call(b, "POST", f"{BINDERY}/api/v1/auth/login", json={"username": USER, "password": s["password"]})
            key = (call(b, "GET", f"{BINDERY}/api/v1/auth/config") or {}).get("apiKey")
        if not key:
            raise NotYet("Bindery didn't give out its API key")
        s["bindery_key"] = key
        save(s)
    h = {"X-Api-Key": s["bindery_key"]}
    if not s.get("bindery_done"):
        if not items(call(c, "GET", f"{BINDERY}/api/v1/rootfolder", headers=h)):
            call(c, "POST", f"{BINDERY}/api/v1/rootfolder", headers=h, json={"path": "/books"})
        if not items(call(c, "GET", f"{BINDERY}/api/v1/downloadclient", headers=h)):
            call(c, "POST", f"{BINDERY}/api/v1/downloadclient", headers=h, json={
                "name": "SABnzbd", "type": "sabnzbd", "host": "sabnzbd", "port": 8080, "apiKey": s["sab_key"], "useSsl": False,
                "category": "books", "enabled": True, "enabledForBooks": True, "enabledForAudiobooks": False, "removeOnImport": True})
        if not items(call(c, "GET", f"{BINDERY}/api/v1/prowlarr", headers=h)):
            call(c, "POST", f"{BINDERY}/api/v1/prowlarr", headers=h, json={
                "name": "Prowlarr", "url": PROWLARR, "apiKey": s["prowlarr_key"], "syncOnStartup": True, "enabled": True})
        s["bindery_done"] = True
        save(s)
        say("Bindery is connected to Prowlarr and SABnzbd.")
    return h


def sync_indexers(c: httpx.Client, s: dict, bindery: dict) -> int:
    """Pass indexers added or changed in Prowlarr on to Bindery. Returns how many are turned on."""
    ix = [i for i in call(c, "GET", f"{PROWLARR}/api/v1/indexer", headers={"X-Api-Key": s["prowlarr_key"]}) or [] if i.get("enable")]
    mark = hashlib.sha256(json.dumps(sorted((i["id"], i.get("name"), i.get("priority")) for i in ix)).encode()).hexdigest() if ix else ""
    if mark != s.get("indexers", ""):
        for p in items(call(c, "GET", f"{BINDERY}/api/v1/prowlarr", headers=bindery)):
            call(c, "POST", f"{BINDERY}/api/v1/prowlarr/{p['id']}/sync", headers=bindery)
        s["indexers"] = mark
        save(s)
        say(f"Sent {len(ix)} indexer(s) from Prowlarr to Bindery.")
    return len(ix)


def share_hardcover(c: httpx.Client, s: dict, bindery: dict) -> bool:
    """A Hardcover token pasted into Readhaus is used by Bindery too."""
    tok = readhaus_get("select value from settings where key='hardcover.token'")
    mark = hashlib.sha256(tok.encode()).hexdigest() if tok else ""
    if tok and mark != s.get("hardcover"):
        call(c, "PUT", f"{BINDERY}/api/v1/setting/hardcover.api_token", headers=bindery, json={"value": tok})
        call(c, "PUT", f"{BINDERY}/api/v1/setting/metadata.primary_provider", headers=bindery, json={"value": "hardcover"})
        s["hardcover"] = mark
        save(s)
        say("Bindery now uses your Hardcover token too.")
    return bool(tok)


def setup_calibre(s: dict):
    """Calibre-Web starts with a well-known password. Replace it, once, if it is still the original account."""
    db = CONFIG / "calibre-web" / "app.db"
    if s.get("calibre_done") or not db.exists():
        return
    salt = secrets.token_hex(8)
    hashed = f"pbkdf2:sha256:600000${salt}$" + hashlib.pbkdf2_hmac("sha256", s["password"].encode(), salt.encode(), 600000).hex()
    try:
        c = sqlite3.connect(db, timeout=30)
        try:
            with c:
                n = c.execute("update user set password=? where name='admin'", (hashed,)).rowcount
        finally:
            c.close()
    except sqlite3.OperationalError as e:
        raise NotYet(f"Calibre-Web is still starting ({e})")
    if not n:
        raise NotYet("Calibre-Web is still starting")
    s["calibre_done"] = True
    save(s)
    say("Calibre-Web is ready.")


def setup_shelfmark(c: httpx.Client, s: dict) -> bool:
    try:
        up = c.get(f"{SHELFMARK}/api/health").status_code == 200
    except httpx.HTTPError:
        return False
    if up and not s.get("shelfmark_done"):
        readhaus_defaults({"shelfmark.enabled": "true", "shelfmark.url": SHELFMARK, "shelfmark.api_key": s["shelfmark_key"]})
        s["shelfmark_done"] = True
        save(s)
        say("Shelfmark is connected to Readhaus.")
    return up


def usenet_ready(c: httpx.Client, s: dict) -> bool:
    d = call(c, "GET", f"{SAB}/api", params={"mode": "get_config", "section": "servers", "output": "json", "apikey": s["sab_key"]})
    return any(x.get("host") and int(x.get("enable") or 0) for x in ((d or {}).get("config") or {}).get("servers") or [])


def checklist(s: dict, usenet: bool, indexers: int, admin: bool, hardcover: bool, shelfmark: bool) -> str:
    box = lambda done: "[done]" if done else "[    ]"
    p = PORTS
    out = ["", "=" * 72, "  READHAUS IS RUNNING.  Replace SERVER with this computer's address.", "=" * 72,
           f"  {box(admin)} 1. Create your account        http://SERVER:{p['READHAUS_PORT']}",
           f"  {box(usenet)} 2. Add your Usenet provider   http://SERVER:{p['SABNZBD_PORT']}",
           f"  {box(indexers)} 3. Add an indexer             http://SERVER:{p['PROWLARR_PORT']}",
           f"  {box(hardcover)} 4. Hardcover token (optional) Readhaus > Admin settings > Book info",
           "-" * 72, f"  Login for 2 and 3:   user  {USER}   password  {s['password']}",
           f"  Same login for Bindery (port {p['BINDERY_PORT']})" + (f", Calibre-Web ({p['CALIBRE_PORT']}) and Shelfmark ({p['SHELFMARK_PORT']})" if shelfmark else ""),
           "=" * 72]
    if usenet and indexers and admin:
        out.insert(-1, "  All set. Open Readhaus and get a book.")
    return "\n".join(out)


def connect():
    shown, waiting, started = None, "", time.time()
    say("Connecting the apps. The first start can take a few minutes.")
    while True:
        s = load()
        try:
            with httpx.Client(timeout=60) as c:
                setup_prowlarr(c, s)
                b = setup_bindery(c, s)
                readhaus_defaults({"bindery.url": BINDERY, "bindery.api_key": s["bindery_key"], "sab.url": SAB, "sab.api_key": s["sab_key"]})
                n = sync_indexers(c, s, b)
                hard = share_hardcover(c, s, b)
                setup_calibre(s)
                state = (usenet_ready(c, s), n, readhaus_get("select count(*) from users where is_admin=1") not in ("", "0"), hard, setup_shelfmark(c, s))
            if state != shown:
                say(checklist(s, *state))
                shown = state
            waiting = ""
        except NotYet as e:
            if str(e) != waiting and time.time() - started > 60:   # don't alarm anyone while things are starting
                waiting = str(e)
                say(f"Still waiting: {waiting}")
        except Exception as e:      # keep watching whatever happens
            say(f"Something went wrong, trying again shortly: {type(e).__name__}: {e}")
        time.sleep(20 if shown else 4)


if __name__ == "__main__":
    {"init": init, "connect": connect}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: sys.exit(__doc__))()
