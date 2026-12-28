# Quick start: the whole stack in one go

This starts **everything** at once, already connected: Readhaus, plus the apps that find, download and file your books.
You don't need to know Docker. Plan on **15 minutes**.

**Already run Bindery and Prowlarr?** Use the [Setup guide](SETUP.md) instead and add only Readhaus.

---

## 1. What you need

| | Needed? | Notes |
|---|---|---|
| **A computer that stays on** | Yes | 4 GB of memory and 20 GB of free disk is comfortable. Linux is best. Windows and Mac work with Docker Desktop. |
| **Docker** | Yes | Free. See step 2. |
| **A Usenet provider account** | Yes | This is what SABnzbd downloads from. You'll need its server address, username and password. |
| **An indexer account** | Yes | This is what gets searched. You'll need its API key, usually on its profile or account page. |
| **A Hardcover token** | Recommended | Free. Better covers, ratings and search. |

> Readhaus comes with **no books and no sources**. You connect accounts you already have, and you're responsible for
> only adding books you have the right to download.

---

## 2. Install Docker

| Your computer | Do this |
|---|---|
| **Windows or Mac** | Install [Docker Desktop](https://www.docker.com/products/docker-desktop/), open it, and wait until it says it's running |
| **Linux** | Run `curl -fsSL https://get.docker.com \| sudo sh` |

---

## 3. Start everything

Open a terminal (on Windows: **PowerShell**) and run these three lines. On Linux, put `sudo` in front of `docker` if you
see "permission denied".

**Linux or Mac**
```bash
mkdir readhaus && cd readhaus
curl -fsSLO https://raw.githubusercontent.com/cnewman402/readhaus/main/stack/docker-compose.yml
docker compose up -d
```

**Windows**
```powershell
mkdir readhaus; cd readhaus
curl.exe -fsSLO https://raw.githubusercontent.com/cnewman402/readhaus/main/stack/docker-compose.yml
docker compose up -d
```

The first start downloads the apps, so it can take a few minutes. **Wait** until you get your prompt back.

> **Want "Find other copies" too?** Use this as the last line instead. You can also run it later to add it.
> See [Adding Shelfmark](#6-optional-add-shelfmark).
> ```bash
> docker compose --profile shelfmark up -d
> ```

---

## 4. Get your login

**Wait about a minute**, then run:

```bash
docker compose logs --no-log-prefix helper
```

You'll see a checklist with your own password on it:

```
========================================================================
  READHAUS IS RUNNING.  Replace SERVER with this computer's address.
========================================================================
  [    ] 1. Create your account        http://SERVER:8090
  [    ] 2. Add your Usenet provider   http://SERVER:8080
  [    ] 3. Add an indexer             http://SERVER:9696
  [    ] 4. Hardcover token (optional) Readhaus > Admin settings > Book info
------------------------------------------------------------------------
  Login for 2 and 3:   user  admin   password  (yours is here)
```

**SERVER** is `localhost` if you're on the same computer. From another device, use the computer's address, such as
`192.168.1.50`.

---

## 5. Finish the checklist

### Step 1: Create your account
Open `http://SERVER:8090` and choose a username and password. This is your Readhaus admin account.

### Step 2: Add your Usenet provider
1. Open `http://SERVER:8080` and sign in with the login from the checklist. A short setup wizard opens.
2. Enter your provider's **server address**, **username** and **password**, then press **Test Server**.
3. When the test passes, continue to the end of the wizard. Leave everything else as it is.

### Step 3: Add an indexer
1. Open `http://SERVER:9696` and sign in with the same login.
2. Press **Add Indexer**, search for yours, and pick it from the list.
3. Paste your **API key**, press **Test**, then **Save**.

That's all. Within a minute, your indexer is passed to the other apps for you.

### Step 4: Add a Hardcover token (recommended)
1. Make a free account at [hardcover.app](https://hardcover.app) and copy your token from
   [hardcover.app/account/api](https://hardcover.app/account/api).
2. In Readhaus, open **Admin settings → Book info**, paste it, and press **Save changes**.

### Check that it worked
Run the command from step 4 again. Finished steps now say `[done]`. Open Readhaus, search for a book, and press
**Get book**.

**Next:** [add your household](SETUP.md#8-add-your-household), [set up Send to Kindle](SETUP.md#64-email-send-to-kindle-optional),
or [use it away from home](SETUP.md#7-put-it-on-the-internet-optional).

---

## 6. Optional: add Shelfmark

[Shelfmark](https://github.com/calibrain/shelfmark) adds a **Find other copies** button, for when the first pick is wrong or
nothing was found. It searches the indexers you already added.

```bash
docker compose --profile shelfmark up -d
```

There's nothing to set up. In a minute or two the button appears in Readhaus (refresh the page). It also starts Calibre-Web,
which files the books Shelfmark finds.

- **Use the longer command from now on.** Plain `docker compose up -d` still works, but leaves these two as they are.
- **Turn it off:** Readhaus → **Admin settings → Downloads → Shelfmark**.
- **Remove it:** `docker compose --profile shelfmark rm -sf shelfmark calibre-web`. Your books stay.

---

## What's running

| App | Address | What it does | Need to open it? |
|---|---|---|---|
| **Readhaus** | `:8090` | The website your household uses | Yes |
| **SABnzbd** | `:8080` | Downloads from your Usenet provider | Once, in step 2 |
| **Prowlarr** | `:9696` | Holds your indexers | Once, in step 3 |
| **Bindery** | `:8787` | Finds books and files them | No |
| **Shelfmark** (optional) | `:8084` | Finds other copies | No |
| **Calibre-Web** (optional) | `:8083` | Files the books Shelfmark finds | No |
| **helper** | | Connects the apps and passes new indexers along | No |

They all use the same `admin` login, except Readhaus, where you made your own.

> **Only Readhaus should ever be reachable from the internet.** Keep the other ports at home.

---

## Everyday commands

Run these in the `readhaus` folder. If you use Shelfmark, add `--profile shelfmark` after `docker compose`.

| To | Run |
|---|---|
| See your login and checklist | `docker compose logs --no-log-prefix helper` |
| Update everything | `docker compose pull`, **wait** for it to finish, then `docker compose up -d` |
| Stop | `docker compose down` |
| Start again | `docker compose up -d` |

**Your books and settings** are in the `data` folder next to `docker-compose.yml`. Books are in `data/books`, and in
`data/calibre-library` for ones Shelfmark found. To back up, stop the stack and copy the whole folder. It holds your
passwords, so keep the copy private.

---

## If something goes wrong

| Problem | Fix |
|---|---|
| **"port is already allocated"** | Another program uses that port. Make a file called `.env` next to `docker-compose.yml` with a line like `SABNZBD_PORT=8081`, then start again. The others are `READHAUS_PORT`, `PROWLARR_PORT`, `BINDERY_PORT`, `CALIBRE_PORT` and `SHELFMARK_PORT`. |
| **No checklist after 5 minutes** | Run `docker compose ps -a`. Everything should say **Up**, except `setup`, which should say **Exited (0)**. |
| **"permission denied" on Linux** | Put `sudo` in front of `docker` |
| **Books stay on "Waiting for release"** | Check that steps 2 and 3 say `[done]`, then search for the book in Prowlarr. If Prowlarr finds nothing, your indexer doesn't have it. |
| **Downloads fail in SABnzbd** | Open SABnzbd → **Config → Servers** → **Test Server** |
| **Wrong time zone** | Add a line like `TZ=America/Chicago` to `.env`, then start again |
| **You changed an app's password** | That's fine. The checklist keeps showing the original one. |

More answers are in the [FAQ](FAQ.md).
