# QuantTrading — System UI Prompt

> **Version:** 1.2.0 — 2026-11-30
> **Scope:** The authenticated dashboard and sign-in page. This file is the UI authority and handover document for humans and coding agents.
> **Sources of truth:** `web/src/app/globals.css` (tokens), `web/tailwind.config.ts` (Tailwind mappings), and `web/src/components/ui/` (primitives). `docs/ui-ux/design-system.md` is the short form.
> **Rule:** Read this file before changing the UI. Do not invent a competing visual direction.

---

## 1. Product and scope

QuantTrading provides a SYNTH CLI and dashboard backtests on public Binance Spot candles, plus a manual paper-trading terminal. Trade orders in the interface use virtual balances only. The backend has opt-in Binance Spot testnet endpoints with no UI yet; the interface must not imply that it places real-money orders, and any future testnet UI must be labelled as testnet.

The dashboard is one authenticated application with two client-side views: **Trade** and **Backtest**. The backtest view supports SYNTH and historical coin simulations.

---

## 2. Design direction

**Binance Spot-style trading terminal: white panels, black `#181A20` bars and nav, single yellow `#FCD535` accent, `#0ECB81` up / `#F6465D` down, IBM Plex Sans/Mono with tabular numerals.**

White is the workspace canvas. Black bars establish navigation, panel titles, table headers, and order tabs. Yellow identifies the active tab and other primary actions. Binance green and red communicate direction and Buy/Sell actions; they are specified semantic colours, not a request for glow or a dark theme.

---

## 3. Visual rules

- Use the palette and semantic tokens in §4. Do not substitute another brand palette.
- Black navigation and panel bars are required. Do not turn the full page into a dark theme.
- Use the exact green/red tokens for price direction and Buy/Sell actions. Do not add neon glow, gradients, or other decorative treatments.
- Keep figures readable and aligned with tabular numerals. Let market data, charts, and tables carry the visual hierarchy.
- Use restrained borders and 4px radii. Avoid ornamental card grids, decorative stripes, and shadows on every surface.
- Use IBM Plex Sans for headings and interface text, IBM Plex Mono for prices and numerical data. Do not use serif headings.
- Never fabricate market data, account values, or order status. Keep loading, empty, pending, and error states explicit.

---

## 4. Tokens

Tokens live in `web/src/app/globals.css` and are mapped in `web/tailwind.config.ts`. Components use semantic Tailwind classes or CSS variables; do not hard-code alternate palette values.

| Role | Token | Value | Use |
|---|---|---|---|
| Canvas | `--bg` / `bg` | `#FFFFFF` | Page background |
| Panel | `--surface` / `surface` | `#FFFFFF` | Cards, panels, inputs |
| Subtle surface | `--surface-subtle` / `surface-subtle` | `#F5F5F5` | Secondary rows and hover fills |
| Text | `--text` / `text` | `#1E2329` | Primary text |
| Muted text | `--text-muted` / `text-muted` | `#707A8A` | Labels and secondary text |
| Border | `--border` / `border` | `#EAECEF` | Panel and row separators |
| Strong border | `--border-strong` / `border-strong` | `#D5D9DE` | Chart axes and focus details |
| Bar | `--bar` | `#181A20` | Navigation, panel bars, table headers |
| Bar foreground | `--bar-fg` | `#FFFFFF` | Text on black bars |
| Bar muted | `--bar-muted` | `#848E9C` | Secondary text on black bars |
| Accent | `--accent` / `accent` | `#FCD535` | Active state and primary action |
| Accent foreground | `--accent-fg` | `#181A20` | Text on yellow |
| Primary action | `--primary-action` | `#FCD535` | Non-Buy/Sell primary buttons |
| Positive | `--positive` / `positive` | `#0ECB81` | Up prices, Buy action |
| Positive background | `--positive-bg` | `#E6FFF5` | Positive status surface |
| Negative | `--negative` / `negative` | `#F6465D` | Down prices, Sell action |
| Negative background | `--negative-bg` | `#FFF1F2` | Negative status surface |
| Warning | `--warning` / `warning` | `#8A5A14` | Warning status |
| Warning background | `--warning-bg` | `#FBF6EB` | Warning status surface |
| Radius | `--radius` | `4px` | All standard primitives |
| Metadata size | `--text-meta` / `text-meta` | `13px` | Metadata and compact labels |
| Figure size | `--text-figure` / `text-figure` | `32px` | Headline numeric figures |

