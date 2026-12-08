# Mobile + desktop - one layout per screen width

**Status: BUILDING on the `mobile` branch (v4.307, 2026-12-08).** The user: *"when i view tradehunter in a handphone,
the layout is for desktop, user hardly can use tradehunter in a mobile phone browser. can you rewrite the whole thing
to include a layout for mobile phone view and it will auto detect mobile phone or desktop and it will adapt
accordingly."* Decided: **all pages before any deploy** (one merge), **the charts keep their drawing tools on the
phone**, and **from now on every change ships usable on desktop and mobile** (CLAUDE.md, "Mobile + desktop rule").

## 1. How a page adapts

By **screen width**, with Tailwind's breakpoints (the CDN build serves every variant): `<640px` phone, `sm` ≥640,
`md` ≥768 tablet, `lg` ≥1024 desktop. Never by user-agent: one codebase, one URL. Design for the phone first
(a single column), then add `lg:` (or `md:`) classes for the wide layout - the way `discussions.html`'s grid and
`macro.html`'s rail already do.

Checked at **375 px** (the built-in browser's "mobile" preset: iPhone width) and at desktop width before a change
ships. A page is done only when both work.

## 2. The frame (base.html) - built in phase 1

- **Header on a phone**: the logo, a ☰ button, the Nous Hermes dot, the avatar. The desktop `<nav>`, the gear,
  the theme switch and the text-size buttons are `hidden lg:flex`.
- **The drawer** (`#navDrawer`): opened by ☰, a left panel with every menu entry (a group's items listed under its
  label), My profile, Profile, the admin's three Settings entries, the theme switch and the text size, Logout.
  Closed by the backdrop, ✕, Esc, or any link. The body does not scroll behind it.
- **Dropdowns** (`<details>` panels: the Nous Hermes menu, the user menu, a page's own menus) stay anchored but are
  capped to the viewport (`max-w-[92vw]`), so nothing runs off screen.
- **Tables**: under `sm`, every `main table` not marked `th-fixed` scrolls sideways inside the page (`display:block;
  overflow-x:auto; white-space:nowrap`). A page with a deliberate narrow table marks it `th-fixed`.
- **Scroll**: `body` is `lg:h-screen lg:overflow-hidden`; below `lg` the whole page scrolls (pages that pin their
  panes to the window height do it with `lg:` only - `matp.html`, `discussions.html`, `calendar.html` set the pattern).
- Helpers: `.th-scroll-x` (a sideways-scrolling wrapper), `.th-touch` (44 px minimum touch target).

## 3. The patterns (use these; do not invent a fourth)

| Desktop shape | On a phone |
|---|---|
| Two panes side by side (list + detail, controls + chart) | **Tabs** at the top of the page (or the list first, then the detail full screen with a ← back), one pane shown at a time; `lg:` restores the two panes |
| A left rail of filters / topics | A horizontal, scrollable strip of pills above the content, or a `<select>` |
| A wide table | Scrolls sideways inside the page (the frame rule), the first column kept readable; or rows become cards when there are few columns |
| A dropdown panel wider than the screen | Capped to `92vw`, right- or left-anchored |
| A chart with a drawing rail at the left | Full width; the rail wraps into columns on a short chart (already) and its buttons stay 30 px; the legend moves clear of the rail |
| A modal / editor box | Full width with 16 px side gutters; inputs 16 px font (no zoom-in on focus) |
| A settings panel (filter pills, chart controls, a fund list) | **Hidden behind a ⚙ button**, shown as a bottom sheet: class `th-sheet` on the panel (+ `lg:contents` for its desktop place), a button with `data-th-sheet-open="<id>"`, a `th-sheet-bar` with `data-th-sheet-close` inside (v4.313, `base.html`) |
| Hover tooltips | Also on tap (`th-help` is focusable; a tap focuses) |

## 4. The pages

| Page | Desktop | Phone (what changes) | Phase |
|---|---|---|---|
| Calendar `/calendar/month` | month grid + day panel | the grid as a scrollable 7-column strip with counts, the day panel full width below; controls as a wrapped row | 2 |
| Watchlist `/matp` | runs/list aside + chart | **List | Chart** tabs; the chart full width, the rail wrapped | 2 |
| Discussions | list + chat | the list; a tap opens the chat full screen with ← back; the composer sticks to the bottom | 2 |
| Options (surface, finder) | controls pane + grid | a **Controls** sheet (button → the pane as a bottom sheet), the grid scrolling both ways, the finder table as cards | 2 |
| Macro, Industry, Company | rail + content | the rail as a pill strip; charts full width | 3 |
| Sector Rotation | two side tabs + tables | tabs stay; the performance table scrolls sideways | 3 |
| Agent, My profile, Settings cards | cards | stack (mostly already) | 3 |
| Admin, Data Ingest, Pattern Trainer, Studies, Curated, Portfolio, IV scan, Spreads, Research | mixed | stack; tables scroll; side panes as tabs | 4 |

## 5. Not in this pass

A separate mobile app or PWA manifest; offline; push notifications (the calendar alerts cover that through
Telegram / Discord); redesigning the charts' touch gestures beyond what lightweight-charts gives.
