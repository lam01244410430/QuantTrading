# QuantTrading — System UI Prompt (DESIGN.md)

> **Version:** 1.1.0 — 2026-11-30
> **Scope:** the QuantTrading SaaS has exactly **one dashboard**. This file is the single source of truth for its interface. It is both a system prompt for AI coding agents and a handover document for a human developer.
> **Source of truth in code:** `web/src/app/globals.css` (CSS variables), `web/tailwind.config.ts` (Tailwind mappings), `web/src/components/ui/` (primitives). `docs/ui-ux/design-system.md` in the repo is the short form of this document; this file is the complete form.
> **Rule:** read this file before touching any UI. Do not rediscover taste every session. If a decision is not in this file, it is not decided — ask, do not invent.

---

## 1. Product and scope

**What this is.** QuantTrading is a quantitative trading SaaS. Its entire interface is one authenticated dashboard plus a sign-in page. There are no marketing pages, no second dashboard, no settings app. Every UI decision serves one purpose: let a trader read positions, signals, runs and equity at a glance and act without ambiguity.

**Dashboard anatomy (the only page that matters).** In order:
1. Header — product identity, current account/context, sign-out. One row, hairline rule below.
2. Equity / Net PnL summary — the single most important figure, set large in tabular numerals, with a display-only toggle between equity and Net PnL.
3. Charts — candle chart and equity chart (TradingView Lightweight Charts). Markers sit on fill times.
4. Runs / signals / positions — tables with explicit empty, pending and error states.
5. Footer — attribution link for Lightweight Charts (required by its licence).

**What it is not.** Not a landing page, not a marketing site, not a multi-product shell. Do not add a hero, feature cards, testimonials, pricing, or a second dashboard. If a new surface is ever needed, it is added as a **section inside the single dashboard** first; a new page requires an explicit decision recorded in the changelog (§12).

---

## 2. Design direction (stated direction)

**Anchor: editorial trading terminal.** Warm paper, navy ink, hairline rules, tabular numerals as composition. The numbers are the design — there is no decorative layer on top of them.

**Why this pairing over the safe one.** The safe pairing for a trading tool is a dark terminal with neon green/red, or a generic white SaaS page with Inter and purple accents. Both are defaults the model reaches for. Warm paper (`#f8f7f4`) with navy ink (`#1c3d5a`) and a serif heading is unexpected for a trading terminal, yet it reads as a ledger: calm, precise, trustworthy. It is also already live and deployed — this document locks it in rather than redesigning it.

**Differentiator (one memorable move, visible in the output).** Numerals are composition elements. The equity figure, PnL values and timestamps are set in tabular mono numerals at large sizes with hairline rules — the page reads like a printed ledger, not a card grid. No glow, no gradient, no illustration competes with the figures.

**Breaks if:** purple gradients, dark terminal theme, neon signal colors, centered hero typography, bento grids, or rounded-xl cards appear.

---

## 3. Anti-slop rules (from research, non-negotiable)

AI models converge on the highest-probability design patterns in their training data. These rules exist to stop that convergence. They apply to every screen, including ones generated from scratch.

### 3.1 Banned — never use

- **Fonts:** Inter, Roboto, Arial, Geist, Space Grotesk, system-ui as a display face.
- **Colour:** purple gradients (on white or black), rainbow/neon palettes, generic pastels, radial orbs, dot grids, liquid glass, decorative coloured stripes, glow lights.
- **Layout:** three identical feature cards, bento grids, centred heroes, decorative terminal windows, three pricing tiers.
- **Decoration:** sparkle icons, emojis, animated arrows, shadows on everything, soft rounded corners throughout.
- **Content:** invented testimonials, logos, statistics, customers or claims; fake dashboards; generic stock imagery; abstract blobs; faceless product mockups.
- **Copy:** checkmark bullets as a default, em-dash-heavy sentences, the "not X — it's Y" formula, twee subcopy on serious surfaces.

### 3.2 Required instead

