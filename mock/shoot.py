"""Screenshot the Readhaus UI against the mock backend.  Usage: python3 shoot.py [port]
Light: desktop 1440x900 + mobile 390x844.  Dark: desktop admin pages.  Output: ../shots/
"""
import os, subprocess, sys, time
from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.abspath(os.path.join(HERE, "..", "shots"))
os.makedirs(OUT, exist_ok=True)
port = sys.argv[1] if len(sys.argv) > 1 else "8765"
srv = subprocess.Popen([sys.executable, os.path.join(HERE, "server.py"), port])
time.sleep(0.8)
base = f"http://127.0.0.1:{port}/"
console = []


def run(br, tag, vp, scheme, admin_only=False):
    ctx = br.new_context(viewport=vp, color_scheme=scheme, device_scale_factor=1 if tag == "desktop" else 2)
    pg = ctx.new_page()
    pg.on("console", lambda m: m.type in ("error", "warning") and console.append(f"{tag}/{scheme}: {m.text}"))
    pg.on("pageerror", lambda e: console.append(f"{tag}/{scheme} PAGEERROR: {e}"))
    sfx = "" if scheme == "light" else "-dark"

    def shot(name, full=False):
        pg.wait_for_timeout(350)
        pg.screenshot(path=f"{OUT}/{tag}-{name}{sfx}.png", full_page=full)

    def admin(section):
        pg.evaluate("document.querySelectorAll('.toast').forEach(t => t.remove())")
        pg.goto(base + "#/admin/" + section)
        pg.wait_for_selector("#adm-panel .panel-head")
        pg.wait_for_timeout(300)

    if not admin_only:
        # 1. first-run setup
        pg.goto(base + "__mock?mode=setup"); pg.goto(base)
        pg.wait_for_selector("#setup-form:not([hidden])")
        shot("01-setup")
        # 2. sign-in with Google button + error from the Google redirect
        pg.goto(base + "__mock?mode=normal"); pg.goto(base + "?signin=google-not-allowed")
        pg.wait_for_selector("#si-notice:not([hidden])")
        assert "signin=" not in pg.url, "URL not cleaned: " + pg.url
        shot("02-signin-google-error")
        pg.fill("#si-user", "chris"); pg.fill("#si-pass", "many"); pg.click("#signin-form [type=submit]")
        pg.wait_for_function("document.querySelector('#si-error').textContent.length > 0")
        shot("02b-signin-429")
    else:
        pg.goto(base + "__mock?mode=normal"); pg.goto(base); pg.wait_for_selector("#si-user")
    pg.fill("#si-user", "chris"); pg.fill("#si-pass", "hunter22"); pg.click("#signin-form [type=submit]")
    pg.wait_for_selector(".hero"); pg.wait_for_timeout(600)
    assert pg.locator(".avatar-dot").count() == 1, "admin avatar badge missing"

    if not admin_only:
        shot("03-discover")
        # 4. My Books default, then sorted by author + genre filter
        pg.goto(base + "#/books"); pg.wait_for_selector(".lib-tools"); pg.wait_for_timeout(300)
        shot("04-mybooks-default")
        pg.select_option("[data-lib=sort]", "author")
        pg.select_option("[data-lib=genre]", "Mystery")
        pg.wait_for_selector(".group.by-author")
        shot("04b-mybooks-author-mystery", full=True)
        # persistence across reloads
        pg.reload(); pg.wait_for_selector(".group.by-author")
        assert pg.eval_on_selector("[data-lib=sort]", "e => e.value") == "author", "sort not remembered"
        # 5. list view (filters cleared, sorted by rating)
        pg.click("[data-action=lib-clear] >> nth=0"); pg.wait_for_timeout(200)
        pg.select_option("[data-lib=sort]", "rating")
        pg.click("[data-action=lib-view][data-view=list]"); pg.wait_for_selector(".blist")
        shot("05-mybooks-list")
        pg.fill("#lib-q", "salt"); pg.wait_for_timeout(200); shot("05b-mybooks-text-filter")
        pg.fill("#lib-q", "zzzz"); pg.wait_for_selector("#lib-results .empty"); shot("05c-mybooks-no-match")
        pg.click("#lib-results [data-action=lib-clear]"); pg.click("[data-action=lib-view][data-view=grid]")
        pg.select_option("[data-lib=sort]", "added")
        # 6. Settings dialog (local user: change password)
        pg.click("#account-btn"); pg.wait_for_timeout(200); shot("06-account-menu")
        pg.click("#menu [data-action=settings]"); pg.wait_for_selector("#pw-form"); shot("06b-settings")
        pg.eval_on_selector("#dlg-settings .dlg-body", "e => e.scrollTop = e.scrollHeight")
        pg.fill("#pw-cur", "old"); pg.fill("#pw-new", "short"); pg.click("#pw-form [type=submit]")
        shot("06c-settings-password")
        pg.keyboard.press("Escape")

    # 7. Admin: health banner + each section
    admin("signin"); shot("07-admin-health"); shot("07b-admin-signin", full=True)
    pg.click("[data-action=adm-test][data-what=emby]"); pg.wait_for_selector("#tr-emby.ok")
    pg.click("[data-action=adm-test][data-what=google]"); pg.wait_for_selector("#tr-google.ok")
    shot("07c-admin-signin-tested", full=True)
    admin("bookinfo"); pg.click("[data-action=adm-test][data-what=hardcover]"); pg.wait_for_selector("#tr-hardcover.ok")
    shot("08-admin-bookinfo", full=True)
    admin("downloads"); pg.wait_for_selector("#bindery-ids .help-text"); shot("09-admin-downloads-disconnected", full=True)
    pg.fill("#f-bindery-api-key", "abc123"); pg.click("#adm-form [type=submit]")
    pg.wait_for_selector("#bindery-ids select:not([disabled])")
    pg.click("[data-action=adm-test][data-what=bindery]"); pg.wait_for_selector("#tr-bindery.ok")
    shot("09b-admin-downloads-connected", full=True)
    admin("email")
    pg.fill("#f-smtp-host", "smtp.office365.com"); pg.fill("#f-smtp-user", "books@example.com")
    pg.fill("#f-smtp-sender", "books@example.com"); pg.fill("#smtp-to", "chris@example.com")
    pg.click("[data-action=adm-test][data-what=smtp]"); pg.wait_for_selector("#tr-smtp.fail")
    shot("10-admin-email-test-fail", full=True)
    pg.fill("#f-smtp-password", "app-password"); pg.click("#adm-form [type=submit]"); pg.wait_for_timeout(400)
    pg.evaluate("document.querySelectorAll('.toast').forEach(t => t.remove())")
    pg.click("[data-action=adm-test][data-what=smtp]"); pg.wait_for_selector("#tr-smtp.ok")
    shot("10b-admin-email-ok", full=True)
    admin("users"); pg.wait_for_selector(".utable"); shot("11-admin-users", full=True)
    if not admin_only:
        pg.click("[data-action=adm-user-reset] >> nth=1"); pg.wait_for_selector("#ask-input"); shot("11b-admin-reset-password")
        pg.keyboard.press("Escape")
        pg.fill("#nu-user", "robin"); pg.fill("#nu-pass", "longenough"); pg.click("#adm-adduser [type=submit]")
        pg.wait_for_selector("text=robin"); pg.wait_for_timeout(300)
        pg.click("[data-action=adm-user-remove][data-name=robin]"); pg.wait_for_selector("#dlg-ask[open]"); shot("11c-admin-remove-confirm")
        pg.click("#ask-form [type=submit]"); pg.wait_for_timeout(500)
        assert pg.locator("[data-name=robin]").count() == 0, "user not removed"
        admin("about"); shot("12-admin-about")
        # health now clean except the Hardcover expiry warning
        admin("signin"); shot("07d-admin-health-after")
        # Kindle settings now show the approved-sender help
        pg.click("#account-btn"); pg.click("#menu [data-action=settings]"); pg.wait_for_selector(".sender-help")
        shot("06d-settings-kindle-sender")
        pg.keyboard.press("Escape")
    assert pg.evaluate("window.__xss") is None, "XSS executed"
    ctx.close()


try:
    with sync_playwright() as p:
        br = p.chromium.launch()
        run(br, "desktop", {"width": 1440, "height": 900}, "light")
        run(br, "mobile", {"width": 390, "height": 844}, "light")
        run(br, "desktop", {"width": 1440, "height": 900}, "dark", admin_only=True)
        br.close()
finally:
    srv.terminate()
unexpected = [c for c in console if not any(f"status of {n}" in c for n in (401, 429, 503))]
print("console (all):", *(console or ["none"]), sep="\n  ")
print("UNEXPECTED console errors:", unexpected or "none")
