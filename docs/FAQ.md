# Readhaus FAQ & troubleshooting

Can't find your answer? See **[Setup](SETUP.md)** and **[Using Readhaus](USING.md)**, or open an issue on GitHub.

**Jump to:** [The basics](#the-basics) · [Installing & connecting](#installing--connecting) ·
[Getting books](#getting-books) · [Shelfmark](#shelfmark-find-other-copies) · [Book info](#book-info-hardcover-open-library-nyt) · [Signing in](#signing-in) ·
[Kindle, Kobo & devices](#kindle-kobo--devices) · [Security & privacy](#security--privacy) ·
[Admin & maintenance](#admin--maintenance) · [Quick fixes table](#quick-fixes-table)

---

## The basics

**What is Readhaus?**
A simple, family-friendly website for your household's e-book library. People browse popular books, search,
follow authors, tap **Get book**, and send the book to their e-reader. [Bindery](https://github.com/vavallee/bindery)
does the actual finding and downloading behind the scenes.

**Does Readhaus come with books, or a place to get them?**
No. Readhaus ships no content and no download sources. It drives *your* Bindery, which uses *your* indexers and
download client. You're responsible for what you add to your library.

**What does it cost?**
Nothing. Readhaus is open source under the [MIT license](../LICENSE). Hardcover and Open Library are free too.

**Why not just use Bindery?**
Bindery is built for the person who runs the server. Readhaus is for everyone else: big covers, one button per
book, Send to Kindle, family sign-in, and nothing to configure.

**Do I need Calibre or Calibre-Web?**
No. Readhaus serves the files straight from Bindery's library folder. The one exception is the optional
[Shelfmark](#shelfmark-find-other-copies) add-on, which hands its books to Calibre-Web.

**Does it do audiobooks, comics or magazines?**
No. Readhaus is for e-books, and **E-books only** (Admin settings → Downloads) actively keeps audiobooks out.
Comics can show up as e-books if Apple or Bindery list them that way.

**What file formats will people get?**
Whatever Bindery downloaded, usually EPUB, sometimes PDF, MOBI or AZW3. Your quality profile in Bindery decides
which formats it prefers.

---

## Installing & connecting

**What's the easiest way to install everything?**
The [Quick start](QUICKSTART.md): three commands start Readhaus, Bindery, Prowlarr and SABnzbd, already connected.
Shelfmark is one optional extra command.

**The first screen says "For safety, finish setup from your home network."**
The first admin can only be created from a private (LAN) address, so nobody on the internet can claim a new
install. Open Readhaus by its local IP (`http://192.168.x.x:8090`). To set up remotely, set `SETUP_TOKEN` in
`.env`, restart, and open `https://your-address/?setup=<token>`. Remove the token afterwards.

**"Not connected to Bindery."**

| Check | Fix |
|---|---|
| Wrong address | From the Readhaus host, open the same URL. In Docker, use the **container name** (`http://bindery:8787`), not `localhost`. |
| Different Docker networks | Put both containers on the same network (the example uses `books`), or use the host's IP and port. |
| Wrong API key | Copy it again from Bindery → **Settings → General → Security**. Watch for a trailing space. |

**"Where new books go" lists nothing.**
Bindery has no root folder or quality profile yet. Add them in Bindery, then come back and press **Test Bindery**.

**A book says Ready, but Download says the file wasn't found.**
Readhaus and Bindery see the library at different paths. Mount the library into Readhaus at **the same path
Bindery uses inside its container** (usually `/books`). See [Setup §4.3](SETUP.md#43-let-readhaus-reach-bindery-and-its-files).

**Can Readhaus run without Docker?**
Yes, it's one Python file. `pip install fastapi "uvicorn[standard]" httpx itsdangerous`, then
`uvicorn app:app --port 8090` inside `app/`. Docker is easier to keep updated.

**Which ports must be open to the internet?**
Only HTTPS (443) on your reverse proxy, forwarded to Readhaus on 8090. Never expose Bindery, Prowlarr or the
download client.

---

## Getting books

**I tapped Get book. How long does it take?**
Usually a few minutes. You'll see **Downloading %**, then the book moves to **Ready** in My Books.

**It says "Waiting for release." What now?**
Nothing. Either the book isn't out yet, or Bindery couldn't find a copy that matches your rules. Bindery keeps
searching on its own schedule and downloads it when it can. Admins can check Bindery's **Wanted** list and
logs to see why.

**It got the wrong edition, or a book in another language.**
That's decided in Bindery. Set its preferred language to English (or yours) and add reject words for things
like `abridged` or foreign-language tags. Then delete the bad file in Bindery and search again.

**Nothing ever downloads, even old popular books.**
Test inside Bindery: open the book there and run a manual search. If Bindery finds nothing, the problem is the
indexers or download client, not Readhaus. A common cause: **Prowlarr rejects Bindery's requests** because of
its allowed hosts setting. Add Bindery's hostname to Prowlarr's allowed hosts, or connect by IP.

**What does Follow do?**
Following an author makes **new** books download automatically when they come out. It does not download their
whole back catalog. Tap **Get book** on the older ones you want.

**How do I take a book off "Waiting for release"?**
Tap **Remove** under it in My Books, or open the book and tap **Remove from waiting list**. Readhaus stops looking for it.
Nothing is deleted, and **Get book** asks for it again.

**How do I remove a book?**
Delete it in Bindery. Readhaus shows whatever is in Bindery's library.

**Can I request a book that Discover and search don't show?**
Yes, if your admin has turned on Shelfmark: scroll to the bottom of the search results and tap **Find other copies**.
Before that, try the author's name or a shorter title. Search covers everything Hardcover (or Open Library) knows,
which is almost every published book.

**Can two people get the same book?**
Yes, and it's only downloaded once. The library is shared by the household.

---

## Shelfmark (Find other copies)

**What is it, and do I need it?**
[Shelfmark](https://github.com/calibrain/shelfmark) is an optional second search engine you run next to Readhaus. It adds
**Find other copies**, for when Bindery picks the wrong copy or finds none. It's **off by default**, and Readhaus works
fine without it. Setup is in [Setup §6.1](SETUP.md#shelfmark-optional).

**There's no Find other copies button.**

| Check | Fix |
|---|---|
| Turned off | **Admin settings → Downloads → Shelfmark** → turn it on, **Save changes** |
| Page was already open | Refresh it. Readhaus checks once per visit. |
| The book is already **Ready** | The button only shows on books you don't have yet |

**What do the Test Shelfmark messages mean?**

| Message | Fix |
|---|---|
| Couldn't reach Shelfmark | In Docker, use the container name (`http://shelfmark:8084`), not `localhost`, and put both on the same network |
| Didn't accept the API key | It must match `SHELFMARK_API_KEY` on the Shelfmark container. Recreate that container after changing it. |
| No sources are turned on there yet | Connect a source in Shelfmark, such as your Prowlarr |

**It says Shelfmark took too long.**
Readhaus waits 55 seconds. A slow indexer is the usual cause. Try again, or run the same search in Prowlarr to find the slow one.

**It says "That result has expired."**
Results are good for 50 minutes, and restarting Readhaus clears them. Search again.

**It says "Didn't work."**
Shelfmark couldn't download that copy. Try another one. The reason is in Shelfmark's own download list.

**It says "Added", but the book isn't in My Books.**
Shelfmark hands finished books to Calibre-Web, which can take a few minutes. If it never shows up, check that Shelfmark's
output folder is the ingest folder Calibre-Web watches, and that the Calibre library is mounted into Readhaus at
`/calibre-library`.

**Who can use it?**
Everyone who can sign in to Readhaus. Audiobooks are hidden while **E-books only** is on.

---

## Book info (Hardcover, Open Library, NYT)

**Do I need Hardcover?**
It's recommended, not required. Hardcover gives the best covers, ratings, trending lists and new-release data.
Without it, Readhaus uses **Open Library** automatically (free, no key), which has less data on brand-new books.

**My Hardcover token stopped working.**
Hardcover tokens **expire every January 1**. Readhaus warns admins in December. Get a new one at
<https://hardcover.app/account/api>, paste it into **Admin settings → Book info**, and press **Test**.

**Where do the Top 10, the Genres tab and the covers come from?**
Apple Books' public charts and catalogue (free, no key): the Top 10 is Apple's Top Paid e-book chart, the Genres tab
uses Apple's chart for each genre, and covers are the publisher's high-resolution e-book art. Book details (series,
pages, ratings) come from Hardcover. Each piece has its own switch in **Admin settings → Book info → Apple Books**.

**The Top 10 or a genre shows an older list.**
Apple's chart server is sometimes slow. Readhaus then keeps the last good list (up to 2 days old) and tries again in
5 minutes, so a shelf never empties.

**Why can't I get an NYT key?**
The New York Times currently only accepts developer sign-ups from invited email addresses. You don't need it:
Discover's Top 10 comes from Apple Books. If you already have a key, paste it in **Book info** to
show the NYT Fiction and Nonfiction lists.

**Discover looks the same all day.**
Discover and Genres refresh every 6 hours in the background, so they always load instantly. Changing a setting in
Admin settings refreshes them on the next visit.

**Book pages are missing series or page counts.**
Hardcover allows 60 requests a minute (10 at once) and 5,000 a day. Readhaus stays under that and retries when
Hardcover says slow down, but on a very busy day details can be briefly missing. They fill in on the next visit.

**Discover is empty or very slow.**
Test **Hardcover** in **Book info**. If it fails and **Backup source: Open Library** is off, Discover has no
data source. Turn the backup on or fix the token.

---

## Signing in

**How does Emby or Jellyfin sign-in work without an API key?**
Readhaus sends the username and password to your Emby/Jellyfin server exactly like the Emby or Jellyfin app
would, reads whether the account is valid (and an admin), then **signs straight back out**. No token or password
from your media server is stored.

**Plex says "You're not allowed."**
The person's Plex account can't see your server. Share a library with them in Plex, or add their Plex username
or email under **Plex → Allowed**.

**Google says `redirect_uri_mismatch`.**
The redirect URI in Google Cloud doesn't exactly match the one Readhaus shows on the Google card
(`<public address>/auth/google/callback`). Check the protocol (`https`), the host name and the trailing path.
Also set the **Public address** in Admin settings.

**Single sign-on works, but nobody becomes admin.**
Your provider must include a `groups` claim in the token, and the group name must exactly match **Admin group**.
In Authentik and Keycloak, add a groups mapper. In Entra ID, enable **groups claims** on the app registration.

**Which sign-in methods can I combine?**
Any of them. Turn on as many as you like. At least one must stay on; Readhaus turns Readhaus accounts back on
if you turn everything off.

**Someone is locked out after too many tries.**
After 8 failed sign-ins from one address in 10 minutes, Readhaus makes that address wait. It clears on its own
in 10 minutes.

**Can people sign up on their own?**
No. An admin adds Readhaus accounts, or you allow them through Emby, Jellyfin, Plex, Google or SSO.

---

## Kindle, Kobo & devices

**Send to Kindle says it sent, but nothing arrives.**

| Cause | Fix |
|---|---|
| Sender not approved | On Amazon: **Manage Your Content and Devices → Preferences → Personal Document Settings** → add the **sender address shown in Readhaus Settings** |
| Wrong Kindle address | Copy the exact `@kindle.com` address from Amazon → **Devices** |
| Kindle offline | Connect it to Wi-Fi and sync |
| File type | Amazon accepts EPUB and PDF. It no longer accepts MOBI or AZW3, so prefer EPUB in Bindery's quality profile |
| Too big | Amazon's email limit is 50 MB. Use **Download file** and Amazon's Send to Kindle web page instead |

**There's no Send to Kindle button.**
The admin hasn't set up email (**Admin settings → Email**) or you haven't added your Kindle address in **Settings**.

**How do I get books onto a Kobo?**
Use the Kobo's web browser (**More → Beta Features → Web Browser**), sign in to Readhaus, and tap
**Download file**. See [Using Readhaus](USING.md#reading-on-a-kobo).

**Does it work on iPhone, Android, Boox, PocketBook…?**
Yes. Anything with a web browser can open Readhaus and download books.

**Can I switch between light and dark mode?**
Yes. Readhaus follows your device by default. Account menu → **Appearance** → **Light**, **Dark** or **Auto**.
The choice is remembered on that device.

**Is there an app?**
Readhaus is a website that works well on phones. Use **Add to Home Screen** for an app-style icon.

---

## Security & privacy

**Is it safe to put on the internet?**
Yes, with HTTPS. Put it behind a reverse proxy with a certificate. Readhaus secures sign-in cookies automatically over HTTPS, and **Admin settings → Sign-in** shows a green *Secure connection* note when it's working. Passwords are
hashed (PBKDF2), sign-in is rate-limited, and the first-run screen only works from your LAN. Keep everything
else (Bindery, Prowlarr, the download client) private.

**What does Readhaus send to other services?**

| Service | When | What |
|---|---|---|
| Hardcover | Always (if a token is set) | Searches and book lookups |
| Open Library | When Hardcover is missing or down | Searches and book lookups |
| NYT | Only with a key | Weekly list requests |
| Emby / Jellyfin / Plex / Google / your SSO | Only when someone signs in that way | The sign-in itself |
| Your SMTP server | Send to Kindle and test emails | The book file and the Kindle address |

No analytics, no telemetry, no ads.

**Where are passwords and keys stored?**
In `readhaus.db` in the `/data` volume, readable only by the container. Protect that folder like any other
secret, and don't commit your `.env` file to Git.

---

## Admin & maintenance

**How do I update?**
`docker compose pull && docker compose up -d`. If you built it from source, `git pull && docker compose up -d --build`. Your users and settings are kept in `/data`.

**What should I back up?**
The `readhaus-data` folder (the `/data` volume). Books are backed up with Bindery's library.

**Do settings in `.env` or in the app win?**
The app. Anything saved in **Admin settings** overrides `.env`. Use `.env` for the first start, or to manage
settings as code.

**How do I make someone an admin?**
**Admin settings → Users** → turn on **Admin** next to their name. Emby, Jellyfin and Plex admins, and members
of your SSO admin group, become admins automatically.

### I forgot the only admin password
Run this on the Docker host. Replace `admin` with your username and `NewPassword123` with the new password.
```bash
docker exec readhaus python -c 'import app; c = app.db(); c.execute("update users set password_hash=?, is_admin=1 where username=?", (app.hash_pw("NewPassword123"), "admin")); c.commit(); print("done")'
```
**Wait** until it prints `done`, then sign in with the new password.

**How do I start completely over?**
Stop Readhaus, delete the `readhaus-data` folder, and start it again. You'll see the first-run screen.
Bindery and your books aren't affected.

---

## Quick fixes table

| Symptom | Most likely cause | Fix |
|---|---|---|
| Can't create the admin account | Opened from outside the LAN | Use the local IP, or `SETUP_TOKEN` |
| Red **Bindery** warning | Address, network or API key | [Installing & connecting](#installing--connecting) |
| Discover empty | Hardcover token missing/expired and backup off | **Book info** → paste token or turn on Open Library |
| Stuck on **Waiting for release** | Bindery can't find a copy | Manual search in Bindery; check indexers and Prowlarr allowed hosts |
| No **Find other copies** button | Shelfmark is off, or the page was already open | [Shelfmark](#shelfmark-find-other-copies) |
| A Shelfmark book says **Added** but never appears | Wrong output folder, or no Calibre library mounted | [Shelfmark](#shelfmark-find-other-copies) |
| **Download** fails on a Ready book | Library mounted at a different path | Mount at the same path Bindery uses |
| Kindle gets nothing | Sender not on Amazon's approved list | Add it under Personal Document Settings |
| Audiobooks keep downloading | E-books only is off, or SABnzbd isn't connected | Admin settings → Downloads → E-books only → **Check now** |
| Google sign-in error | Redirect URI mismatch | Copy the exact URI from the Google card |
| Plex "not allowed" | Server not shared with that person | Share a library, or add them to Allowed |
| SSO user isn't admin | No `groups` claim | Add a groups mapper/claim in your provider |
| "Too many attempts" | 8 failed sign-ins in 10 min | Wait 10 minutes |
| Can't stay signed in at `http://IP:8090` | `COOKIE_SECURE=true` was forced | Remove it (the default `auto` handles HTTP and HTTPS) |