- One restrained accent (`#1c3d5a` navy) on warm paper; hierarchy through typography, spacing and alignment — not through decoration.
- The actual product as the main visual: real charts, real tables, real figures. If a section has no real data, show an explicit empty state — never a fabricated placeholder.
- Real assets only. No invented numbers to "make the screen look alive".
- Buttons, menus and forms that work, with keyboard focus, labelled inputs, and useful error and empty states. Skeleton loaders only where real async content needs them, without artificial delays.

### 3.3 Why

Slop is a coherence problem, not a quality problem. Forty individually fine screens that do not share tokens, radius, spacing and type are slop. One dashboard that holds the same tokens on every section is a product. This file is the coherence mechanism.

---

## 4. Design tokens (exact values — do not drift)

Tokens live in `web/src/app/globals.css` as CSS variables and are mapped in `web/tailwind.config.ts` as semantic Tailwind colors. **Change a token only by editing the variable; never hard-code a hex value in a component.** See §12 for the change procedure.

### 4.1 Colour

| Role | Token | Value | Use |
|---|---|---|---|
| Canvas | `--bg` / `bg` | `#f8f7f4` | Page background (warm off-white, never pure white) |
| Surface | `--surface` / `surface` | `#ffffff` | Cards, panels, inputs |
| Surface subtle | `--surface-subtle` / `surface-subtle` | `#f3f1ec` | Hover fills, secondary surfaces |
| Text | `--text` / `text` | `#1c1e21` | Primary text |
| Text muted | `--text-muted` / `text-muted` | `#5a626b` | Secondary text, metadata |
| Border | `--border` / `border` | `#d9d6ce` | Hairline rules, card borders |
| Border strong | `--border-strong` / `border-strong` | `#b9b4a9` | Emphasised borders, input borders |
| Accent / primary action | `--accent`, `--primary-action` | `#1c3d5a` | Primary buttons, links, focus ring |
| Accent foreground | `--accent-fg`, `--primary-action-fg` | `#ffffff` | Text on accent |
| Positive | `--positive` on `--positive-bg` | `#1f6b48` on `#edf7f1` | Gains, success — always paired with a written status |
| Negative | `--negative` on `--negative-bg` | `#a62b2b` on `#fdf1f1` | Losses, errors, destructive — always paired with a written status |
| Warning | `--warning` on `--warning-bg` | `#8a5a14` on `#fbf6eb` | Warnings — always paired with a written status |

**Rules:**
- Status colour is never the only signal. A badge pairs colour with a written status word ("Profit", "Loss", "Pending").
- No other colours. No gradients. No opacity hacks to invent new shades — if a shade is needed, add a token and document it here.
- Pure white (`#ffffff`) is a surface, never the page background.

### 4.2 Typography

| Role | Stack | Notes |
|---|---|---|
| UI / body | **IBM Plex Sans**, `-apple-system, "Segoe UI", sans-serif` | Replaces Inter (a slop fingerprint). Designed for data-dense interfaces; true tabular figures. |
| Numbers / code / timestamps | **IBM Plex Mono**, `ui-monospace, SFMono-Regular, Menlo, monospace` | All figures, prices, quantities, timestamps. Always `font-variant-numeric: tabular-nums`. |
| Headings | **Georgia**, `"Iowan Old Style", "Times New Roman", serif` | Editorial serif. Headings only — never body text. |

**Scale (base 16px):**
- Page/section heading: 20px, serif, weight 600, tight leading.
- Card title: 16px, sans, weight 600.
- Body: 16px, sans, weight 400, line-height 1.5.
- Metadata / labels: 13px, sans, weight 500, `text-muted`.
- Figure (equity / PnL): 32px, mono, tabular, weight 600.
- Table figures: 14px, mono, tabular.

The metadata and figure sizes are tokens: `--text-meta` (`13px`, Tailwind `text-meta`) and `--text-figure` (`32px`, Tailwind `text-figure`). Badges and small buttons stay at 12px.

**Rules:**
- One font per role. Do not mix Plex Sans and Plex Mono in the same line except where a label (sans) sits next to a figure (mono) — that pairing is intentional.
- Never set body text in the serif stack. Never set a heading in mono.
- Numerals are always tabular. Prices, quantities and timestamps never use proportional figures.

### 4.3 Spacing, radius, borders, shadows

