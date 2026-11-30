# Dashboard design system

Source of truth: [CSS variables](../../web/src/app/globals.css), [Tailwind mappings](../../web/tailwind.config.ts) and [UI primitives](../../web/src/components/ui).

| Role | Tokens and values |
| --- | --- |
| Canvas and surfaces | `bg/surface #FFFFFF`, `surface-subtle #F5F5F5` |
| Text and borders | `text #1E2329`, `text-muted #707A8A`, `border #EAECEF` |
| Bars | `bar #181A20`, white foreground, muted `#848E9C` |
| Primary | Yellow `#FCD535` with black foreground |
| Status | `positive #0ECB81` on light green; `negative #F6465D` on light red |

- Use semantic Tailwind tokens. Base text is 16px with a system sans stack and tabular numerals; metadata uses the system monospace stack. Default, medium and large theme radii resolve to 4px.
- Reuse `Card`, `Button`, `Input`, `Badge` and `Table`. Default buttons are filled, `h-9 px-3.5`; outline and ghost are secondary, destructive uses negative colors. Inputs are `h-9 px-3`; use visible labels, the accent focus ring and the negative invalid state. Badges pair color with a written status.
- Trade is the default view, with black navigation, ticker, and panel/tab bars; its three-column market/order layout starts at 1280px and stacks on mobile. Backtest remains SYNTH-only in its own client-side tab.
- Preserve chart semantics: candle and equity charts use Lightweight Charts; the Spot chart overlays MA(7/25/99) and a lower volume histogram, and markers sit on fill times. Convert decimal strings at the chart boundary and label UTC timestamps.
