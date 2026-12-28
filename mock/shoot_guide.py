"""Screenshots for docs/SETUP.md, docs/USING.md and docs/FAQ.md, taken against the mock.
Usage: python3 shoot_guide.py [port]   Output: ../docs/guide/*.png (desktop 1440x900, a few mobile 390x844)
"""
import os, subprocess, sys, time
from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.abspath(os.path.join(HERE, "..", "docs", "guide"))
os.makedirs(OUT, exist_ok=True)
port = sys.argv[1] if len(sys.argv) > 1 else "8777"
srv = subprocess.Popen([sys.executable, os.path.join(HERE, "server.py"), port])
time.sleep(0.8)
base = f"http://127.0.0.1:{port}/"
errors = []


def make(br, mobile=False):
    ctx = br.new_context(viewport={"width": 390, "height": 844} if mobile else {"width": 1440, "height": 900},
                         device_scale_factor=2 if mobile else 1)
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    return pg


def shot(pg, name, full=False, top=True):
    pg.evaluate("document.querySelectorAll('.toast').forEach(t => t.remove())")
    if top:
        pg.evaluate("window.scrollTo(0, 0)")
    pg.wait_for_timeout(350)
    pg.screenshot(path=f"{OUT}/{name}.png", full_page=full)
    print("shot", name)


def signin(pg, mode="guide"):
    pg.goto(base + f"__mock?mode={mode}"); pg.goto(base); pg.wait_for_selector("#si-user")
    pg.fill("#si-user", "chris"); pg.fill("#si-pass", "hunter22"); pg.click("#signin-form [type=submit]")
    pg.wait_for_selector(".hero")


def admin(pg, section):
    pg.goto(base + "#/admin/" + section); pg.wait_for_selector("#adm-form, .utable, .about-dl, .pcard", timeout=8000)
    pg.wait_for_timeout(300)


