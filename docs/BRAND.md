# Brand guide: Readhaus

Assets in this folder: `logo.svg`, `logo-dark.svg`, `mark.svg`, and PNG renders of each.

## 1. Name candidates

Rules: short, easy to type as a repo or image slug, no "-arr" suffix, nothing that suggests piracy or "free books".

| Name | Slug | Why it works | Conflict check (web search, 2026-12-11) |
|---|---|---|---|
| **Readhaus** | `readhaus` | "Reading house"; short, with some character, and fits the household angle | **Clear.** An exact search found only German book blogs and other "read*" apps. A Docker Hub search found no `readhaus` image. |
| Hearthshelf | `hearthshelf` | Home (hearth) + books (shelf); warm | **Clear.** Only fireplace shelves came up. Docker Hub has unrelated `*/hearth` images. |
| Kinshelf | `kinshelf` | "Shelf for your kin" | **Clear (light check).** Searched together with Tomehold; no match. |
| Tomehold | `tomehold` | "Household of tomes" | **Clear (light check).** Same combined search; no match. |
| Shelfwise | `shelfwise` | Smart shelf | **Conflict.** iOS app "Shelfwise", plus several GitHub repos named ShelfWise. |
| Lectern | `lectern` | Classic reading stand | **Conflict.** "Lectern: EPUB & PDF Reader" Android app; a "Lectern" product on Product Hunt. |
| Quire | `quire` | A gathering of book pages | **Conflict.** Getty's Quire publishing framework, quire.io, and the `vitofico/quire` ebook app. |
| Shelfmark | `shelfmark` | Library term for a book's location | **Major conflict.** `calibrain/shelfmark` is a self-hosted book downloader in this same tool family. |

Not verified: trademarks (USPTO/EUIPO), domain availability, or the exact GitHub org and Docker Hub namespace. These checks were web searches, not registry lookups. Claim `github.com/readhaus`, `hub.docker.com/u/readhaus` and `ghcr.io/readhaus` before you announce the name.

## 2. Recommendation

| | |
|---|---|
| **Name** | **Readhaus** (written "Readhaus" in text; the logo uses lowercase "readhaus") |
| **Tagline** | *Your household's library, at home.* (5 words) |
| **Alternates** | Hearthshelf, Kinshelf |
| **Image / repo** | `cnewman402/readhaus`, `ghcr.io/cnewman402/readhaus` |
| **Why** | Short (8 letters) and easy to say. Suggests "home" and "reading" with no piracy overtones. Distinct from the -arr tools it runs. |

## 3. Voice & tone

- **Warm, not cute.** Talk like a helpful librarian at home: "Your book is ready", not "Yay! Download complete!!"
- **Plain and confident.** Short sentences and real verbs (Follow, Send to Kindle, Download). Keep the plumbing (Prowlarr, SABnzbd) out of reader-facing text; name it only in admin screens and docs.
- **Respectful of ownership.** Describe the app as a way to organize and deliver *your household's* library. Never say "free books" or "get any book".

## 4. Color palette

Contrast ratios use the WCAG 2.x luminance formula. AA means 4.5:1 or more for normal text, and 3:1 for non-text UI parts.

```css
:root {
  --rh-primary:      #2456A6; /* buttons, links. White on it 7.10; on background 6.67; on surface 7.10 */
  --rh-primary-dark: #183D78; /* hover/pressed. White on it 10.62 */
  --rh-accent:       #3B7DD8; /* decorative only: focus rings, icons, charts. 3.86 on background (non-text 3:1 OK).
                                 NOT for text: white on it is 4.11, which fails */
  --rh-surface:      #FFFFFF; /* cards, dialogs */
  --rh-background:   #F5F8FC; /* page background */
  --rh-ink:          #0F1B2D; /* body text. 16.23 on background, 17.28 on surface */
  --rh-muted:        #55657A; /* secondary text. 5.59 on background, 5.95 on surface */
  --rh-line:         #DCE4EE; /* borders only, never text (1.20) */
  --rh-success:      #2E7034; /* "Sent to Kindle". 5.66 on background */
  --rh-warning:      #9A5800; /* "Searching / waiting". 5.23 on background */
  --rh-glow:         #8EC1FF; /* logo highlight book only; not for text */
}
@media (prefers-color-scheme: dark) {
  :root {
    --rh-background: #0E1726; --rh-surface: #16223A;
    --rh-ink:     #E8EEF7; /* 15.40 on background, 13.60 on surface */
    --rh-muted:   #A3B1C6; /* 8.26 on background, 7.30 on surface */
    --rh-primary: #7AA7F0; /* links: 7.37 on background, 6.51 on surface. Buttons use background-color text on it (7.37) */
    --rh-accent:  #5090E6; /* changed from #3B7DD8, which failed as link text on dark (4.37 / 3.86). Now 5.54 / 4.89 */
    --rh-line:    #24324D; /* borders only (1.40) */
  }
}
```

## 5. Typography (free fonts only)

| Role | Font | CSS stack |
|---|---|---|
| Headings, book titles, wordmark | Lora 600 (OFL, Google Fonts) | `font-family: "Lora", "Iowan Old Style", "Palatino Linotype", Georgia, serif;` |
| UI and body | Inter 400/500/600 (OFL) | `font-family: "Inter", system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;` |
| Code, paths, logs | system mono | `font-family: ui-monospace, "SF Mono", "Cascadia Code", Consolas, "DejaVu Sans Mono", monospace;` |

Self-host the font files (WOFF2) in the container. Do not load them from a Google CDN, because homelab users often run offline or behind strict privacy settings.

## 6. Logo

| File | Use |
|---|---|
| `mark.svg` (64x64) | Favicon, app icon, Docker/Unraid icon. Blue tile (primary), white roof over three books on a shelf; the tall middle book is the glow color. Checked at 32 px and 16 px. |
| `logo.svg` | Horizontal lockup. Lora wordmark: "read" in ink, "haus" in primary. Switches to dark-mode colors (#E8EEF7 / #7AA7F0) when the browser prefers a dark color scheme. |
| `logo-dark.svg` | Fixed dark-background version, for READMEs and PNG export, where media queries do not apply. |

Rules:
- Wordmark text is converted to outlines, so no font is needed to display it.
- Keep clear space of half the mark's height on every side.
- Minimum sizes: 16 px for the mark, 120 px wide for the lockup.
- Do not recolor the tile or stretch the logo.
