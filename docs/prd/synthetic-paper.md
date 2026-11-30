# Synthetic paper replay

**Goal:** Exercise durable simulated execution without contacting an external feed or placing real orders. Operators run stages on demand; there is no replay scheduler or UI.

| Stage | Expected result |
| --- | --- |
| `replay` | Replay the fixture-derived 15-minute series. Backfill gaps from that source only and write each closed bar and its unique outbox event transactionally. |
| `relay` | Publish eligible outbox events to `qt:synthetic:candles`; retry unprocessed, non-quarantined events after the default 120-second acknowledgement timeout. |
| `strategy` | Reclaim pending entries idle for at least 30 seconds. Commit deduplication and any one-unit BUY (0→1) or SELL (1→0) before acknowledgement. Quarantine invalid events after the default three deliveries; later events can still proceed. |
| `execute` | Fill once at the next consecutive replayed closed bar's open. Leave the order unfilled if that bar is missing. Persist a fee of 0.001 of notional, rounded half up to cents. |
| `report` | List orders with ID, side, quantity, signal time, fill time, price and fee. Numeric amounts are decimal strings; timestamps are UTC Unix seconds; the fill fields are null for unfilled orders. |

Rerunning stages must not duplicate orders or fills. See the [CLI recipe](../../README.md#run-the-synthetic-paper-replay), [schema](../architecture/database.md), `backend/paper.py` and `backend/tests/test_paper.py`. This CLI remains separate from the Binance manual paper desk and does not expose replay orders through its API. No bots API or WebSocket stream is implemented.
