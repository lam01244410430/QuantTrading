# Dashboard design system

Source of truth: [CSS variables](../../web/src/app/globals.css), [Tailwind mappings](../../web/tailwind.config.ts) and [UI primitives](../../web/src/components/ui).

| Role | Tokens and values |
| --- | --- |
| Canvas and surfaces | `bg #f8f7f4`, `surface #ffffff`, `surface-subtle #f3f1ec` |
| Text and borders | `text #1c1e21`, `text-muted #5a626b`, `border #d9d6ce`, `border-strong #b9b4a9` |
| Primary | `accent` and `primary-action #1c3d5a`, foreground `#ffffff` |
| Status | `positive #1f6b48` on `#edf7f1`; `negative #a62b2b` on `#fdf1f1`; `warning #8a5a14` on `#fbf6eb` |

- Use semantic Tailwind tokens. Base text is 16px with an Inter-first system sans stack and tabular numerals; the serif heading stack starts with Georgia, and metadata uses the system monospace stack. Default, medium and large theme radii resolve to 4px.
- Reuse `Card`, `Button`, `Input`, `Badge` and `Table`. Default buttons are filled, `h-9 px-3.5`; outline and ghost are secondary, destructive uses negative colors. Inputs are `h-9 px-3`; use visible labels, the accent focus ring and the negative invalid state. Badges pair color with a written status.
- The dashboard uses a 1440px maximum width and `gap-6 px-6 py-6`; it stacks on narrow screens and uses a 12-column grid at `lg`. Sign-in uses a centered `max-w-md` column. Keep explicit empty, pending and error states.
- Preserve chart semantics: candle and equity charts use Lightweight Charts; markers sit on fill times, and the equity/Net PnL toggle is display-only. Convert decimal strings at the chart boundary and label UTC timestamps.
