# Dashboard design system

Short form of [DESIGN.md](../../DESIGN.md), the UI authority; if the two
conflict, DESIGN.md wins.

Source of truth: [CSS variables](../../web/src/app/globals.css), [Tailwind
mappings](../../web/tailwind.config.ts), and [UI
primitives](../../web/src/components/ui).

| Role | Tokens and values |
| --- | --- |
| Canvas and surfaces | `bg/surface #FFFFFF`, `surface-subtle #F5F5F5` |
| Text and borders | `text #1E2329`, `text-muted #707A8A`, `border #EAECEF` |
| Bars | `bar #181A20`, white foreground, muted `#848E9C` |
| Accent and primary action | Yellow `#FCD535` with `#181A20` foreground |
| Status | `positive #0ECB81` on `#E6FFF5`; `negative #F6465D` on `#FFF1F2` |

- Use semantic Tailwind tokens. IBM Plex Sans is used for all labels and headings; IBM Plex Mono is used for figures, prices, quantities, and timestamps. Both families are self-hosted with `@fontsource`. Numerals are tabular in page text and form controls. Use `text-meta` (13px) for metadata and `text-figure` (32px) for headline figures. Theme radii resolve to 4px.
- Reuse `Card`, `Button`, `Input`, `Badge`, and `Table`. Panel title bars and table/tab headers are black with white text. Buy actions are green, Sell actions red, and other primary actions yellow with dark text. Inputs have visible labels, tabular numerals, accent focus rings, and negative invalid states.
- Trade is the default view. Its ticker strip sits below the black navigation; the workspace places Order Book, chart/order form, and Markets/Market Trades in three columns at 1280px and above, stacking on mobile. Open Orders, Order History, Trade History, and Holdings span the bottom. Backtest is a separate tab for SYNTH and historical public Binance Spot coin simulations.
- Preserve chart semantics: Binance Spot candles, client-side MA(7/25/99), volume histogram, and fill markers use Lightweight Charts. Use token colours and fonts; convert decimal strings only at the chart boundary and label timestamps in UTC.
- Keep explicit loading, empty, error, and pending states. The dashboard uses a 1600px maximum width and stacks panels on narrow screens. Sign-in uses a centered `max-w-md` column.
