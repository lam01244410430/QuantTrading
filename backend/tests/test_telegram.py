import asyncio
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from os import environ
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, insert, select

from backend import auth, telegram, trading
from backend.database import (
    audit_log, create_engine, live_equity_snapshots, paper_bot_events, paper_bots, paper_equity_snapshots,
    telegram_state,
)

pytestmark = pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires the Compose backend")


def run(scenario):
    async def execute():
        engine = create_engine()
        try:
            return await scenario(engine)
        finally:
            await engine.dispose()

    return asyncio.run(execute())


@pytest.fixture
def sent(monkeypatch):
    messages, outcome = [], {"ok": True}

    async def send(client, text):
        messages.append(text)
        return outcome["ok"]

    monkeypatch.setenv("QT_TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setenv("QT_TELEGRAM_CHAT_ID", "1")
    monkeypatch.setattr(telegram, "send", send)
    messages_and_outcome = (messages, outcome)
    yield messages_and_outcome

    async def clear(engine):
        async with engine.begin() as connection:
            await connection.execute(delete(paper_bots).where(paper_bots.c.name.like("Telegram %")))
            await connection.execute(delete(telegram_state))

    run(clear)


async def _event(connection, action, detail=None, created_at=None):
    bot_id = uuid4()
    await connection.execute(insert(paper_bots).values(
        id=bot_id, username=auth.admin_username(), name=f"Telegram {bot_id}", symbol="BTCUSDT", interval="15m",
        strategy="momentum", params={}, order_notional_usdt=Decimal("100"), status="stopped",
    ))
    await connection.execute(insert(paper_bot_events).values(
        id=uuid4(), bot_id=bot_id, candle_open_ts=datetime.now(timezone.utc), action=action, detail=detail,
        created_at=created_at or datetime.now(timezone.utc),
    ))
    return f"Bot Telegram {bot_id} (BTCUSDT, paper)"


def test_tick_does_nothing_without_a_token(monkeypatch):
    monkeypatch.delenv("QT_TELEGRAM_BOT_TOKEN", raising=False)
    asyncio.run(telegram.tick({}))


def test_tick_sends_each_bot_event_once_and_retries_a_failed_send(sent):
    messages, outcome = sent

    async def scenario(engine):
        ctx = {"engine": engine}
        async with engine.begin() as connection:
            db_now = await connection.scalar(select(func.now()))
            cursor = db_now - timedelta(minutes=10)
            old = await _event(connection, "BUY", created_at=db_now - timedelta(minutes=11))
            refused = await _event(
                connection, "REJECTED", "risk_daily_loss", db_now - timedelta(minutes=6),
            )
            settling = await _event(connection, "SELL", created_at=db_now - timedelta(minutes=1))
            await connection.execute(delete(telegram_state))
            await connection.execute(insert(telegram_state).values(
                id=1,
                cursor=cursor,
                report_day=db_now.astimezone(timezone.utc).date() + timedelta(days=1),
            ))
        outcome["ok"] = False
        await telegram.tick(ctx)
        outcome["ok"] = True
        await telegram.tick(ctx)
        await telegram.tick(ctx)
        return old, refused, settling

    old, refused, settling = run(scenario)
    line = f"{refused}: BỊ TỪ CHỐI — risk_daily_loss"
    assert len(messages) == 2
    assert [line in message for message in messages] == [True, True]
    assert not any(old in message for message in messages)
    assert not any(settling in message for message in messages)


def test_alerts_report_a_halt(sent):
    async def scenario(engine):
        username = auth.admin_username()
        await trading.halt_paper_trading(engine, username)
        await trading.resume_paper_trading(engine, username)
        async with engine.begin() as connection:
            event = (await connection.execute(
                select(audit_log.c.id, audit_log.c.created_at)
                .where(audit_log.c.username == username, audit_log.c.action == "paper.halt")
                .order_by(audit_log.c.id.desc()).limit(1)
            )).one()
            try:
                lines = await telegram.alerts(
                    connection, event.created_at - timedelta(seconds=1), event.created_at + timedelta(seconds=1),
                )
                later = await telegram.alerts(
                    connection, event.created_at + timedelta(seconds=1), event.created_at + timedelta(seconds=2),
                )
            finally:
                await connection.execute(delete(audit_log).where(audit_log.c.id == event.id))
        return lines, later

    lines, later = run(scenario)
    halt = f"DỪNG GIAO DỊCH (paper) cho {auth.admin_username()}"
    assert halt in lines and halt not in later


def test_alerts_include_system_halts_only_inside_the_window():
    async def scenario(engine):
        async with engine.begin() as connection:
            now = await connection.scalar(select(func.now()))
            after = now - timedelta(minutes=1)
            rows = [
                {
                    "username": "system",
                    "action": "controls.global_halt",
                    "detail": {"reason": "manual"},
                    "created_at": now - timedelta(seconds=30),
                },
                {
                    "username": "system",
                    "action": "controls.exchange_halt",
                    "detail": {},
                    "created_at": now - timedelta(seconds=20),
                },
                {
                    "username": "risk-user",
                    "action": "risk.halt",
                    "detail": {"reason": "daily_loss"},
                    "created_at": now - timedelta(seconds=15),
                },
                {
                    "username": "system",
                    "action": "controls.global_halt",
                    "detail": {"reason": "outside_before"},
                    "created_at": after - timedelta(seconds=1),
                },
                {
                    "username": "system",
                    "action": "controls.exchange_halt",
                    "detail": {"reason": "outside_after"},
                    "created_at": now + timedelta(seconds=1),
                },
            ]
            audit_ids = (await connection.execute(
                insert(audit_log).values(rows).returning(audit_log.c.id)
            )).scalars().all()
            try:
                lines = await telegram.alerts(connection, after, now)
            finally:
                await connection.execute(delete(audit_log).where(audit_log.c.id.in_(audit_ids)))
        return lines

    lines = run(scenario)
    assert "DỪNG GIAO DỊCH TOÀN HỆ THỐNG — manual" in lines
    assert "DỪNG LỆNH SÀN DÙNG KEY CHUNG (key riêng vẫn giao dịch)" in lines
    assert "DỪNG LỆNH SÀN DÙNG KEY CHUNG (key riêng vẫn giao dịch) — " not in lines
    assert "DỪNG GIAO DỊCH (sàn) cho risk-user — daily_loss" in lines
    assert not any("outside_before" in line or "outside_after" in line for line in lines)


def test_report_is_the_change_between_two_opening_snapshots(sent):
    day = datetime(2031, 5, 2, tzinfo=timezone.utc).date()

    async def scenario(engine):
        username = auth.admin_username()
        async with engine.begin() as connection:
            empty = await telegram.report(connection, day)
            await connection.execute(insert(paper_equity_snapshots).values([
                {"username": username, "day": day - timedelta(days=1), "equity_usdt": Decimal("10000")},
                {"username": username, "day": day, "equity_usdt": Decimal("10300")},
            ]))
            text = await telegram.report(connection, day)
            await connection.execute(delete(paper_equity_snapshots).where(
                paper_equity_snapshots.c.day >= day - timedelta(days=1)))
        return empty, text

    empty, text = run(scenario)
    assert empty is None
    assert text.splitlines()[0] == "Báo cáo ngày 2031-05-01 (UTC)"
    assert f"Paper {auth.admin_username()}: 10,300.00 USDT, PnL +300.00 USDT (+3.00%)" in text.splitlines()
    assert "Lệnh paper khớp: 0" in text


def test_report_suppresses_live_pnl_after_a_credential_change(sent):
    day = datetime(2031, 5, 2, tzinfo=timezone.utc).date()
    previous_created_at = datetime(2031, 5, 1, 0, 0, tzinfo=timezone.utc)
    current_created_at = datetime(2031, 5, 2, 0, 0, tzinfo=timezone.utc)

    async def scenario(engine):
        username = auth.admin_username()
        async with engine.begin() as connection:
            await connection.execute(insert(live_equity_snapshots).values([
                {
                    "username": username,
                    "day": day - timedelta(days=1),
                    "sandbox": "testnet",
                    "equity_usdt": Decimal("10000"),
                    "created_at": previous_created_at,
                },
                {
                    "username": username,
                    "day": day,
                    "sandbox": "testnet",
                    "equity_usdt": Decimal("10300"),
                    "created_at": current_created_at,
                },
            ]))
            without_audit = await telegram.report(connection, day)
            audit_id = await connection.scalar(
                insert(audit_log).values(
                    username=username,
                    action="credentials.update",
                    detail={"sandbox": "testnet"},
                    created_at=previous_created_at + timedelta(minutes=1),
                ).returning(audit_log.c.id)
            )
            try:
                with_audit = await telegram.report(connection, day)
            finally:
                await connection.execute(delete(audit_log).where(audit_log.c.id == audit_id))
                await connection.execute(delete(live_equity_snapshots).where(
                    live_equity_snapshots.c.username == username,
                    live_equity_snapshots.c.day.in_((day - timedelta(days=1), day)),
                    live_equity_snapshots.c.sandbox == "testnet",
                ))
        return without_audit, with_audit

    without_audit, with_audit = run(scenario)
    assert (
        f"Sàn (testnet) {auth.admin_username()}: 10,300.00 USDT, "
        "PnL +300.00 USDT (+3.00%)"
    ) in without_audit.splitlines()
    changed_line = (
        f"Sàn (testnet) {auth.admin_username()}: 10,300.00 USDT, "
        "đã đổi API key — không tính PnL"
    )
    assert changed_line in with_audit.splitlines()


def test_send_posts_to_the_chat_and_hides_the_token_on_failure(monkeypatch, caplog):
    import httpx

    monkeypatch.setenv("QT_TELEGRAM_BOT_TOKEN", "secret-token")
    monkeypatch.setenv("QT_TELEGRAM_CHAT_ID", "42")
    seen = []

    def handler(request):
        seen.append((str(request.url), request.content))
        return httpx.Response(200 if len(seen) == 1 else 401, json={"ok": len(seen) == 1})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await telegram.send(client, "z" * 5000), await telegram.send(client, "y")

    assert asyncio.run(scenario()) == (True, False)
    assert seen[0][0] == "https://api.telegram.org/botsecret-token/sendMessage"
    assert b'"chat_id":"42"' in seen[0][1].replace(b" ", b"") and seen[0][1].count(b"z") == telegram.MESSAGE_LIMIT
    assert "secret-token" not in caplog.text
    assert telegram.REPORT_AFTER == time(0, 5)