- **Radius:** `4px` everywhere (`--radius`). Default, medium and large all resolve to `4px`. No pill buttons, no rounded-xl cards. The header buttons are the only exception if a prior decision says so — otherwise `4px`.
- **Spacing:** 4px base unit. Dashboard shell is `gap-6 px-6 py-6` (24px). Card padding is `p-4` or `p-6`; do not invent new paddings.
- **Borders:** 1px hairline (`--border`) is the primary structure. Use borders instead of shadows.
- **Shadows:** none by default. One subtle shadow level is permitted for a floating element (menu, dialog) only — never on cards, never on every element.
- **Grid:** dashboard max width `1440px`, centred. 12-column grid at `lg` and above; stacks to a single column below. Sign-in is a centred `max-w-md` column.

### 4.4 Motion

- Micro-interactions only: `150–200ms, ease-out` for hover, focus and state changes.
- No spring physics, no parallax, no scroll-linked animation, no entrance animation on every element.
- Charts animate only as the chart library animates them; do not add motion to data.
- Respect `prefers-reduced-motion`: disable all non-essential motion when it is set.

---

## 5. Layout — the single dashboard

```
┌──────────────────────────────────────────────────────┐
│ Header (1 row, hairline below)                       │
├──────────────────────────────────────────────────────┤
│ Equity / Net PnL — large tabular figure + toggle     │
├──────────────────────────────────────────────────────┤
│ Charts (candle + equity, Lightweight Charts)         │
├──────────────────────────────────────────────────────┤
│ Runs / signals / positions — tables                  │
├──────────────────────────────────────────────────────┤
│ Footer — Lightweight Charts attribution              │
└──────────────────────────────────────────────────────┘
```

- Shell: `max-w-[1440px] mx-auto gap-6 px-6 py-6`.
- Sections are separated by space and a hairline rule, not by nested cards inside cards. One level of card depth only.
- Every section has one clear purpose and one heading. Vary section composition by what it explains — do not default to three equal cards.
- Sign-in: centred `max-w-md` column, visible labels, accent focus ring, negative invalid state. Standard copy: "Sign in", "Remember me". No mono-caps filler subtitle, no `//` kicker.

---

## 6. Component inventory

### 6.1 Primitives — `web/src/components/ui/` (vendored, do not reinstall)

Five primitives, each **based on shadcn/ui and vendored into the repo** (MIT licence, attribution in the file header and in `web/THIRD_PARTY_NOTICES.md`). They are not installed as a package. Do not add shadcn/ui as a dependency; do not add another UI kit.

| Primitive | File | Rules |
|---|---|---|
| `Button` | `ui/button.tsx` | Default filled `h-9 px-3.5`, `bg-primary-action`. Outline and ghost are secondary. Destructive uses negative colours. `sm h-7`, `lg h-10`. Focus: visible `ring-2 ring-accent`. |
| `Card` | `ui/card.tsx` | `bg-surface`, 1px `border`, radius `4px`. One depth level only. |
| `Input` | `ui/input.tsx` | `h-9 px-3`, visible label, accent focus ring, negative invalid state. |
| `Badge` | `ui/badge.tsx` | Colour + written status word, never colour alone. |
| `Table` | `ui/table.tsx` | Mono tabular figures; sticky header where long; explicit empty state row. |

**Adding a new primitive:** copy the shadcn/ui source into `ui/`, adapt it to the tokens in §4, add the MIT attribution header (`// Based on shadcn/ui X component (MIT License: https://github.com/shadcn-ui/ui)`), and add it to `THIRD_PARTY_NOTICES.md` and to this inventory. Do not install a component library to get one component.

### 6.2 App components — `web/src/components/`

| Component | Purpose |
|---|---|
| `trading-charts.tsx` | Candle + equity charts (Lightweight Charts). See §7. |
| `login-form.tsx` | Sign-in form. Standard copy, visible labels. |
| `dashboard-client.tsx` | Dashboard client shell and section composition. |

**Adding a new app component:** one file per component, one responsibility, named by what it shows (`positions-table.tsx`, not `data-display.tsx`). Reuse the five primitives; do not create a parallel button/card/input.

### 6.3 Icons

