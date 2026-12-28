"""Mock of the Readhaus v0.2 backend for UI verification. Stdlib only.
Run: python3 server.py [port]   then open http://localhost:8765/

Mock-only controls (not part of the real API):
  GET /__mock?mode=setup    -> fresh server, /api/status says setupRequired=true
  GET /__mock?mode=normal   -> reset to the default demo state (admin "chris" / any password)
  GET /__mock?mode=openlibrary -> like normal, but no Hardcover token (Open Library fallback)
  GET /__mock?mode=guide    -> like normal, but no NYT key (Discover shows the ranked "Popular now" shelf)
  env MOCK_MODE=setup|normal picks the starting mode.
Sign-in: any username/password works (password "wrong" -> 401, "many" -> 429).
"""
import copy, datetime as dt, hashlib, html, json, os, random, sys
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

INDEX = Path(__file__).resolve().parent.parent / "app" / "static" / "index.html"
VERSION = "0.1.0"
rnd = random.Random(7)

AUTHORS = ["Maren Holloway", "Idris Calloway", "Theo Lindqvist", "Ama Owusu", "Celeste Moreau", "Rafael Ortega",
           "Hana Sato", "Jonah Pike", "Priya Raman", "Elsa Brandt", "Nikolai Varga", "Wren Ashby", "Ines Duarte",
           "Callum Reyes", "Odette Fairbairn", "Samir Haddad"]
A = ["The Quiet", "A House of", "Salt and", "The Last", "Northern", "Small", "The Lantern", "Paper", "Winter", "The Glass",
     "Bright", "The Long", "Wild", "The Cartographer's", "Hollow", "Midnight", "The Orchard", "Ember", "Little", "The Weight of"]
B = ["Harbor", "Lights", "Iron", "Daughter", "Hours", "Gardens", "Keeper", "Kingdoms", "Field", "River", "Atlas", "Year",
     "Machines", "Sisters", "Tide", "Library", "Season", "Country", "Birds", "Silence"]
GENRES = ["Literary fiction", "Mystery", "Fantasy", "Historical fiction", "Thriller", "Science fiction", "Romance", "Memoir",
          "Young adult", "Horror"]
FORMATS = ["EPUB"] * 7 + ["PDF", "PDF", "AZW3", "MOBI"]
DESC = ("<p>When the lighthouse on Fenwick Point goes dark for the first time in ninety years, {a} returns to the island "
        "she swore she had left for good.</p><p>What begins as a favor to an old friend becomes a reckoning with the "
        "family she abandoned, the town that never forgave her, and a <b>secret</b> buried beneath the keeper's cottage."
        "<br><br>Tender, sharp and quietly devastating, this is a novel about the stories we inherit &amp; the ones "
        "we choose to tell.</p><script>window.__xss=1</script>")


def slug(s):
    return "hc:" + "-".join(s.lower().replace("'", "").split())


def sort_title(t):
    for art in ("The ", "A ", "An "):
        if t.startswith(art):
            return t[len(art):] + ", " + art.strip()
    return t


def author_sort(n):
    first, _, last = n.rpartition(" ")
    return f"{last}, {first}" if first else n


books, authors_lib, ALL, NYT = {}, {}, [], []


