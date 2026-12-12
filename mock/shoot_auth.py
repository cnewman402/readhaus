"""Screenshot the v0.2 sign-in additions against the mock.  Usage: python3 shoot_auth.py [port]
Light only, desktop 1440x900 + mobile 390x844.  Output: ../shots/<tag>-2x-*.png
"""
import os, subprocess, sys, time
from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.abspath(os.path.join(HERE, "..", "shots"))
os.makedirs(OUT, exist_ok=True)
port = sys.argv[1] if len(sys.argv) > 1 else "8766"
srv = subprocess.Popen([sys.executable, os.path.join(HERE, "server.py"), port])
time.sleep(0.8)
base = f"http://127.0.0.1:{port}/"
console = []


def run(br, tag, vp):
    ctx = br.new_context(viewport=vp, device_scale_factor=1 if tag == "desktop" else 2)
    pg = ctx.new_page()
    pg.on("console", lambda m: m.type in ("error", "warning") and console.append(f"{tag}: {m.text}"))
    pg.on("pageerror", lambda e: console.append(f"{tag} PAGEERROR: {e}"))

    def shot(name, full=False):
        pg.evaluate("window.scrollTo(0, 0); document.querySelectorAll('.toast').forEach(t => t.remove())")
        pg.wait_for_timeout(300)
        pg.screenshot(path=f"{OUT}/{tag}-20-{name}.png", full_page=full)

    pg.goto(base + "__mock?mode=normal"); pg.goto(base)
    pg.wait_for_selector("#si-plex:not([hidden])")
    for sel in ("#si-user", "#si-google", "#si-oidc"):
        assert pg.is_visible(sel), sel + " hidden"
    assert pg.inner_text("#si-sub") == "Use your Readhaus, Emby or Jellyfin account.", pg.inner_text("#si-sub")
    assert pg.inner_text("#si-oidc") .strip() == "Continue with Microsoft"
    shot("signin-all-methods", full=tag == "mobile")
    # Plex button -> mock bounces back with plex-not-allowed
    pg.click("#si-plex"); pg.wait_for_selector("#si-notice:not([hidden])")
    assert "signin=" not in pg.url, "URL not cleaned: " + pg.url
    assert "Plex server" in pg.inner_text("#si-notice")
    shot("signin-plex-not-allowed")

    pg.fill("#si-user", "chris"); pg.fill("#si-pass", "hunter22"); pg.click("#signin-form [type=submit]")
    pg.wait_for_selector(".hero")
    # Discover: NYT shelf with rank badges + weeks on the list
    pg.wait_for_selector(".rank")
    assert pg.inner_text("#sh-1") == "NYT Best Sellers: Fiction", pg.inner_text("#sh-1")
    assert "week of Dec 14" in pg.inner_text("#sh-1 + .section-sub")
    assert pg.locator("#shelf-1 .card-weeks").count() > 0
    pg.evaluate("document.querySelectorAll('.toast').forEach(t => t.remove()); "
                "window.scrollTo(0, document.querySelector('#sh-1').closest('.section').getBoundingClientRect().top + scrollY - (innerWidth < 760 ? 140 : 80))")
    pg.wait_for_timeout(300)
    pg.screenshot(path=f"{OUT}/{tag}-21-discover-nyt.png")
    pg.goto(base + "#/admin/bookinfo"); pg.wait_for_selector("#f-nyt-api-key")
    pg.click("[data-action=adm-test][data-what=nyt]"); pg.wait_for_selector("#tr-nyt.ok")
    assert pg.get_attribute("#f-metadata-fallback-l + .switch", "aria-checked") == "true"
    shot("admin-bookinfo-nyt", full=True)
    pg.goto(base + "#/admin/signin"); pg.wait_for_selector(".pcard")
    assert pg.locator(".pcard").count() == 6, "expected 6 provider cards"
    for what in ("jellyfin", "plex", "oidc"):
        pg.click(f"[data-action=adm-test][data-what={what}]"); pg.wait_for_selector(f"#tr-{what}.ok")
    pg.evaluate("document.querySelectorAll('.toast').forEach(t => t.remove())")
    shot("admin-signin-cards", full=True)

    pg.goto(base + "#/admin/users"); pg.wait_for_selector(".utable")
    labels = pg.eval_on_selector_all(".utable .src", "els => els.map(e => e.textContent)")
    assert set(labels) >= {"Readhaus", "Emby", "Jellyfin", "Google", "SSO", "Plex"}, labels
    assert pg.locator(".utable b").count() == 0, "display name HTML not escaped"
    shot("admin-users-sources", full=True)
    # Open Library fallback: no Hardcover token -> info banner, shelves say "From Open Library"
    pg.goto(base + "__mock?mode=openlibrary"); pg.goto(base); pg.wait_for_selector("#si-user")
    pg.fill("#si-user", "chris"); pg.fill("#si-pass", "hunter22"); pg.click("#signin-form [type=submit]")
    pg.wait_for_selector(".section-sub")
    assert pg.inner_text("#sh-0 + .section-sub") == "From Open Library"
    pg.goto(base + "#/admin/bookinfo"); pg.wait_for_selector("#adm-health .notice")
    assert "Open Library" in pg.inner_text("#adm-health")
    if tag == "desktop":
        shot("admin-openlibrary-banner")
    ctx.close()


try:
    with sync_playwright() as p:
        br = p.chromium.launch()
        run(br, "desktop", {"width": 1440, "height": 900})
        run(br, "mobile", {"width": 390, "height": 844})
        br.close()
finally:
    srv.terminate()
unexpected = [c for c in console if "status of 401" not in c]
print("console (all):", *(console or ["none"]), sep="\n  ")
print("UNEXPECTED console errors:", unexpected or "none")
