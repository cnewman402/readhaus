# Setting up Readhaus

This guide takes you from nothing to a working Readhaus that your household can use.
Plan on **about 20 minutes** if Bindery is already running.

> New to Readhaus? Read **[What you need](#1-what-you-need)** first.
> Questions or something not working? See the **[FAQ](FAQ.md)**. For the reader side, see **[Using Readhaus](USING.md)**.

**Contents**
1. [What you need](#1-what-you-need)
2. [How the pieces fit](#2-how-the-pieces-fit)
3. [Prepare Bindery](#3-prepare-bindery)
4. [Install Readhaus](#4-install-readhaus)
5. [Create the admin account](#5-create-the-admin-account)
6. [Admin settings, section by section](#6-admin-settings-section-by-section)
7. [Put it on the internet (optional)](#7-put-it-on-the-internet-optional)
8. [Add your household](#8-add-your-household)
9. [Updating, backups and moving](#9-updating-backups-and-moving)

---

> **Starting from nothing?** The [Quick start](QUICKSTART.md) sets up everything at once with three commands.
> This guide is for adding Readhaus to a Bindery and Prowlarr you already run.

## 1. What you need

| | Needed? | What it's for |
|---|---|---|
| **A computer that runs Docker** | Required | Readhaus is one small container. A Linux server, NAS, Proxmox LXC or VM all work. |
| **[Bindery](https://github.com/vavallee/bindery)** | Required | Finds, downloads and files the books. Readhaus is the friendly front end for it. |
| **Indexers + a download client, connected to Bindery** | Required | Where the books come from. Usually Prowlarr plus SABnzbd, NZBGet or qBittorrent. Readhaus never talks to these directly. |
| **Hardcover token** | Recommended | Covers, synopses, ratings, trending. Free. Without it Readhaus uses Open Library. |
| **A web address with HTTPS** | Recommended | Only if people will use it away from home. |
| **An email account (SMTP)** | Optional | Turns on **Send to Kindle**. |
| **Emby, Jellyfin, Plex, Google or single sign-on** | Optional | Lets people sign in with an account they already have. |
| Calibre / Calibre-Web | **Not needed** | |

**Ports used**

| Service | Default port | Needs to be reachable by |
|---|---|---|
| Readhaus | 8090 | Your readers (and your reverse proxy) |
| Bindery | 8787 | Readhaus only. Keep it private. |
| Prowlarr / download client | 9696 / 8080 | Bindery only. Keep them private. |

---

## 2. How the pieces fit

```
 Reader's phone / Kindle / Kobo
            │
            ▼
      ┌──────────┐   book info    ┌───────────────────────────┐
      │ Readhaus │ ─────────────► │ Hardcover / Open Library  │
      └────┬─────┘                └───────────────────────────┘
           │ "get this book"
           ▼
      ┌──────────┐  search   ┌──────────┐        ┌─────────────────┐
      │ Bindery  │ ────────► │ Prowlarr │        │ Download client │
      └────┬─────┘           └──────────┘        └────────┬────────┘
           │ ◄──────────────── finished file ──────────────┘
           ▼
     Library folder ──(read-only)──► Readhaus serves Download / Send to Kindle
```

Readhaus keeps its own users and settings. **Bindery keeps the books.** Readhaus only reads Bindery's
library folder, so it can hand files to readers.

---

## 3. Prepare Bindery

Readhaus works with a normal Bindery install. Before you continue, check these five things in Bindery:

| # | In Bindery | Set it to |
|---|---|---|
| 1 | **Indexers** | Connected (for example, synced from Prowlarr) |
| 2 | **Download client** | Connected, and finished downloads are imported |
| 3 | **Root folder** | At least one, for example `/books` |
| 4 | **Quality profile** | One for e-books (Bindery's **E-Book** profile is ideal) |
| 5 | **Metadata source** | **Hardcover** (much faster and more complete than the alternatives) |

Then copy Bindery's **API key** from **Settings → General → Security**. You'll paste it into Readhaus.

> **Tip:** Make one book download successfully *in Bindery itself* first. If Bindery can't get a book,
> Readhaus can't either, and Bindery's own logs are the place to fix that.

---

## 4. Install Readhaus

### 4.1 Get the files
```bash
git clone https://github.com/cnewman402/readhaus.git
cd readhaus
cp .env.example .env
cp docker-compose.example.yml docker-compose.yml
```

### 4.2 Edit `.env`
Only three lines matter to start. Everything else can be filled in later from the app.

| Line | Example | Notes |
|---|---|---|
| `BINDERY_LIBRARY_HOST_PATH` | `/opt/books/bindery-library` | The folder **on the host** where Bindery stores imported books |
| `BINDERY_URL` | `http://bindery:8787` | Leave as-is if Bindery is on the same Docker network (next step) |
| `TZ` | `America/Chicago` | Your time zone |

### 4.3 Let Readhaus reach Bindery and its files
Two rules:

1. **Same network.** Readhaus must reach Bindery's web address. The example compose file puts Readhaus on a
   Docker network called `books`. Add Bindery to that same network, or set `BINDERY_URL` to an address that
   works (such as `http://192.168.1.50:8787`).
2. **Same library path.** Mount Bindery's library into Readhaus at **the same path Bindery uses inside its
   container** (usually `/books`). Readhaus asks Bindery where each book is, then opens that path itself.

```yaml
# docker-compose.yml (excerpt)
services:
  readhaus:
    volumes:
      - ./readhaus-data:/data
      - ${BINDERY_LIBRARY_HOST_PATH}:/books:ro   # same path as inside Bindery
    networks: [books]
```

### 4.4 Start it
```bash
docker compose up -d
docker compose logs -f readhaus
```
**Wait** until the log shows `Uvicorn running on http://0.0.0.0:8090`, then press **Ctrl+C** to stop
watching the log. Readhaus keeps running.

---

## 5. Create the admin account

Open `http://<server-ip>:8090` **from a computer on your home network**.

![First-run setup screen](guide/01-first-run-setup.png)

Fill in a username and a password of at least 8 characters, then press **Create admin account**.
Readhaus takes you straight to **Admin settings**.

> **Why from the home network?** Until an admin exists, anyone who can reach the page could claim it.
> Readhaus only allows the first account to be made from a private (LAN) address.
> **Setting up remotely?** Put a long random value in `SETUP_TOKEN` in `.env`, restart, and open
> `https://your-address/?setup=<that value>`. Remove `SETUP_TOKEN` afterwards.

---

## 6. Admin settings, section by section

Open the **account menu** (your initial, top right) → **Admin settings**.

The banner at the top lists anything that still needs attention. Each item links to the right section.

![Admin health banner](guide/10-admin-health-banner.png)

Every section has a **Test** button. Press **Save changes** first, then **Test**.

### 6.1 Downloads (Bindery), required
1. **Bindery address:** `http://bindery:8787` (or your Bindery URL).
2. **API key:** paste Bindery's API key.
3. **Save changes**, then **Test Bindery**. You should see *Connected to Bindery*.

![Downloads, before connecting](guide/11-admin-downloads-empty.png)

Once connected, **Where new books go** fills in by itself: the root folder, quality profile and metadata profile.
Leave them on **Automatic** unless you have more than one of each in Bindery.

![Downloads, connected](guide/12-admin-downloads-connected.png)

**E-books only** (on by default) keeps audiobooks out. Every 30 minutes Readhaus checks Bindery and quietly undoes
anything that would download audio: audiobook indexer categories (for example after a Prowlarr sync), audio-friendly
defaults, and books set to audiobook. The card shows the last check and has a **Check now** button.

| Optional | What it adds |
|---|---|
| **SABnzbd address + API key** | Readhaus also tells SABnzbd to **abort any download that contains audio files** (mp3, m4b…) before it downloads. API key: SABnzbd → Config → General |

#### Shelfmark (optional)

[Shelfmark](https://github.com/calibrain/shelfmark) is a second search engine for when Bindery picks the wrong copy or
finds none. Turned on, it adds **Find other copies** to book pages and to the bottom of search results. Readhaus doesn't
set up any sources: Shelfmark searches only what you connect in Shelfmark, such as your own Prowlarr.

1. Run Shelfmark on the same Docker network as Readhaus (see the commented example in `docker-compose.example.yml`).
   Its output folder should be the ingest folder your Calibre-Web watches. Mount that Calibre library into Readhaus at
   `/calibre-library` (read-only is fine), or the finished books won't show in My Books.
2. Set `SHELFMARK_API_KEY` on the Shelfmark container to a long random value (`openssl rand -hex 32`).
3. In **Admin settings -> Downloads**, turn on **Shelfmark**, enter `http://shelfmark:8084` and the same key, and press **Test Shelfmark**.

![Shelfmark settings](guide/18-admin-shelfmark.png)

The key has admin rights in Shelfmark. Readhaus keeps it on the server and never sends it to readers' browsers.
Keep Shelfmark itself off the public internet, and turn on sign-in there (`AUTH_METHOD`).
If you use SABnzbd with Bindery too, give Shelfmark its own category so the two don't touch each other's downloads.

### 6.2 Book info (Hardcover, Open Library), recommended
1. Press **Get a free token**. It opens hardcover.app.
2. Sign in, or make a free account, then open **Settings → Hardcover API** and copy the token.
3. Paste it into **API token**, **Save changes**, then **Test Hardcover**.

![Book info](guide/13-admin-book-info.png)

| Card | What it does |
|---|---|
| **Hardcover token** | Best book data. **Tokens expire every January 1.** Readhaus warns admins in December, so just paste a new one. |
| **NYT Best Sellers** (optional) | Only if you already have an NYT Books API key (NYT sign-ups are currently invite-only). Shows the NYT lists instead of the Apple Top 10. |
| **Backup source: Open Library** | On by default. If the Hardcover token is missing or expired, Discover, search and book pages use Open Library (no key). |
| **Apple Books** (free, no key) | **Top 10 from Apple Books** (Top Paid chart), **Apple Books covers** (publisher art), **Fill gaps from Apple Books** (rating, synopsis and genres when Hardcover has none), **Store country**, and the **Genres tab** picker: tick which of Apple's 25 genre charts appear. All on by default. |

If you skip Hardcover, the banner says Readhaus is using Open Library:

![Open Library notice](guide/40-open-library-banner.png)

### 6.3 Sign-in: choose how people sign in
Turn on any combination. Each card has its own **Test** button.

![Sign-in methods](guide/14-admin-sign-in.png)

| Method | You need | Who becomes admin |
|---|---|---|
| **Readhaus accounts** | Nothing. You add people under **Users**. | Whoever you tick as admin |
| **Emby** | Your Emby address, e.g. `http://192.168.1.20:8096` | Emby administrators |
| **Jellyfin** | Your Jellyfin address | Jellyfin administrators |
| **Plex** | Your Plex server address, e.g. `http://192.168.1.30:32400` | The server owner. Anyone you share the server with can sign in. |
| **Google** | A Google OAuth client and a list of allowed emails / `@domains` | Whoever you tick as admin |
| **Single sign-on (OIDC)** | An OIDC client from Authentik, Authelia, Keycloak, Microsoft Entra ID… | Members of the admin group you name |

> Emby and Jellyfin sign-in need **no API key**. Readhaus checks the password with your server the same way
> the Emby/Jellyfin apps do, then signs straight back out. Nothing from your media server is stored.

**Google, step by step**
1. Google Cloud Console → **APIs & Services → Credentials → Create credentials → OAuth client ID**,
   type **Web application**.
2. Under **Authorized redirect URIs**, add the address shown on the Google card.
   It is `<public address>/auth/google/callback`.
3. Copy the client ID and secret into Readhaus.
4. Fill in **Allowed** (for example `mom@gmail.com, @ourfamily.com`), **Save**, then **Test**.

**Single sign-on, step by step**
1. In your provider, create an OIDC / OAuth2 client of type **confidential** (authorization code).
2. Redirect URI: copy it from the SSO card. It is `<public address>/auth/oidc/callback`.
3. Paste the **issuer URL**, client ID and secret into Readhaus:

| Provider | Issuer URL |
|---|---|
| Authentik | `https://auth.example.com/application/o/<app-slug>/` |
| Authelia | `https://auth.example.com` |
| Keycloak | `https://sso.example.com/realms/<realm>` |
| Microsoft 365 / Entra ID | `https://login.microsoftonline.com/<tenant-id>/v2.0` |

4. Optional: limit who can sign in under **Allowed**, and name an **Admin group**. The provider must send a
   `groups` claim for the admin group to work.

> **Google, Plex and SSO need the public address.** Set it under **Sign-in → Public address**
> (for example `https://books.example.com`) before you test them. Their return addresses are built from it.

### 6.4 Email (Send to Kindle), optional

| Provider | Server | Port | Security | Password |
|---|---|---|---|---|
| Gmail | `smtp.gmail.com` | 587 | STARTTLS | An **app password** (needs 2-step verification) |
| Microsoft 365 | `smtp.office365.com` | 587 | STARTTLS | Account password (SMTP AUTH must be allowed for the mailbox) |
| Other | Your provider's SMTP server | 587 or 465 | STARTTLS or SSL | |

Fill it in, **Save changes**, type your own address under **Send a test**, and press **Send test email**.

![Email](guide/15-admin-email.png)

### 6.5 Users
Add Readhaus accounts, reset passwords, make someone an admin, or remove someone.
People who sign in with Emby, Jellyfin, Plex, Google or SSO appear here automatically after their first sign-in.
The badge shows how each person signs in.

![Users](guide/16-admin-users.png)

### 6.6 About
Shows the version, which sign-in methods are on, and the public address.

![About](guide/17-admin-about.png)

---

## 7. Put it on the internet (optional)

Readhaus is the **only** service that should be reachable from outside. Keep Bindery, Prowlarr and your
download client private.

1. **DNS:** point a name (for example `books.example.com`) at your proxy or tunnel.
2. **Reverse proxy:** forward it to `http://<readhaus-host>:8090`. Any of these work:
   Nginx Proxy Manager, Caddy, Traefik or Cloudflare Tunnel. No special settings or websockets are needed.
3. **HTTPS:** get a certificate (Let's Encrypt in your proxy, or Cloudflare).
4. Open `https://books.example.com`, sign in, and go to **Admin settings → Sign-in**. Under **Public address**, press
   **Use this address**, then **Save changes**. The green **Secure connection (HTTPS)** note confirms it worked.
   Sign-in cookies are secured automatically. There's nothing else to set.

| Proxy | Minimal config |
|---|---|
| **Caddy** | `books.example.com { reverse_proxy 192.168.1.50:8090 }` |
| **Nginx Proxy Manager** | Proxy host → scheme `http`, IP of the Readhaus host, port `8090` → SSL tab: request a certificate, **Force SSL** |
| **Cloudflare Tunnel** | Public hostname `books.example.com` → service `http://192.168.1.50:8090` |

---

## 8. Add your household

Choose one way:
- **They already use Emby / Jellyfin / Plex / Google / SSO:** turn that method on. Send them the address and
  they sign in with that account.
- **Readhaus accounts:** **Admin settings → Users → Add a user**. Give them the username and password.
  They can change the password in **Settings**.

Then send them **[Using Readhaus](USING.md)**. It covers Kindle and Kobo setup.

---

## 9. Updating, backups and moving

| Task | How |
|---|---|
| **Update** | `docker compose pull && docker compose up -d` (if you build from source: `git pull && docker compose up -d --build`) |
| **Back up** | Copy the `readhaus-data` folder (it's the `/data` volume): users, settings and the sign-in secret. The books are backed up with Bindery's library. |
| **Move servers** | Copy `readhaus-data`, `.env` and `docker-compose.yml` to the new host and start it. |
| **Reset an admin password** | Another admin can do it under **Users**. If you're the only admin, see the [FAQ](FAQ.md#i-forgot-the-only-admin-password). |
| **Uninstall** | `docker compose down`, then delete the folder. Bindery and your books are untouched. |