def build():
    """(Re)build all demo data deterministically."""
    global rnd
    rnd = random.Random(7)
    books.clear(); authors_lib.clear(); ALL.clear()
    for i in range(90):
        title = f"{rnd.choice(A)} {rnd.choice(B)}"
        au = AUTHORS[(i * 7) % len(AUTHORS)] if i < 40 else AUTHORS[i % len(AUTHORS)]
        fid = slug(title) + f"-{i}"
        b = {"foreignId": fid, "id": None, "title": title, "author": au, "authorForeignId": slug(au), "authorId": None,
             "year": str(rnd.choice(range(1988, 2027))), "image": "" if i % 11 == 5 else f"/mock-img/{fid}.svg",
             "state": "get", "progress": 0, "genres": rnd.sample(GENRES, rnd.choice([1, 2, 2, 3])),
             "rating": round(rnd.uniform(3.1, 4.75), 1) if i % 9 != 4 else None,
             "ratings": rnd.choice([12, 48, 230, 910, 2400, 8100, 15400, 31000, 64000]) + i * 3, "format": "",
             "added": ""}
        b["sortTitle"], b["authorSort"] = sort_title(title), author_sort(au)
        books[fid] = b
        ALL.append(b)
    ALL[0].update(title="The Cartographer's Daughter", image="/mock-img/featured.svg")
    ALL[1].update(title="Salt and Iron")
    ALL[2].update(title="A House of Lanterns")
    ALL[3].update(title="The Weight of Winter")
    ALL[4].update(title="Northern Lights & <Other> Stories")
    for b in ALL[:5]:
        b["sortTitle"] = sort_title(b["title"])
    # ~30 books in the household library (indexes 1..30)
    start = dt.datetime(2026, 12, 10, 20, 0)
    for n, b in enumerate(ALL[1:31]):
        b["id"] = b["libraryId"] = 900 + n
        st = "downloading" if n in (1, 9, 17) else "looking" if n in (2, 12, 22) else "ready"
        b["state"] = st
        b["progress"] = {1: 42, 9: 12, 17: 77}.get(n, 0)
        b["format"] = rnd.choice(FORMATS) if st == "ready" else ""
        b["added"] = (start - dt.timedelta(days=n * 3 + rnd.choice([0, 1]), hours=n)).isoformat() + "Z"
    for n, au in enumerate(AUTHORS):
        authors_lib[200 + n] = {"id": 200 + n, "name": au, "image": "" if n == 6 else f"/mock-img/author-{n}.svg",
                                "following": n % 3 == 0, "foreignId": slug(au)}
    for b in ALL:
        a = author_by_fid(b["authorForeignId"])
        b["authorId"] = a["id"] if b["id"] else None
    # NYT Best Sellers items are separate records (foreignId nyt:<isbn>) that carry rank + weeks on the list
    NYT.clear()
    for li, src in enumerate((ALL[60:75], ALL[75:90])):
        lst = []
        for r, b in enumerate(src, 1):
            fid = f"nyt:97800000{li}{r:04d}"
            n = {**b, "foreignId": fid, "id": None, "libraryId": None, "authorId": None, "state": "get", "progress": 0,
                 "rank": r, "weeks": [1, 14, 6, 1, 3, 27, 2, 1, 9, 4, 1, 52, 5, 2, 1][r - 1]}
            books[fid] = n
            lst.append(n)
        NYT.append(lst)


def author_by_fid(fid):
    return next((a for a in authors_lib.values() if a["foreignId"] == fid), None)


by_id = lambda i: next((b for b in ALL if b.get("id") == i), None)

SETTINGS_DEFAULT = {
    "app.public_url": "https://books.example.com", "auth.local": "true", "auth.emby": "true", "auth.google": "true",
    "emby.url": "http://emby.lan:8096", "google.client_id": "123456789012-k3v9demo.apps.googleusercontent.com",
    "google.client_secret": "s3cret", "google.allowed": "@example.com, alex.reader@gmail.com",
    "hardcover.token": "eyJhbGciOi.demo", "bindery.url": "http://bindery:8787", "bindery.api_key": "",
    "bindery.root_folder_id": "", "bindery.quality_profile_id": "", "bindery.metadata_profile_id": "",
    "smtp.host": "", "smtp.port": "587", "smtp.security": "starttls", "smtp.user": "", "smtp.password": "",
    "smtp.sender": "",
    "auth.jellyfin": "true", "jellyfin.url": "http://192.168.1.20:8096",
    "auth.oidc": "true", "oidc.name": "Microsoft", "oidc.issuer": "https://login.microsoftonline.com/0f1e2d3c-demo-tenant/v2.0",
    "oidc.client_id": "5d1c0a7e-demo-client", "oidc.client_secret": "s3cret", "oidc.scopes": "openid email profile",
    "oidc.allowed": "@example.com", "oidc.admin_group": "",
    "nyt.api_key": "nyt-demo-key", "metadata.fallback": "true",
    "apple.charts": "true", "apple.covers": "true", "apple.details": "true", "apple.country": "us",
    "apple.genres": "9032,9003,9020,9031,9008,9010,9015,9002",
    "library.ebook_only": "true", "sab.url": "http://sabnzbd:8080", "sab.api_key": "sab-demo-key",
    "shelfmark.enabled": "false", "shelfmark.url": "", "shelfmark.api_key": "",
    "auth.plex": "true", "plex.server_url": "http://192.168.1.30:32400", "plex.allowed": "", "plex.client_id": "mock-plex-client",
}
SECRET = {"google.client_secret", "hardcover.token", "bindery.api_key", "smtp.password", "oidc.client_secret", "nyt.api_key", "sab.api_key", "shelfmark.api_key"}
AUTH_METHODS = ("local", "emby", "jellyfin", "google", "oidc", "plex")
USERS_DEFAULT = [
    {"id": 1, "username": "chris", "display_name": "Chris", "source": "local", "email": "", "is_admin": True,
     "created_at": "2026-11-02 18:20:11", "kindle": ""},
    {"id": 2, "username": "alex", "display_name": "Alex", "source": "local", "email": "", "is_admin": False,
     "created_at": "2026-11-03 09:12:40", "kindle": "alex_k9@kindle.com"},
    {"id": 3, "username": "Jamie", "display_name": "Jamie", "source": "emby", "email": "", "is_admin": False,
     "created_at": "2026-11-05 21:44:02", "kindle": ""},
    {"id": 4, "username": "alex.reader@gmail.com", "display_name": "Sam Rivera", "source": "google",
     "email": "alex.reader@gmail.com", "is_admin": False, "created_at": "2026-11-20 07:03:55", "kindle": ""},
    {"id": 5, "username": "riley", "display_name": "Riley", "source": "jellyfin", "email": "", "is_admin": False,
     "created_at": "2026-12-01 19:31:08", "kindle": ""},
    {"id": 6, "username": "morgan@example.com", "display_name": "Morgan Lee", "source": "oidc", "email": "morgan@example.com",
     "is_admin": True, "created_at": "2026-12-04 12:10:42", "kindle": ""},
    {"id": 7, "username": "nightowl_reads", "display_name": "Taylor <b>Q</b>", "source": "plex", "email": "taylor@example.net",
     "is_admin": False, "created_at": "2026-12-08 22:05:17", "kindle": ""},
]
STATE = {}