Lucide React (`lucide-react`) only. Use an icon only when it clarifies an action. Never use unicode glyphs as icon substitutes (`▣ ◊ ✓` as decoration). Never use emoji in the interface.

---

## 7. Charts

- Library: **TradingView Lightweight Charts** (`lightweight-charts`) only. Attribution link is required in the login footer and chart header (Apache-2.0 §4(d)).
- Candle chart and equity chart only. No third chart type without a decision recorded in §12.
- Markers sit on fill times. The equity / Net PnL toggle is display-only — it changes what is shown, never the underlying data.
- Convert decimal strings to numbers at the chart boundary. Label UTC timestamps explicitly.
- Chart colours use the tokens in §4 (positive/negative for up/down candles). No chart-specific palette.

---

## 8. States — required, never fabricated

Every data surface must handle all four states. A missing state is a defect, not a polish item.

| State | Rule |
|---|---|
| **Empty** | Explicit empty message naming what is missing ("No runs yet", "No open positions"). Never a fabricated row to make the table look alive. |
| **Loading** | Skeleton loader only where real async content is loading. No artificial delays, no fake progress. |
| **Error** | Plain-language error + what the user can do next. Negative colours, written message. |
| **Pending** | Written "Pending" badge (warning token), never a spinner alone. |

**Content discipline (applies everywhere):**
- Every string on screen names real information from the product, or is authored content that knows what it is. No invented personas, telemetry, or statistics.
- Standard UI copy for standard actions: "Sign in", "Sign out", "Remember me", "Cancel", "Save". No themed replacement ("Authenticate Session", "Remember this operator").
- No filler labels. If removing a string removes no information, delete it.
- No `//`-prefixed kickers, no mono-caps subtitles nobody asked for, no twee subcopy on serious surfaces.

---

## 9. Accessibility and responsiveness

- Keyboard: every interactive element is reachable and operable by keyboard; visible focus ring (`ring-2 ring-accent`) on all focusable elements.
- Labels: every input has a visible label. Every icon button has an accessible name.
- Contrast: text on its background meets WCAG AA (4.5:1 for body text). The token pairs in §4 already satisfy this — do not introduce a pair that does not.
- Responsive: the dashboard stacks to a single column below `lg`. Tables scroll horizontally rather than breaking layout. Check mobile wrapping, overflow, contrast, links and the complete main action at 360px, 768px and 1440px.
- `prefers-reduced-motion` is respected (§4.4).

---

## 10. Agent instructions (how to use this file)

This section is for an AI coding agent (Claude Code, Cursor, Codex) or a developer picking up the dashboard.

1. **Read this file first.** Before writing any UI code, read this file and the three source-of-truth files (`globals.css`, `tailwind.config.ts`, `docs/ui-ux/design-system.md`). Do not rediscover taste.
2. **Build one representative section first** with real content, inspect it at desktop and mobile widths, then extend the design. Do not generate the whole dashboard in one pass.
3. **Use only the tokens in §4.** If a value you need is not a token, stop and add it as a token (see §12) — do not hard-code a hex value.
4. **Reuse the five primitives.** Do not create a new button/card/input. If a primitive is missing, add it per §6.1.
5. **Name what is wrong before fixing it.** When a screen looks off, name the specific problem (spacing, hierarchy, token drift, state missing) and fix that — do not re-prompt "make it premium".
6. **Report what you actually tested.** Screen widths checked, states verified (empty/loading/error/pending), contrast checked. Do not claim to have inspected a page you could not run.
7. **Never fabricate.** No invented data, testimonials, statistics or customers. Empty states stay empty.

---

## 11. Before shipping a UI change

- [ ] Tokens: every colour, font, radius and spacing value comes from §4. No hard-coded hex.
- [ ] One dashboard only: the change is a section inside the single dashboard, or a recorded decision (§12) if it adds a page.
- [ ] States: empty, loading, error and pending are all handled where data appears.
- [ ] Content: every string names real information; standard copy for standard actions; no fabrication.
- [ ] Icons: Lucide only; no unicode-glyph icons, no emoji.
- [ ] Charts: Lightweight Charts only; attribution present; UTC labels; decimal conversion at the boundary.
- [ ] Responsive: checked at 360px, 768px, 1440px. No overflow, no wrapped button text.
- [ ] Motion: restrained (§4.4); `prefers-reduced-motion` respected.
- [ ] Accessibility: keyboard operable, visible focus, labelled inputs, AA contrast.
- [ ] Banned list (§3.1): none of the banned fonts, gradients, layouts or decorations appear.

