<p align="center"><img src="assets/logo.svg" alt="Readhaus" width="420"></p>

<p align="center"><b>Your household's library, at home.</b><br>
A friendly, family-ready front end for a self-hosted book collection.</p>

---

Readhaus gives everyone in your house one simple place to **discover popular books, search, follow favorite
authors, get a book, and send it to their e-reader**. Behind the scenes it drives
[Bindery](https://github.com/vavallee/bindery), which finds and downloads books through **your own**
Prowlarr indexers and download client.

> **Readhaus ships no content and no download sources.** It is a personal library manager: you connect
> services you already run and are allowed to use. You are responsible for what you add to your library.

![Discover](docs/guide/20-discover.png)

## Documentation

| Guide | For |
|---|---|
| **[Quick start](docs/QUICKSTART.md)** | **Start here.** Everything at once with three commands, no Docker knowledge needed |
| **[Setup guide](docs/SETUP.md)** | Installing Readhaus, connecting Bindery, sign-in methods, email, going public |
| **[Using Readhaus](docs/USING.md)** | Your household: Discover, getting books, Kindle and Kobo |
| **[FAQ & troubleshooting](docs/FAQ.md)** | Answers to common questions and a quick-fixes table |

## Features

| | |
|---|---|
| **Discover** | Trending, popular new releases, all-time favorites, popular authors, and a ranked **Top 10 this week** shelf (Apple Books' Top Paid chart) - or the NYT Best Sellers lists if you have a key |
| **Genres** | Apple Books best-seller charts by genre (Mysteries, Romance, Sci-Fi & Fantasy, Children & Teens and more); admins pick which |
| **Search** | Books and authors, with covers |
| **Book pages** | Synopsis, series, pages, rating, genres, and one button to get it |
| **Follow authors** | New books by followed authors arrive automatically |
| **My Books** | Downloading / waiting / ready, sort by title, author, year, rating, popularity, filter by genre and format. Also lists books from a Calibre / Calibre-Web library when one is mounted |
| **Send to your e-reader** | Download, **Send to Kindle** (email), Kobo via its web browser |
| **Sign-in** | Local accounts, **Emby**, **Jellyfin**, **Plex**, **Google**, or any **OpenID Connect** provider (Authentik, Authelia, Keycloak, Microsoft 365...) - any combination |
| **Admin settings** | Everything configurable in the app, with connection tests and health warnings |
| **E-books only** | Keeps audiobooks out automatically: fixes Bindery settings that drift and makes SABnzbd abort audio downloads |
| **Looks good everywhere** | Desktop, tablet and phone; light and dark mode (follows your device, or pick one in the account menu) |

## Screenshots

| Discover: Top 10 this week | Book details |
|---|---|
| ![Top 10](docs/guide/21-discover-top-10.png) | ![Book details](docs/guide/23-book-details.png) |
| **My Books** | **An author's page** |
| ![My Books](docs/guide/26-my-books.png) | ![Author page](docs/guide/25-author-page.png) |
| **Dark mode** | **Search** |
| ![Dark mode](docs/guide/32-dark-discover.png) | ![Search](docs/guide/22-search.png) |
| **Admin settings: sign-in methods** | **Admin settings: book info** |
| ![Sign-in methods](docs/guide/14-admin-sign-in.png) | ![Book info](docs/guide/13-admin-book-info.png) |

| On a phone | | Sign in |
|---|---|---|
| ![Phone Discover](docs/guide/30-phone-discover.png) | ![Phone My Books](docs/guide/31-phone-my-books.png) | ![Sign in](docs/guide/02-sign-in.png) |

More in the **[Setup guide](docs/SETUP.md)** and **[Using Readhaus](docs/USING.md)**.

## Quick start: everything at once

Starts Readhaus **and** the apps behind it (Bindery, Prowlarr, SABnzbd), already connected to each other:

```bash
mkdir readhaus && cd readhaus
curl -fsSLO https://raw.githubusercontent.com/cnewman402/readhaus/main/stack/docker-compose.yml
docker compose up -d
```

**Wait about a minute**, then run `docker compose logs --no-log-prefix helper` for your login and a short checklist: create your
account, add your Usenet provider, add an indexer. **[Step-by-step guide](docs/QUICKSTART.md)**, including Windows and the optional Shelfmark.

Already run Bindery and Prowlarr? Keep reading to add only Readhaus.

## What you need

| Requirement | Why | Notes |
|---|---|---|
| **Docker** | Readhaus runs as one container | Docker Compose recommended |
| **[Bindery](https://github.com/vavallee/bindery)** | Does the searching, downloading and importing | Set Bindery's metadata source to **Hardcover**, add a root folder, and connect it to your indexers and download client |
| **Indexers** - e.g. **[Prowlarr](https://github.com/Prowlarr/Prowlarr)** | Bindery searches them | Connected inside Bindery (Bindery can sync from Prowlarr) |
| **A download client** - SABnzbd, NZBGet or qBittorrent | Bindery sends downloads to it | Connected inside Bindery |
| **Hardcover API token** *(recommended)* | Best data for Discover, search and book details | Free: **https://hardcover.app/account/api** - tokens **expire every January 1**. Without it, Readhaus falls back to **Open Library** (no key) |
| *Optional:* **NYT Books API key** | Swaps "Top 10" for the NYT Best Sellers lists | NYT now only accepts invited sign-ups - skip it unless you already have a key |
| *Optional:* **Emby / Jellyfin / Plex** | Let people sign in with their media-server accounts | |
| *Optional:* **OpenID Connect provider** | Single sign-on | Authentik, Authelia, Keycloak, Microsoft Entra ID, Pocket ID... |
| *Optional:* **Google Cloud OAuth client** | "Continue with Google" | See [Google sign-in](#google-sign-in) |
| *Optional:* **SMTP email account** | Send to Kindle | Microsoft 365, Gmail (app password), or any SMTP server |
| *Recommended:* **HTTPS reverse proxy** | People type passwords into Readhaus | nginx Proxy Manager, Caddy, Traefik, Cloudflare Tunnel... |

Calibre / Calibre-Web are **not** required.

## Add Readhaus to apps you already run

The short version. The **[Setup guide](docs/SETUP.md)** has every step with screenshots.

1. **Get the files**
   ```bash
   git clone https://github.com/cnewman402/readhaus.git && cd readhaus
   cp .env.example .env
   cp docker-compose.example.yml docker-compose.yml
   ```
2. **Edit `.env`** - at minimum `BINDERY_LIBRARY_HOST_PATH`, `BINDERY_API_KEY` and `HARDCOVER_TOKEN`.
   (You can also leave them blank and fill them in from the app.)
3. **Make sure Readhaus can reach Bindery.** Put both containers on the same Docker network (the example
   uses a network called `books`), or set `BINDERY_URL` to Bindery's address.
4. **Start it**
   ```bash
   docker compose up -d
   ```
5. **Open `http://<server>:8090`** - the first screen asks you to **create the admin account**.
6. Open **account menu -> Admin settings**, press **Test** on each section, then add your family
   under **Users** (or turn on Emby / Google sign-in).

## Configuration

Every setting can be set in `.env` **or** in **Admin settings** (values saved in the app win).

| Setting | `.env` | Default | |
|---|---|---|---|
| Public address | `PUBLIC_URL` | *(auto)* | Needed for Google sign-in behind a proxy |
| Secure cookies | `COOKIE_SECURE` | `auto` | Automatic: sign-in cookies are marked secure whenever Readhaus is opened over HTTPS. Set `true` to force it. |
| Bindery address | `BINDERY_URL` | `http://bindery:8787` | |
| Bindery API key | `BINDERY_API_KEY` | | Bindery -> Settings -> General -> Security |
| Bindery folder / profiles | `BINDERY_ROOT_FOLDER_ID`, `BINDERY_QUALITY_PROFILE_ID`, `BINDERY_METADATA_PROFILE_ID` | *(detected)* | Leave blank to detect automatically |
| E-books only | `EBOOK_ONLY` | `true` | Every 30 min, keeps Bindery from downloading audiobooks (indexer categories, defaults, reject words, per-book type) |
| SABnzbd (optional) | `SABNZBD_URL`, `SABNZBD_API_KEY` | | With E-books only on, SABnzbd aborts any download that contains audio files |
| Shelfmark (optional) | `SHELFMARK_ENABLED`, `SHELFMARK_URL`, `SHELFMARK_API_KEY` | `false` | Adds **Find other copies** to search and book pages, using the sources you set up in [Shelfmark](https://github.com/calibrain/shelfmark) |
| Apple Books | `APPLE_CHARTS`, `APPLE_COVERS`, `APPLE_DETAILS`, `APPLE_COUNTRY`, `APPLE_GENRES` | `true`, `true`, `true`, `us`, 8 genres | Top 10 from Apple Books' Top Paid chart, publisher covers, and ratings/synopses when Hardcover has none. Free, no key |
| Hardcover token | `HARDCOVER_TOKEN` | | https://hardcover.app/account/api |
| Open Library fallback | `METADATA_FALLBACK` | `true` | Used when there's no Hardcover token or it expired |
| NYT Best Sellers | `NYT_API_KEY` | | https://developer.nytimes.com/get-started |
| Local accounts | `AUTH_LOCAL` | `true` | |
| Emby sign-in | `AUTH_EMBY`, `EMBY_URL` | `false` | Emby admins become Readhaus admins |
| Jellyfin sign-in | `AUTH_JELLYFIN`, `JELLYFIN_URL` | `false` | Jellyfin admins become Readhaus admins |
| Plex sign-in | `AUTH_PLEX`, `PLEX_SERVER_URL`, `PLEX_ALLOWED` | `false` | People who can see your Plex server may sign in; the owner becomes admin |
| Single sign-on (OIDC) | `AUTH_OIDC`, `OIDC_NAME`, `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_SCOPES`, `OIDC_ALLOWED`, `OIDC_ADMIN_GROUP` | `false` | Redirect URI: `<PUBLIC_URL>/auth/oidc/callback` |
| Google sign-in | `AUTH_GOOGLE`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_ALLOWED` | `false` | Only listed emails / `@domains` can sign in |
| Email | `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_SENDER` | | Enables Send to Kindle |
| Calibre library (optional) | `CALIBRE_LIBRARY_DIR` | `/calibre-library` | Folder of a Calibre / Calibre-Web library mounted into Readhaus (read-only is fine). Its books appear in My Books next to Bindery's, and Download and Send to Kindle work for them. Books Bindery already has are shown once |

Data (users, settings) lives in the `/data` volume. Back it up.

### Hardcover token
1. Sign in at **https://hardcover.app** (free account).
2. Open **https://hardcover.app/account/api** and copy the token.
3. Paste it in **Admin settings -> Book info** (or `HARDCOVER_TOKEN`) and press **Test**.

Tokens expire every **January 1**. Readhaus warns admins in December - just paste a new one.

### Emby / Jellyfin
Turn it on and enter the server address (e.g. `http://192.168.1.20:8096`). Readhaus checks each password
with your server the same way its own apps do, then signs straight back out - no API key, nothing stored.

### Plex
Turn it on and enter your Plex server address (e.g. `http://192.168.1.30:32400`). People sign in through
plex.tv; anyone your server is shared with can get in, and the server owner becomes an admin.
Use `PLEX_ALLOWED` to add extra Plex usernames/emails.

### Single sign-on (OpenID Connect)
Create an OAuth/OIDC client ("confidential", authorization code) in your provider with redirect URI
`<PUBLIC_URL>/auth/oidc/callback`, then fill in the issuer URL, client ID and secret.

| Provider | Issuer URL |
|---|---|
| Authentik | `https://auth.example.com/application/o/<app-slug>/` |
| Authelia | `https://auth.example.com` |
| Keycloak | `https://sso.example.com/realms/<realm>` |
| Microsoft 365 / Entra ID | `https://login.microsoftonline.com/<tenant-id>/v2.0` |

Optional: `OIDC_ALLOWED` limits who can sign in; members of `OIDC_ADMIN_GROUP` (from the `groups` claim) become admins.

### Top 10 / NYT Best Sellers
Discover opens with **Top 10 this week**: the 10 most-read books this week on Hardcover (or Open Library), shown with big #1-#10 numbers.
If you already have an NYT Books API key, paste it in **Admin settings -> Book info** to show the weekly NYT
Fiction and Nonfiction lists instead. (NYT developer sign-ups are currently invite-only.)

### Open Library (no key)
If the Hardcover token is missing or expires, Discover, search and book details automatically use
[Open Library](https://openlibrary.org). It has less data on brand-new books, so a Hardcover token is still recommended.

### Google sign-in
1. In **Google Cloud Console -> APIs & Services -> Credentials**, create an **OAuth client ID** of type
   **Web application**.
2. Add the **Authorized redirect URI** shown in **Admin settings -> Sign-in**
   (it is `<PUBLIC_URL>/auth/google/callback`).
3. Paste the client ID and secret, list who may sign in (`mom@gmail.com,@ourfamily.com`), turn Google on.

### Send to Kindle
1. Fill in the **Email** section (Microsoft 365: `smtp.office365.com`, 587, STARTTLS; Gmail:
   `smtp.gmail.com`, 587, STARTTLS with an **app password**) and send a test.
2. Each reader adds their `@kindle.com` address in **Settings**, and adds your sender address to Amazon's
   **Approved Personal Document E-mail List** (Amazon -> Manage Your Content and Devices -> Preferences ->
   Personal Document Settings).

### Kobo
Open the Kobo's web browser (More -> Beta features -> Web browser), sign in to Readhaus, and tap
**Download** on any ready book.

## Updating
```bash
docker compose pull
```
**Wait** for it to finish, then:
```bash
docker compose up -d
```

## Security notes
- Put Readhaus behind **HTTPS** before exposing it to the internet. Sign-in cookies are secured automatically over HTTPS; **Admin settings → Sign-in** shows whether your connection is secure.
- Passwords for local accounts are stored hashed (PBKDF2). Sign-in is rate-limited.
- Keep Bindery, Prowlarr and your download client **off the public internet** - only Readhaus needs to be reachable.

## Building from source
```bash
docker build -t readhaus ./app
```
Every change to `app/` on `main` is built and published to `ghcr.io/cnewman402/readhaus` by GitHub Actions.

## Credits
- [Bindery](https://github.com/vavallee/bindery) - book automation engine (MIT)
- [Hardcover](https://hardcover.app), [Open Library](https://openlibrary.org) and the [NYT Books API](https://developer.nytimes.com) - book information
- Not affiliated with Bindery, Hardcover, Open Library, The New York Times, Emby, Jellyfin, Plex, Google, Microsoft, Amazon or Kobo.

## License
[MIT](LICENSE) - free to use, change and share.
