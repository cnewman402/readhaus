# Readhaus v0.1 API — additions/changes vs /home/claude/nb/API.md
(The backend is final: /home/claude/readhaus/app/app.py. Read it if anything here is unclear.)

## Public
- GET /api/status -> {name, version, setupRequired:bool, auth:{local:bool, emby:bool, google:bool}}
  Call this on load BEFORE /api/me.
  - setupRequired=true -> show the First-run Setup screen (create the first admin).
  - Sign-in screen shows: username+password form if local or emby is true (helper text: "Use your Readhaus account" / "Use your Emby account" / "Use your Readhaus or Emby account" depending on which are on); "Continue with Google" button (link to /auth/google/login, full page navigation) if google is true.
  - After a Google redirect the URL may carry ?signin=google-cancelled | google-failed | google-not-allowed -> show a friendly error on the sign-in screen ("That Google account isn't allowed here. Ask your admin to add it.") and clean the URL.
- POST /api/setup {username, password, displayName?} -> {name}  (first run only; password >= 8 chars; logs in)
- POST /api/login {username, password} -> {name}   (429 after too many failures: show the detail text)

## Me
- GET /api/me -> {name, username, source:"local"|"emby"|"google", admin:bool, kindle, kindleReady:bool, kindleSender:"addr"}
  - Settings dialog for everyone: Kindle email (+ help: "Add <kindleSender> to Amazon's Approved Personal Document E-mail List" when kindleSender set), Kobo help, Change password (ONLY when source=="local"), Sign out.
- PUT /api/me {kindle}
- PUT /api/me/password {current, new} -> {message}

## Admin (only when me.admin) — add an "Admin settings" entry in the account menu; a full page (not a cramped dialog) with sections/tabs:
- GET /api/admin/settings -> {values:{<key>: string | {set:bool} (secret)}, googleRedirectUri, hardcoverTokenUrl, hardcoverExpires:"YYYY-MM-DD", hardcoverDaysLeft:int, version}
- PUT /api/admin/settings {<key>: value, ...} -> {message}. Booleans may be sent as true/false. For SECRET keys send "" (or omit) to keep the saved value; show secrets as password inputs with placeholder "Saved — leave blank to keep" when set:true.
- POST /api/admin/test/{bindery|hardcover|emby|smtp|google} (smtp body: {to}) -> {ok:bool, message}
- GET /api/admin/health -> {warnings:[{level:"error"|"warn"|"info", area, message}]}  Show as a banner/list at top of Admin page; also show a small dot/badge on the account avatar for admins when any level=error|warn exists.
- GET /api/admin/bindery/options -> {rootFolders:[{id,name}], qualityProfiles:[{id,name}], metadataProfiles:[{id,name}], detected:{root_folder_id, quality_profile_id, metadata_profile_id}}
- Users: GET /api/admin/users -> [{id, username, display_name, source, email, is_admin, created_at}]
         POST /api/admin/users {username, password, displayName?, admin?} ; PUT /api/admin/users/{id} {admin?, password?} ; DELETE /api/admin/users/{id}

### Setting keys (group them like this)
1. Sign-in: auth.local (bool), auth.emby (bool), emby.url, auth.google (bool), google.client_id, google.client_secret (secret), google.allowed ("emails and/or @domain.com, comma separated"), app.public_url ("https://books.example.com" — needed for Google; show googleRedirectUri read-only with a Copy button and the instruction "Add this as an Authorized redirect URI in Google Cloud Console → APIs & Services → Credentials → OAuth client (Web application)"). Test buttons: Emby, Google.
2. Book info (Hardcover): hardcover.token (secret). Show a clear link button "Get a free token" -> hardcoverTokenUrl (opens new tab) + 3-step help ("Sign in at hardcover.app → Settings → Hardcover API → copy the token and paste it here"). Show "Tokens expire every January 1 — next: <hardcoverExpires> (<days> days)". Test button.
3. Downloads (Bindery): bindery.url, bindery.api_key (secret; help: "Bindery → Settings → General → Security → API key"), then dropdowns Root folder / Quality profile / Metadata profile populated from /api/admin/bindery/options with an "Automatic (<detected name>)" option meaning empty string. Test button. Note text: "Bindery does the searching and downloading using your own Prowlarr indexers and download client."
4. Email (Send to Kindle): smtp.host, smtp.port, smtp.security (select starttls|ssl|none), smtp.user, smtp.password (secret), smtp.sender. Help: "Microsoft 365: smtp.office365.com, 587, STARTTLS. Gmail: smtp.gmail.com, 587, STARTTLS with an app password." Test: input for address + "Send test email".
5. Users: table (name, username, sign-in type badge local/emby/google, admin toggle, reset password for local, remove), "Add user" form. Can't remove yourself.
6. About: version, link text "Readhaus ships no content or download sources — you connect your own."

## Library items now include (for My Books sorting/filtering)
Book in /api/library: {..., foreignId, sortTitle, authorSort, year, rating:number|null, ratings:int, added:"ISO date", genres:[str], format:"EPUB"|"PDF"|...}
My Books needs a toolbar:
- Sort: Recently added (default), Title A–Z, Title Z–A, Author A–Z, Year (newest), Year (oldest), Rating (highest), Most popular (ratings count).
- Filter by Genre (select built from all genres present, "All genres" default), by Status (All / Ready / Downloading / Waiting), by Format (All / EPUB / PDF / ... from data), and a quick "Filter my books" text box (title/author contains).
- When sorted by author, show group headers per author; otherwise keep the current Downloading / Waiting / Ready sections only when sort = Recently added and no filters; else one grid with count "N books".
- Remember the chosen sort/filters in localStorage (wrap in try/catch).
- Grid/list view toggle is a nice extra (list view: small cover, title, author, year, rating, genre, format, action).