---

## 12. Handover and update rules (how this system stays maintainable)

This is a system that will be handed over and updated. These rules keep it that way.

### 12.1 File map — where things live

| Thing | Location | Rule |
|---|---|---|
| Design tokens (values) | `web/src/app/globals.css` (`:root` variables) | Only place a token value is defined. |
| Tailwind mapping | `web/tailwind.config.ts` | Maps variables to semantic names. No values here. |
| Primitives | `web/src/components/ui/` | Vendored shadcn/ui, adapted to tokens. |
| App components | `web/src/components/` | One file per component. |
| Pages | `web/src/app/` | Login + the single dashboard. |
| Design system (short form) | `docs/ui-ux/design-system.md` | Summary. Must stay consistent with this file. |
| Design system (complete form) | This file (`DESIGN.md`) | The authority. If it conflicts with the short form, this file wins. |

### 12.2 Changing a token

1. Edit the variable in `globals.css` only.
2. Update the token table in §4 of this file in the same change.
3. Update the short form (`docs/ui-ux/design-system.md`) if it lists the token.
4. Run the dashboard and visually check every section that uses the token (tokens are shared — a colour change touches the whole product).
5. Record the change in the changelog below.

Never hard-code a hex value in a component to "just fix one screen". That is how a design system dies.

### 12.3 Adding a section to the dashboard

1. Name its single purpose in one sentence. If it has two purposes, it is two sections.
2. Place it in the anatomy order in §5, or justify a different position.
3. Build it from the five primitives + Lightweight Charts. No new UI kit, no new chart library.
4. Handle all four states (§8).
5. Add it to the component inventory (§6) and the changelog below.

### 12.4 Adding a page (exceptional)

The system has one dashboard. Adding a page requires an explicit decision: record the reason, the page, and who approved it in the changelog below. Do not add a page silently.

### 12.5 Versioning

- Bump the **patch** version for a token value change or a component fix.
- Bump the **minor** version for a new section, a new primitive, or a new token.
- Bump the **major** version for a new page, a palette change, or a font change.
- Record every bump in the changelog with a date and a one-line reason.

### 12.6 Changelog

| Version | Date | Change |
|---|---|---|
| 1.0.0 | 2026-11-30 | Initial complete system prompt. Locks in the live tokens (warm paper `#f8f7f4`, navy `#1c3d5a`, radius `4px`), replaces Inter with IBM Plex Sans / IBM Plex Mono, adds anti-slop rules, component inventory, states, and handover rules. Supersedes the short `docs/ui-ux/design-system.md` as the authority. |
| 1.1.0 | 2026-11-30 | New tokens `--text-meta` (13px) and `--text-figure` (32px). Equity and Net PnL figures use the figure token; labels and metadata use the meta token. Below `sm` the header hides the contract badge and username and shows an icon-only Sign out button so it stays on one row. |

---

## Sources (research behind this document)

- Firecrawl research 2026-11-30: "Vibecode SaaS đẹp, giao diện không bị slop" — full report in `~/workspace/vibecode-saas-khong-slop.md`.
- SaaSCity, "How to Create Stunning Frontend Designs with Vibe Coding: Avoiding AI Slop in 2026".
- DesignCode, "How to Avoid AI Slop in Vibe-Coded Landing Pages".
- Substack AI Action Letter #81 (detailed anti-slop prompt + six resources).
- Anthropic `frontend-design` skill — https://github.com/anthropics/skills/blob/main/skills/frontend-design/SKILL.md
- Local `frontend-design` skill — `~/workspace/custom-skills/frontend-design/SKILL.md` (anchors, content discipline, token fidelity).
- Repo inspection 2026-11-30: `lam01244410430/QuantTrading` — `web/`, `docs/ui-ux/design-system.md`, `web/THIRD_PARTY_NOTICES.md`.