def reset(mode="normal"):
    build()
    STATE.clear()
    STATE.update(mode=mode, settings=dict(SETTINGS_DEFAULT),
                 users=[] if mode == "setup" else copy.deepcopy(USERS_DEFAULT), next_uid=10)


def flag(k):
    return STATE["settings"].get(k, "").lower() in ("1", "true", "yes", "on")


def next_jan1():
    t = dt.date.today()
    return dt.date(t.year + 1, 1, 1)


def book_source():
    return "openlibrary" if not STATE["settings"]["hardcover.token"] and flag("metadata.fallback") else "hardcover"


def health():
    s, w = STATE["settings"], []
    if not (s["bindery.url"] and s["bindery.api_key"]):
        w.append({"level": "error", "area": "bindery", "message": "Not connected to Bindery."})
    if not s["hardcover.token"]:
        if book_source() == "openlibrary":
            w.append({"level": "info", "area": "openlibrary", "message": "No Hardcover token: Discover, search and book details "
                                                                         "are using Open Library for now."})
        else:
            w.append({"level": "error", "area": "hardcover", "message": "No Hardcover token: Discover and search won't work."})
    else:
        days = (next_jan1() - dt.date.today()).days
        if days <= 30:
            w.append({"level": "warn", "area": "hardcover", "message": f"Hardcover tokens expire every January 1 ({days} days left). "
                                                                      "Make a new one and paste it here after it expires."})
    if not s["smtp.host"]:
        w.append({"level": "info", "area": "smtp", "message": "Send to Kindle is off until email (SMTP) is set up."})
    return w


BINDERY_OPTS = {"rootFolders": [{"id": 1, "name": "/books"}, {"id": 2, "name": "/media/books-kids"}],
                "qualityProfiles": [{"id": 1, "name": "Audiobook"}, {"id": 2, "name": "eBook"}, {"id": 3, "name": "Any"}],
                "metadataProfiles": [{"id": 1, "name": "Standard"}, {"id": 2, "name": "English only"}]}


def tick():
    for b in ALL:
        if b["state"] == "downloading":
            b["progress"] = min(99, b["progress"] + rnd.choice([1, 2, 3]))


def card(b):
    c = {k: b.get(k) for k in ("id", "foreignId", "libraryId", "title", "author", "authorId", "authorForeignId",
                               "year", "image", "state", "progress")}
    if b.get("rank"):
        c.update(rank=b["rank"], weeks=b["weeks"])
    return c


def lib_item(b):
    return {**card(b), **{k: b[k] for k in ("sortTitle", "authorSort", "rating", "ratings", "added", "genres", "format")}}


PALETTE = ["#2f4858", "#86364b", "#33658a", "#4a6c3f", "#b5651d", "#5b3f7a", "#1f5f5b", "#a23e48", "#2d3a5e", "#7a5c2e"]