with sync_playwright() as p:
    br = p.chromium.launch()
    pg = make(br)

    # --- first run
    pg.goto(base + "__mock?mode=setup"); pg.goto(base); pg.wait_for_timeout(600)
    shot(pg, "01-first-run-setup")
    pg.goto(base + "__mock?mode=guide"); pg.goto(base); pg.wait_for_selector("#si-user")
    shot(pg, "02-sign-in")

    # --- admin settings, in setup order
    signin(pg)
    admin(pg, "downloads"); shot(pg, "10-admin-health-banner")
    shot(pg, "11-admin-downloads-empty", full=True)
    pg.fill("#f-bindery-api-key", "abc123"); pg.click("#adm-form [type=submit]"); pg.wait_for_timeout(700)
    pg.click("[data-action=adm-test][data-what=bindery]"); pg.wait_for_selector("#tr-bindery.ok")
    shot(pg, "12-admin-downloads-connected", full=True)
    pg.click("[data-setting='shelfmark.enabled']")
    pg.fill("#f-shelfmark-url", "http://shelfmark:8084"); pg.fill("#f-shelfmark-api-key", "abc123")
    pg.click("[data-action=adm-test][data-what=shelfmark]"); pg.wait_for_selector("#tr-shelfmark.ok")
    pg.evaluate("document.querySelectorAll('.toast').forEach(t => t.remove())")
    pg.locator(".pcard", has=pg.locator("#f-shelfmark-url")).screenshot(path=f"{OUT}/18-admin-shelfmark.png"); print("shot 18-admin-shelfmark")
    admin(pg, "bookinfo"); pg.click("[data-action=adm-test][data-what=hardcover]"); pg.wait_for_selector("#tr-hardcover.ok")
    shot(pg, "13-admin-book-info", full=True)
    admin(pg, "signin"); shot(pg, "14-admin-sign-in", full=True)
    admin(pg, "email")
    pg.fill("#f-smtp-host", "smtp.gmail.com"); pg.fill("#f-smtp-user", "books@example.com")
    pg.fill("#f-smtp-password", "app-password"); pg.fill("#f-smtp-sender", "books@example.com")
    pg.click("#adm-form [type=submit]"); pg.wait_for_timeout(600)
    pg.fill("#smtp-to", "chris@example.com")
    pg.click("[data-action=adm-test][data-what=smtp]"); pg.wait_for_selector("#tr-smtp.ok")
    shot(pg, "15-admin-email", full=True)
    admin(pg, "users"); pg.wait_for_selector(".utable"); shot(pg, "16-admin-users", full=True)
    admin(pg, "about"); shot(pg, "17-admin-about")

    # --- reader screens
    pg.goto(base + "#/discover"); pg.wait_for_selector(".top10 .rank"); shot(pg, "20-discover")
    pg.evaluate("window.scrollTo(0, document.querySelector('.top10').closest('.section').getBoundingClientRect().top + scrollY - 80)")
    shot(pg, "21-discover-top-10", top=False)
    pg.goto(base + "#/genres"); pg.wait_for_selector(".genre-chips"); pg.wait_for_timeout(500); shot(pg, "35-genres")
    pg.goto(base + "#/search?q=salt"); pg.wait_for_timeout(900); shot(pg, "22-search")
    pg.goto(base + "#/discover"); pg.wait_for_selector(".top10 .rank")
    pg.click("#main [data-action=open] >> nth=0"); pg.wait_for_selector("#dlg-book[open]"); pg.wait_for_timeout(500)
    pg.screenshot(path=f"{OUT}/23-book-details.png"); print("shot 23-book-details")
    pg.keyboard.press("Escape")      # a book that isn't in the library yet, so it offers other copies
    pg.locator("#main .card", has=pg.locator("[data-action=get]")).first.locator("[data-action=open]").first.click()
    pg.click("#book-copies [data-sm-find]"); pg.wait_for_selector("#book-copies .sm-row"); pg.wait_for_timeout(300)
    pg.screenshot(path=f"{OUT}/36-find-other-copies.png"); print("shot 36-find-other-copies")
    pg.keyboard.press("Escape")
    pg.goto(base + "#/authors"); pg.wait_for_timeout(700); shot(pg, "24-authors")
    pg.click("#main [data-action=author], #main a[href^='#/author/'] >> nth=0"); pg.wait_for_timeout(900)
    shot(pg, "25-author-page")
    pg.goto(base + "#/books"); pg.wait_for_selector(".lib-tools"); pg.wait_for_timeout(300); shot(pg, "26-my-books")
    pg.click("[data-action=lib-view][data-view=list]"); pg.wait_for_selector(".blist"); shot(pg, "27-my-books-list")
    pg.click("[data-action=lib-view][data-view=grid]")
    pg.click("#account-btn"); pg.wait_for_timeout(250); shot(pg, "28-account-menu")
    pg.click("#menu [data-action=settings]"); pg.wait_for_selector("#pw-form"); pg.wait_for_timeout(400)
    pg.screenshot(path=f"{OUT}/29-my-settings.png"); print("shot 29-my-settings")

    # --- phone
    m = make(br, mobile=True)
    signin(m)
    m.wait_for_selector(".top10 .rank"); shot(m, "30-phone-discover")
    m.goto(base + "#/books"); m.wait_for_selector(".lib-tools"); m.wait_for_timeout(300); shot(m, "31-phone-my-books")

    # --- appearance menu + dark mode
    pg.goto(base + "#/discover"); pg.reload(); pg.wait_for_selector(".top10 .rank")
    pg.click("#account-btn"); pg.wait_for_timeout(250)
    pg.screenshot(path=f"{OUT}/34-appearance-menu.png", clip={"x": 1060, "y": 0, "width": 380, "height": 380}); print("shot 34-appearance-menu")
    pg.keyboard.press("Escape")
    dctx = br.new_context(viewport={"width": 1440, "height": 900}, color_scheme="dark")
    d = dctx.new_page(); d.on("pageerror", lambda e: errors.append(str(e)))
    signin(d); d.wait_for_selector(".top10 .rank"); shot(d, "32-dark-discover")
    d.goto(base + "#/books"); d.wait_for_selector(".lib-tools"); d.wait_for_timeout(300); shot(d, "33-dark-my-books")

    # --- Open Library fallback banner
    signin(pg, "openlibrary"); admin(pg, "bookinfo"); shot(pg, "40-open-library-banner")
    br.close()

srv.terminate()
print("page errors:", errors or "none")