### Typography and numerals

- IBM Plex Sans and IBM Plex Mono are self-hosted through `@fontsource` and imported by `web/src/app/layout.tsx`.
- Use `font-sans` for all headings and interface copy; use `font-mono` for prices, quantities, timestamps, and aligned figures.
- Numerals are tabular throughout, including `input`, `select`, `textarea`, and `button` controls.
- Use the `text-meta` and `text-figure` utilities for their defined roles. The Tailwind merge extension in `web/src/lib/utils.ts` preserves these custom size utilities.

---

## 5. Dashboard anatomy

The Trade view is the default. Its order is:

1. **Navigation:** QuantTrading identity, Trade and Backtest tabs, paper-trading badge, user, and sign-out.
2. **Ticker strip:** selected symbol, last price and 24h change, high/low, and base/quote volume.
3. **Three-column workspace** at 1280px and wider:
   - Left: Order Book.
   - Center: chart, then the order form.
   - Right: Markets, then Market Trades.
4. **Orders panel:** full-width Open Orders, Order History, Trade History, and Holdings tabs.

At narrow widths, stack the ticker, panels, order form, and orders panel without horizontal page overflow. Markets is the pair selector. Backtest content lives under the Backtest tab and supports SYNTH or an allowlisted public Binance Spot pair.

---

## 6. Components and interaction

- Reuse the primitives in `web/src/components/ui/`: `Button`, `Card`, `Input`, `Badge`, and `Table`. Do not add a second component library.
- Panel title bars and the bottom orders tab/table header use the black bar tokens. Panel bodies remain white.
- Buy buttons are green; Sell buttons are red. Other primary actions use yellow with dark text. Secondary actions use outline or ghost styles.
- Inputs have visible labels, keyboard focus indicators, and a negative invalid state. Numeric controls retain tabular numerals.
- Pair selection updates the Trade ticker, chart, order book, and trades. Clear stale candles when the selected symbol changes.
- Keep order feedback distinct from market refresh errors. Show actionable error and empty states without echoing untrusted input.
- Market list change values use the signed 24h percentage formatter; do not hide the change behind a selection control.

---

## 7. Charts

- Use Lightweight Charts only. Keep its required TradingView attribution.
- The Trade chart supports Binance intervals `1m`, `15m`, `1h`, `4h`, `1D`, and `1W`; active interval controls use the yellow accent.
- Trade candles are white-background green/red candles. Show client-side MA(7), MA(25), and MA(99), plus a volume histogram on its own lower price scale.
- Use semantic tokens for chart text, axes, crosshair, and directional series. Refit visible content when the chart container resizes.
- Mark filled paper orders at fill times. Keep backtest markers anchored to actual execution times.
- Convert decimal strings to numbers only at the chart boundary. Use UTC timestamps where timestamps are displayed.

---

## 8. Accessibility, responsiveness, and data states

- Every control is keyboard operable with visible focus styling; every input has a visible label.
- Keep text/background contrast accessible and do not rely on colour alone for status.
- Check responsive layouts at 390px, 768px, and 1440px. Table regions may scroll internally; the page itself should not overflow horizontally.
- Respect `prefers-reduced-motion`.
- Every asynchronous surface handles loading, empty, error, and pending states. Never add fabricated rows or artificial loading delays.

---

## 9. Handover and update rules

- Read this file, `docs/ui-ux/design-system.md`, the CSS variables, Tailwind mappings, and relevant UI primitives before a UI change.
- Update this file and the short-form design system together whenever the palette, typography, layout anatomy, or interaction rules change.
- Verify the states and screen sizes that the change affects. Report only checks actually performed.

### Changelog

| Version | Date | Change |
|---|---|---|
| 1.0.0 | 2026-11-30 | Added the complete UI system prompt and implementation handover rules. |
| 1.1.0 | 2026-11-30 | Added semantic `text-meta` and `text-figure` typography tokens and responsive-header guidance. |
| 1.2.0 | 2026-11-30 | Updated the UI authority at the owner's explicit request for a Binance Spot-style terminal: white panels, black bars, yellow accent, Binance up/down colours, and Trade/Backtest anatomy. |