def cover_svg(seed):
    h = int(hashlib.md5(seed.encode()).hexdigest(), 16)
    c1, c2 = PALETTE[h % len(PALETTE)], PALETTE[(h // 7) % len(PALETTE)]
    b = books.get(seed)
    t = html.escape(b["title"] if b else "Featured")
    au = html.escape(b["author"] if b else "")
    if seed == "featured":
        t, au, c1, c2 = "The Cartographer&#8217;s Daughter", "MAREN HOLLOWAY", "#1d3b4f", "#c99a3b"
    words, lines, cur = t.split(), [], ""
    for w in words:
        if len(cur) + len(w) > 11 and cur:
            lines.append(cur); cur = w
        else:
            cur = (cur + " " + w).strip()
    lines.append(cur)
    deco = [f'<circle cx="200" cy="330" r="120" fill="{c2}" opacity=".85"/>',
            f'<rect x="0" y="300" width="400" height="300" fill="{c2}" opacity=".8"/>',
            f'<path d="M0 600 L400 260 L400 600Z" fill="{c2}" opacity=".85"/>'][h % 3]
    tl = "".join(f'<tspan x="34" dy="{0 if i == 0 else 46}">{l}</tspan>' for i, l in enumerate(lines))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="400" height="600" viewBox="0 0 400 600">'
            f'<rect width="400" height="600" fill="{c1}"/>{deco}'
            f'<text x="34" y="90" font-family="Georgia,serif" font-size="40" fill="#fff">{tl}</text>'
            f'<text x="34" y="560" font-family="Helvetica,Arial" font-size="16" letter-spacing="3" fill="#fff" '
            f'opacity=".9">{au.upper()}</text></svg>')


def author_svg(n):
    c = PALETTE[n % len(PALETTE)]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300"><defs><linearGradient id="g" x1="0" '
            f'y1="0" x2="0" y2="1"><stop offset="0" stop-color="#cfd6dd"/><stop offset="1" stop-color="#9aa6b2"/>'
            f'</linearGradient></defs><rect width="300" height="300" fill="url(#g)"/><circle cx="150" cy="120" r="56" '
            f'fill="{c}"/><path d="M40 300 C50 200 250 200 260 300Z" fill="{c}"/></svg>')


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json", headers=None):
        data = body if isinstance(body, bytes) else (json.dumps(body) if ctype == "application/json" else body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def user(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "sid" and v.isdigit():
                return next((u for u in STATE["users"] if u["id"] == int(v)), None)
        return None

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def me_json(self, u):
        s = STATE["settings"]
        return {"name": u["display_name"], "username": u["username"], "source": u["source"], "admin": u["is_admin"],
                "kindle": u["kindle"], "kindleReady": bool(s["smtp.host"]), "kindleSender": s["smtp.sender"] or s["smtp.user"]}

    def do_GET(self):
        u = urlparse(self.path)
        p, q = u.path, parse_qs(u.query)
        if p in ("/", "/index.html"):
            return self.send(200, INDEX.read_bytes(), "text/html; charset=utf-8", {"Cache-Control": "no-store"})
        if p == "/__mock":
            mode = (q.get("mode") or ["normal"])[0]
            reset("normal" if mode in ("openlibrary", "guide") else mode)
            if mode == "guide":
                STATE["settings"]["nyt.api_key"] = ""
            if mode == "openlibrary":
                STATE["settings"]["hardcover.token"] = ""
            return self.send(200, {"mode": STATE["mode"]}, headers={"Set-Cookie": "sid=; Path=/; Max-Age=0"})
        if p == "/auth/google/login":  # pretend Google bounced us back with a not-allowed account
            return self.send(302, b"", "text/plain", {"Location": "/?signin=google-not-allowed"})
        if p == "/auth/plex/login":  # pretend Plex said this account can't see the server
            return self.send(302, b"", "text/plain", {"Location": "/?signin=plex-not-allowed"})
        if p == "/auth/oidc/login":
            return self.send(302, b"", "text/plain", {"Location": "/?signin=oidc-cancelled"})
        if p.startswith("/mock-img/"):
            name = p.split("/")[-1].removesuffix(".svg")
            svg = author_svg(int(name.split("-")[1])) if name.startswith("author-") else cover_svg(name)
            return self.send(200, svg, "image/svg+xml", {"Cache-Control": "max-age=3600"})
        if p == "/api/status":
            s = STATE["settings"]
            return self.send(200, {"name": "Readhaus", "version": VERSION,
                                   "setupRequired": not any(x["is_admin"] for x in STATE["users"]),
                                   "auth": {"local": flag("auth.local"), "emby": flag("auth.emby") and bool(s["emby.url"]),
                                            "jellyfin": flag("auth.jellyfin") and bool(s["jellyfin.url"]),
                                            "google": flag("auth.google") and bool(s["google.client_id"]),
                                            "oidc": flag("auth.oidc") and bool(s["oidc.issuer"] and s["oidc.client_id"]),
                                            "oidcName": s["oidc.name"] or "Single sign-on",
                                            "plex": flag("auth.plex")}, "bookSource": book_source()})
        if not p.startswith("/api/"):
            return self.send(404, {"detail": "Not found"})
        me = self.user()
        if not me:
            return self.send(401, {"detail": "Please sign in"})
        tick()
        if p == "/api/me":
            return self.send(200, self.me_json(me))
        if p.startswith("/api/admin/"):
            if not me["is_admin"]:
                return self.send(403, {"detail": "Only admins can do that"})
            s = STATE["settings"]
            if p == "/api/admin/settings":
                vals = {k: ({"set": bool(v)} if k in SECRET else v) for k, v in s.items()}
                base = s["app.public_url"].rstrip("/") or f"http://{self.headers.get('Host')}"
                return self.send(200, {"values": vals, "googleRedirectUri": f"{base}/auth/google/callback",
                                       "oidcRedirectUri": f"{base}/auth/oidc/callback", "plexCallbackUri": f"{base}/auth/plex/callback",
                                       "hardcoverTokenUrl": "https://hardcover.app/account/api",
                                       "hardcoverExpires": str(next_jan1()),
                                       "hardcoverDaysLeft": (next_jan1() - dt.date.today()).days, "version": VERSION})
            if p == "/api/admin/health":
                return self.send(200, {"warnings": health()})
            if p == "/api/admin/bindery/options":
                if not (s["bindery.url"] and s["bindery.api_key"]):
                    return self.send(503, {"detail": "Readhaus isn't connected to Bindery yet. An admin can set it up in Settings."})
                return self.send(200, {**BINDERY_OPTS, "detected": {"root_folder_id": 1, "quality_profile_id": 2,
                                                                    "metadata_profile_id": 1}})
            if p == "/api/admin/users":
                return self.send(200, [{k: x[k] for k in ("id", "username", "display_name", "source", "email",
                                                          "is_admin", "created_at")}
                                       for x in sorted(STATE["users"], key=lambda x: x["username"].lower())])
        if p == "/api/live":       # every call moves downloads along, so live updates can be tested
            out = []
            for b in ALL:
                if b.get("id"):
                    if b["state"] == "downloading":
                        b["progress"] = min(100, (b.get("progress") or 0) + 35)
                        if b["progress"] >= 100:
                            b["state"], b["progress"], b["format"] = "ready", 0, "EPUB"
                    out.append({"foreignId": b["foreignId"], "id": b["id"], "libraryId": b["id"], "state": b["state"], "progress": b["progress"]})
            return self.send(200, {"books": out})
        if p == "/api/genres":
            names = [(9032, "Mysteries & Thrillers"), (9003, "Romance"), (9020, "Sci-Fi & Fantasy"), (9031, "Fiction & Literature"),
                     (9008, "Biographies & Memoirs"), (9010, "Children & Teens"), (9015, "History"), (9002, "Nonfiction")]
            out = []
            for n, (gid, name) in enumerate(names):
                bs = ALL[(n * 9) % 60:(n * 9) % 60 + 18]
                out.append({"id": gid, "title": name, "source": "apple", "note": "Top paid on Apple Books",
                            "books": [dict(card(dict(b, rank=i + 1, weeks=0) if i < 10 else b)) for i, b in enumerate(bs)]})
            return self.send(200, {"genres": out, "loading": False})
        if p == "/api/genres/all":
            return self.send(200, [{"id": 9032, "name": "Mysteries & Thrillers"}, {"id": 9003, "name": "Romance"},
                                   {"id": 9020, "name": "Sci-Fi & Fantasy"}, {"id": 9031, "name": "Fiction & Literature"},
                                   {"id": 9008, "name": "Biographies & Memoirs"}, {"id": 9010, "name": "Children & Teens"},
                                   {"id": 9015, "name": "History"}, {"id": 9002, "name": "Nonfiction"},
                                   {"id": 9026, "name": "Comics & Graphic Novels"}, {"id": 9009, "name": "Business & Personal Finance"}])
        if p == "/api/discover":
            secs = [("Trending this month", ALL[0:24], "hardcover", None)]
            if not STATE["settings"]["nyt.api_key"]:   # "Popular now": ranked shelf shown when there's no NYT key
                secs.insert(0, ("Top 10 this week", [dict(b, rank=i + 1, weeks=0) for i, b in enumerate(ALL[30:40])],
                                "apple", "Top paid on Apple Books right now"))
            if STATE["settings"]["nyt.api_key"]:
                secs.append(("NYT Best Sellers: Fiction", NYT[0], "nyt", "From The New York Times · week of Dec 14"))
            secs.append(("Popular new releases", ALL[24:48], "hardcover", None))
            if STATE["settings"]["nyt.api_key"]:
                secs.append(("NYT Best Sellers: Nonfiction", NYT[1], "nyt", "From The New York Times · week of Dec 14"))
            secs.append(("All-time favorites", ALL[48:60], "hardcover", None))
            if book_source() == "openlibrary":
                secs = [(t, bs, "openlibrary" if src == "hardcover" else src, n) for t, bs, src, n in secs]
            aus = [{"foreignId": a["foreignId"], "name": a["name"], "books": 8 + i * 3, "image": a["image"]}
                   for i, a in enumerate(list(authors_lib.values())[:12])]
            return self.send(200, {"sections": [{"title": t, "books": [card(b) for b in bs], "source": src, **({"note": n} if n else {}), **({"top10": True} if t.startswith("Top 10") else {})}
                                                for t, bs, src, n in secs],
                                   "authors": aus})
        if p == "/api/search":
            term = (q.get("q") or [""])[0].lower()
            bs = [card(b) for b in ALL if term in b["title"].lower() or term in b["author"].lower()][:24]
            aus = [{"foreignId": a["foreignId"], "name": a["name"], "image": a["image"], "books": 12}
                   for a in authors_lib.values() if term in a["name"].lower()]
            return self.send(200, {"authors": aus, "books": bs})
        if p == "/api/shelfmark/status":
            return self.send(200, {"enabled": flag("shelfmark.enabled") and bool(STATE["settings"]["shelfmark.url"])})
        if p == "/api/shelfmark/releases":
            t, a = (q.get("title") or [""])[0], (q.get("author") or [""])[0]
            name = f"{a} - {t}" if a else t
            return self.send(200, {"hiddenAudio": 0, "items": [
                {"token": f"demo-{i}", "title": name + x, "format": f, "size": z, "source": src} for i, (x, f, z, src) in enumerate(
                    [(" (retail) (epub)", "EPUB", "1.8 MB", "Indexer One"), (" (epub)", "EPUB", "2.4 MB", "Indexer Two"),
                     (" (azw3)", "AZW3", "3.1 MB", "Indexer One")])]})
        if p == "/api/shelfmark/job":   # moves along on every check, like /api/live
            STATE["sm"] = STATE.get("sm", 0) + 1
            return self.send(200, {"state": "ready", "progress": 100} if STATE["sm"] % 3 == 0
                             else {"state": "downloading", "progress": 45})
        if p == "/api/library":
            mine = [lib_item(b) for b in ALL if b["id"] and b["state"] != "get"]
            mine.sort(key=lambda x: ({"downloading": 0, "looking": 1, "ready": 2}[x["state"]], -x["id"]))
            return self.send(200, mine)
        if p == "/api/authors":
            return self.send(200, [{k: a[k] for k in ("id", "name", "image", "following")}
                                   for a in authors_lib.values()][:12])
        if p.startswith("/api/authors/"):
            a = authors_lib.get(int(p.split("/")[3]))
            if not a:
                return self.send(404, {"detail": "That author isn't in your library."})
            bs = [card(b) for b in ALL if b["authorForeignId"] == a["foreignId"]]
            return self.send(200, {**{k: a[k] for k in ("id", "name", "image", "following")},
                                   "bio": f"{a['name']} is the author of several acclaimed novels.", "loading": False, "books": bs})
        if p == "/api/book":
            b = books.get((q.get("foreignId") or [""])[0]) or by_id(int((q.get("id") or ["0"])[0] or 0))
            if not b:
                return self.send(404, {"detail": "Book not found."})
            return self.send(200, {**card(b), "description": DESC.format(a="Nell Ashcombe"), "pages": 320 + len(b["title"]) * 7,
                                   "rating": b["rating"], "ratings": b["ratings"], "series": "", "genres": b["genres"]})
        if p.startswith("/api/books/") and p.endswith("/download"):
            return self.send(200, b"fake epub", "application/epub+zip",
                             {"Content-Disposition": 'attachment; filename="book.epub"'})
        return self.send(404, {"detail": "Not found"})

    def do_PUT(self):
        me = self.user()
        if not me:
            return self.send(401, {"detail": "Please sign in"})
        p, d = urlparse(self.path).path, self.body()
        if p == "/api/me":
            me["kindle"] = (d.get("kindle") or "").strip()
            return self.send(200, {"kindle": me["kindle"]})
        if p == "/api/me/password":
            if me["source"] != "local":
                return self.send(400, {"detail": "Your password is managed by your sign-in provider"})
            if d.get("current") == "wrong":
                return self.send(400, {"detail": "Current password is wrong"})
            if len(d.get("new", "")) < 8:
                return self.send(400, {"detail": "Use at least 8 characters"})
            return self.send(200, {"message": "Password changed"})
        if p.endswith("/follow"):
            a = authors_lib[int(p.split("/")[3])]
            a["following"] = bool(d.get("following"))
            return self.send(200, {"following": a["following"]})
        if p.startswith("/api/admin/") and not me["is_admin"]:
            return self.send(403, {"detail": "Only admins can do that"})
        if p == "/api/admin/settings":
            s = STATE["settings"]
            for k, v in d.items():
                if k not in s:
                    return self.send(400, {"detail": f"Unknown setting {k}"})
                if k in SECRET and (v is None or v == ""):
                    continue
                s[k] = ("true" if v else "false") if isinstance(v, bool) else str(v).strip()
            if not any(flag(f"auth.{m}") for m in AUTH_METHODS):
                s["auth.local"] = "true"
            return self.send(200, {"message": "Settings saved"})
        if p.startswith("/api/admin/users/"):
            uid = int(p.rsplit("/", 1)[1])
            row = next((x for x in STATE["users"] if x["id"] == uid), None)
            if not row:
                return self.send(404, {"detail": "Not found"})
            if "admin" in d:
                if uid == me["id"] and not d["admin"]:
                    return self.send(400, {"detail": "You can't remove your own admin rights"})
                row["is_admin"] = bool(d["admin"])
            if d.get("password"):
                if row["source"] != "local":
                    return self.send(400, {"detail": "Only local accounts have a Readhaus password"})
                if len(d["password"]) < 8:
                    return self.send(400, {"detail": "Use at least 8 characters"})
            return self.send(200, {"message": "Saved"})
        return self.send(404, {"detail": "Not found"})

    def do_DELETE(self):
        me = self.user()
        if not me:
            return self.send(401, {"detail": "Please sign in"})
        p = urlparse(self.path).path
        if p.startswith("/api/books/") and p.endswith("/want"):
            b = by_id(int(p.split("/")[3]))
            b["state"] = "get"
            return self.send(200, {"state": "get", "message": f"Removed “{b['title']}” from the waiting list."})
        if p.startswith("/api/admin/users/") and me["is_admin"]:
            uid = int(p.rsplit("/", 1)[1])
            if uid == me["id"]:
                return self.send(400, {"detail": "You can't remove yourself"})
            STATE["users"] = [x for x in STATE["users"] if x["id"] != uid]
            return self.send(200, {"message": "Removed"})
        return self.send(404, {"detail": "Not found"})

    def do_POST(self):
        p, d = urlparse(self.path).path, self.body()
        if p == "/api/setup":
            if any(x["is_admin"] for x in STATE["users"]):
                return self.send(409, {"detail": "Setup is already done"})
            name, pw = (d.get("username") or "").strip(), d.get("password") or ""
            if len(name) < 2 or len(pw) < 8:
                return self.send(400, {"detail": "Pick a username and a password of at least 8 characters"})
            STATE["next_uid"] += 1
            row = {"id": STATE["next_uid"], "username": name, "display_name": d.get("displayName") or name, "source": "local",
                   "email": "", "is_admin": True, "created_at": "2026-12-11 10:00:00", "kindle": ""}
            STATE["users"].append(row)
            STATE["settings"]["auth.local"] = "true"
            return self.send(200, {"name": row["display_name"]}, headers={"Set-Cookie": f"sid={row['id']}; Path=/"})
        if p == "/api/login":
            name = (d.get("username") or "").strip()
            if not name:
                return self.send(400, {"detail": "Enter your username"})
            if d.get("password") == "many":
                return self.send(429, {"detail": "Too many attempts. Try again in a few minutes."})
            if d.get("password") == "wrong":
                return self.send(401, {"detail": "Wrong username or password"})
            row = next((x for x in STATE["users"] if x["username"].lower() == name.lower()), None)
            if not row:
                STATE["next_uid"] += 1
                row = {"id": STATE["next_uid"], "username": name, "display_name": name, "source": "emby", "email": "",
                       "is_admin": False, "created_at": "2026-12-11 10:00:00", "kindle": ""}
                STATE["users"].append(row)
            return self.send(200, {"name": row["display_name"]}, headers={"Set-Cookie": f"sid={row['id']}; Path=/"})
        if p == "/api/logout":
            return self.send(200, {}, headers={"Set-Cookie": "sid=; Path=/; Max-Age=0"})
        me = self.user()
        if not me:
            return self.send(401, {"detail": "Please sign in"})
        s = STATE["settings"]
        if p.startswith("/api/admin/"):
            if not me["is_admin"]:
                return self.send(403, {"detail": "Only admins can do that"})
            if p.startswith("/api/admin/test/"):
                what = p.rsplit("/", 1)[1]
                if what == "bindery":
                    ok = bool(s["bindery.url"] and s["bindery.api_key"])
                    return self.send(200, {"ok": ok, "message": "Connected to Bindery: 2 root folder(s), 3 quality profile(s)." if ok
                                           else "Readhaus isn't connected to Bindery yet. An admin can set it up in Settings."})
                if what == "hardcover":
                    ok = bool(s["hardcover.token"])
                    return self.send(200, {"ok": ok, "message": "Connected to Hardcover as householdreader." if ok
                                           else "Book discovery needs a Hardcover token. An admin can add one in Settings."})
                if what == "emby":
                    ok = bool(s["emby.url"])
                    return self.send(200, {"ok": ok, "message": "Found Emby server Living Room (version 4.8.10.0)." if ok
                                           else "Enter your Emby address first."})
                if what == "nyt":
                    ok = bool(s["nyt.api_key"])
                    return self.send(200, {"ok": ok, "message": "Connected to the NYT Books API: 2 Best Sellers lists this week." if ok
                                           else "Paste your NYT API key first."})
                if what == "shelfmark":
                    ok = bool(s["shelfmark.url"] and s["shelfmark.api_key"])
                    return self.send(200, {"ok": ok, "message": "Connected to Shelfmark. Sources on: Prowlarr." if ok
                                           else "Shelfmark didn't accept the API key."})
                if what == "jellyfin":
                    ok = bool(s["jellyfin.url"])
                    return self.send(200, {"ok": ok, "message": "Found Jellyfin server Basement (version 10.10.3)." if ok
                                           else "Enter your Jellyfin address first."})
                if what == "oidc":
                    if not (s["oidc.issuer"] and s["oidc.client_id"]):
                        return self.send(200, {"ok": False, "message": "Enter the issuer URL and client ID first."})
                    return self.send(200, {"ok": True, "message": f"Found your provider at {s['oidc.issuer']}. Try it from the sign-in page."})
                if what == "plex":
                    if not s["plex.server_url"]:
                        ok = bool(s["plex.allowed"])
                        return self.send(200, {"ok": ok, "message": "No server set: only the Plex accounts in the allow list can sign in."
                                               if ok else "Enter your Plex server address (or an allow list of Plex usernames)."})
                    return self.send(200, {"ok": True, "message": "Found your Plex server. People who can see it can sign in."})
                if what == "google":
                    ok = bool(s["google.client_id"] and s["google.client_secret"] and s["google.allowed"])
                    return self.send(200, {"ok": ok, "message": "Google sign-in is configured. Try it from the sign-in page." if ok
                                           else "Add the client ID, client secret and at least one allowed email or @domain."})
                if what == "smtp":
                    to = d.get("to") or me["email"] or me["kindle"]
                    if not to:
                        return self.send(200, {"ok": False, "message": "Enter an address to send the test to."})
                    if not s["smtp.host"]:
                        return self.send(200, {"ok": False, "message": "Email isn't set up yet. An admin can add SMTP details in Settings."})
                    if not s["smtp.password"]:
                        return self.send(200, {"ok": False, "message": "Couldn't send email: (535, b'5.7.3 Authentication unsuccessful')"})
                    return self.send(200, {"ok": True, "message": f"Test email sent to {to}."})
                return self.send(404, {"detail": "Not found"})
            if p == "/api/admin/users":
                name, pw = (d.get("username") or "").strip(), d.get("password") or ""
                if len(name) < 2 or len(pw) < 8:
                    return self.send(400, {"detail": "Username and a password of at least 8 characters are required"})
                if any(x["username"].lower() == name.lower() for x in STATE["users"]):
                    return self.send(409, {"detail": "That username is taken"})
                STATE["next_uid"] += 1
                STATE["users"].append({"id": STATE["next_uid"], "username": name, "display_name": d.get("displayName") or name,
                                       "source": "local", "email": "", "is_admin": bool(d.get("admin")),
                                       "created_at": "2026-12-11 10:00:00", "kindle": ""})
                return self.send(200, {"message": f"Added {name}"})
        if p == "/api/shelfmark/download":
            return self.send(200, {"message": "Getting your copy", "job": d.get("token")})
        if p == "/api/authors":
            a = author_by_fid(d.get("foreignId"))
            return self.send(200, {"id": a["id"] if a else 200})
        if p.endswith("/kindle"):
            return self.send(200, {"message": f"Sent to {me['kindle']}"})
        if p == "/api/books/get" or (p.startswith("/api/books/") and p.endswith("/get")):
            b = books.get(d.get("foreignId")) if p == "/api/books/get" else by_id(int(p.split("/")[3]))
            if not b:
                return self.send(404, {"detail": "Book not found."})
            if not b["id"]:
                b["id"] = b["libraryId"] = 2000 + (ALL.index(b) if b in ALL else 500 + list(books).index(b["foreignId"]))
                b["added"] = dt.datetime.utcnow().isoformat() + "Z"
            b["state"], b["progress"] = "downloading", 5
            return self.send(200, {"state": "downloading", "message": "Downloading - usually ready in about a minute.", "bookId": b["id"]})
        return self.send(404, {"detail": "Not found"})


reset(os.environ.get("MOCK_MODE", "normal"))

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    print(f"Mock on http://localhost:{port}/ (mode={STATE['mode']})")
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
