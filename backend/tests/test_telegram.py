import asyncio
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from os import environ
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import create_async_engine

from backend import auth, telegram, trading
from backend.database import (
    admins, audit_log, backtests, create_engine, live_equity_snapshots, ops_alerts, paper_bot_events, paper_bots,
    paper_equity_snapshots, telegram_state,
)
from backend.schemas import BotMonitor

pytestmark = pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires the Compose backend")


def run(scenario):
    async def execute():
        engine = create_engine()
        try:
            return await scenario(engine)
        finally:
            await engine.dispose()

    return asyncio.run(execute())


def _run_replay(database, scenario):
    async def execute():
        engine = create_async_engine(database.render_as_string(hide_password=False))
        try:
            return await scenario(engine)
        finally:
            await engine.dispose()

    return asyncio.run(execute())


def _monitor_result(status, **changes):
    values = {
        "status": status,
        "reasons": [],
        "live_start": None,
        "live_bars": None,
        "gap": None,
        "live_return_pct": None,
        "live_sharpe": None,
        "research_sharpe": None,
        "sharpe_z": None,
        "live_fills": None,
        "live_ic": None,
        "research_ic": None,
        "ic_z": None,
        "ic_pairs": None,
        "ic_horizon": None,
        "decisions_matched": None,
        "decisions_missed": None,
        "decisions_extra": None,
        "hedge_actions": None,
        "risk_exits": None,
        "differences": [],
    }
    values.update(changes)
    return BotMonitor(**values)


async def _seed_monitor_bots(connection, username, definitions):
    await connection.execute(insert(admins).values(username=username, password_hash="test"))
    research_id = uuid4()
    await connection.execute(insert(backtests).values(
        id=research_id,
        username=username,
        status="succeeded",
        request={},
        result={},
    ))
    bot_ids = {}
    for name, status, linked in definitions:
        bot_id = uuid4()
        await connection.execute(insert(paper_bots).values(
            id=bot_id,
            username=username,
            name=name,
            symbol="BTCUSDT",
            interval="1d",
            strategy="momentum",
            params={},
            order_notional_usdt=Decimal("100"),
            status=status,
            research_run_id=research_id if linked else None,
        ))
        bot_ids[name] = bot_id
    return bot_ids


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


def test_report_is_the_change_between_two_opening_snapshots(sent, monkeypatch):
    day = datetime(2031, 5, 2, tzinfo=timezone.utc).date()

    async def no_monitor_lines(connection):
        return [], []

    monkeypatch.setattr(telegram, "monitor_lines", no_monitor_lines)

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


def test_report_includes_decay_warning_and_monitor_lines(replay_database, monkeypatch):
    day = datetime(2031, 5, 2, tzinfo=timezone.utc).date()
    previous = day - timedelta(days=1)
    username = f"telegram_monitor_{uuid4().hex[:8]}"
    ok_name, decay_name = "A monitor OK", "B monitor decay"

    async def scenario(engine):
        async with engine.begin() as connection:
            ids = await _seed_monitor_bots(connection, username, [
                (ok_name, "running", True),
                (decay_name, "running", True),
            ])
            await connection.execute(insert(paper_equity_snapshots).values([
                {"username": username, "day": previous, "equity_usdt": Decimal("10000")},
                {"username": username, "day": day, "equity_usdt": Decimal("10100")},
            ]))

            async def monitor_for_bot(connection, bot):
                if bot["id"] == ids[ok_name]:
                    return _monitor_result(
                        "ok",
                        live_bars=42,
                        live_sharpe="1.2345",
                        research_sharpe="0.5000",
                        sharpe_z="0.2500",
                        decisions_matched=7,
                        decisions_missed=1,
                        decisions_extra=2,
                    )
                return _monitor_result("decay", live_bars=35)

            monkeypatch.setattr(telegram.monitor, "monitor_for_bot", monitor_for_bot)
            return await telegram.report(connection, day)

    text = _run_replay(replay_database, scenario)
    lines = text.splitlines()
    assert lines[0] == "Báo cáo ngày 2031-05-01 (UTC)"
    assert lines[1] == f"CẢNH BÁO A6b: 1 bot suy yếu: {decay_name}"
    assert "Theo dõi suy yếu (A6b):" in lines
    assert (
        f"{ok_name} (BTCUSDT 1d): ổn, 42/30 nến, Sharpe 1.2345 so với 0.5000 "
        "(z 0.2500), khớp 7, thiếu 1, thừa 2"
    ) in lines


def test_report_sends_monitor_section_without_equity(replay_database, monkeypatch):
    day = datetime(2031, 5, 2, tzinfo=timezone.utc).date()
    username = f"telegram_no_equity_{uuid4().hex[:8]}"
    name = "No equity monitor"

    async def scenario(engine):
        async with engine.begin() as connection:
            await _seed_monitor_bots(connection, username, [(name, "running", True)])

            async def monitor_for_bot(connection, bot):
                return _monitor_result(
                    "insufficient_data",
                    live_bars=12,
                    research_sharpe="0.8778",
                    sharpe_z="-0.0796",
                )

            monkeypatch.setattr(telegram.monitor, "monitor_for_bot", monitor_for_bot)
            return await telegram.report(connection, day)

    text = _run_replay(replay_database, scenario)
    assert text is not None
    assert "Theo dõi suy yếu (A6b):" in text
    assert (
        f"{name} (BTCUSDT 1d): chưa đủ dữ liệu, 12/30 nến, Sharpe — so với 0.8778 (z -0.0796)"
    ) in text
    assert "Lệnh paper khớp:" not in text


def test_report_returns_none_without_equity_or_eligible_bots(replay_database):
    day = datetime(2031, 5, 2, tzinfo=timezone.utc).date()

    async def scenario(engine):
        async with engine.begin() as connection:
            return await telegram.report(connection, day)

    assert _run_replay(replay_database, scenario) is None


def test_monitor_error_does_not_hide_other_bots(replay_database, monkeypatch):
    day = datetime(2031, 5, 2, tzinfo=timezone.utc).date()
    username = f"telegram_monitor_error_{uuid4().hex[:8]}"
    failed_name, ok_name = "A monitor error", "B monitor ok"

    async def scenario(engine):
        async with engine.begin() as connection:
            await _seed_monitor_bots(connection, username, [
                (failed_name, "running", True),
                (ok_name, "running", True),
            ])

            async def monitor_for_bot(connection, bot):
                if bot["name"] == failed_name:
                    raise ValueError("synthetic monitor failure")
                return _monitor_result("ok", live_bars=31)

            monkeypatch.setattr(telegram.monitor, "monitor_for_bot", monitor_for_bot)
            return await telegram.report(connection, day)

    text = _run_replay(replay_database, scenario)
    assert f"{failed_name}: lỗi tính theo dõi" in text
    assert f"{ok_name} (BTCUSDT 1d): ổn, 31/30 nến" in text


def test_monitor_lines_only_queries_running_researched_bots(replay_database, monkeypatch):
    username = f"telegram_monitor_filter_{uuid4().hex[:8]}"
    eligible, stopped, unlinked = "Eligible", "Stopped", "No research"

    async def scenario(engine):
        async with engine.begin() as connection:
            ids = await _seed_monitor_bots(connection, username, [
                (eligible, "running", True),
                (stopped, "stopped", True),
                (unlinked, "running", False),
            ])
            queried = []

            async def monitor_for_bot(connection, bot):
                queried.append(bot["id"])
                return _monitor_result("decay", live_bars=30)

            monkeypatch.setattr(telegram.monitor, "monitor_for_bot", monitor_for_bot)
            lines, decaying_names = await telegram.monitor_lines(connection)
            return ids, queried, lines, decaying_names

    ids, queried, lines, decaying_names = _run_replay(replay_database, scenario)
    assert queried == [ids[eligible]]
    assert len(lines) == 1 and eligible in lines[0]
    assert stopped not in "\n".join(lines)
    assert unlinked not in "\n".join(lines)
    assert decaying_names == [eligible]


def test_monitor_lines_are_capped(replay_database, monkeypatch):
    username = f"telegram_monitor_cap_{uuid4().hex[:8]}"
    names = ["A cap bot", "B cap bot", "C cap bot"]

    async def scenario(engine):
        async with engine.begin() as connection:
            await _seed_monitor_bots(
                connection, username, [(name, "running", True) for name in names],
            )

            async def monitor_for_bot(connection, bot):
                return _monitor_result("ok")

            monkeypatch.setattr(telegram.monitor, "monitor_for_bot", monitor_for_bot)
            monkeypatch.setattr(telegram, "MAX_ALERT_LINES", 1)
            return await telegram.monitor_lines(connection)

    lines, decaying_names = _run_replay(replay_database, scenario)
    assert lines == [
        "A cap bot (BTCUSDT 1d): ổn",
        "… và 2 bot khác",
    ]
    assert decaying_names == []


def test_report_suppresses_live_pnl_after_a_credential_change(sent, monkeypatch):
    day = datetime(2031, 5, 2, tzinfo=timezone.utc).date()
    previous_created_at = datetime(2031, 5, 1, 0, 0, tzinfo=timezone.utc)
    current_created_at = datetime(2031, 5, 2, 0, 0, tzinfo=timezone.utc)

    async def no_monitor_lines(connection):
        return [], []

    monkeypatch.setattr(telegram, "monitor_lines", no_monitor_lines)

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


def test_ops_alert_line_separates_telemetry_from_data_loss():
    telemetry = telegram.ops_alert_line(
        "collector.heartbeat", "open", "telemetry", "warning",
        {"heartbeat_age_seconds": None, "candles_fresh": True}, 0,
    )
    assert telemetry == "CẢNH BÁO vận hành cảnh báo (telemetry): collector mất heartbeat (None s), nến vẫn mới (REST)"
    stale = telegram.ops_alert_line(
        "candles.stale.15m", "open", "data", "critical", {"timeframe": "15m", "symbols": ["BTCUSDT", "ETHUSDT"]}, 2,
    )
    assert stale == "CẢNH BÁO vận hành NGHIÊM TRỌNG (mất dữ liệu, tái phát lần 2): nến 15m cũ: BTCUSDT, ETHUSDT"
    assert telegram.ops_alert_line("worker.heartbeat", "resolved", "process", "critical",
                                   {"heartbeat_age_seconds": 200}) == "ĐÃ HỒI PHỤC vận hành: worker mất heartbeat (200 s)"
    assert telegram.ops_alert_line("worker.heartbeat", "open", "process", "warning",
                                   {"heartbeat_missing": True}) == (
        "CẢNH BÁO vận hành cảnh báo (tiến trình): worker chưa từng ghi heartbeat trên Redis này")
    opened = datetime(2026, 12, 22, 9, 1, tzinfo=timezone.utc)
    assert telegram.ops_alert_line("worker.heartbeat", "resolved", "process", "critical",
                                   {"heartbeat_age_seconds": 200}, 0, opened) == (
        "ĐÃ HỒI PHỤC vận hành (mở từ 2026-12-22 09:01 UTC): worker mất heartbeat (200 s)")
    lag = telegram.ops_alert_line("stream.consumer_lag", "open", "telemetry", "warning", {
        "consumer_lag": 501, "consumer_pending": 3, "entries": 30_000}, 0)
    assert "stream lag consumer candle-monitor 501 mục, pending 3, Redis 30000 mục" in lag
    outbox = telegram.ops_alert_line("stream.outbox_backlog", "open", "telemetry", "warning", {
        "outbox_unpublished": 101, "oldest_unpublished_age_seconds": 480}, 0)
    assert "outbox nến chưa phát 101 mục, cũ nhất 480 s" in outbox
    dead = telegram.ops_alert_line("stream.dead_letters.paper-bots", "open", "process", "critical", {
        "dead_letter_group": "paper-bots", "dead_letter_count": 2}, 0)
    assert "stream có 2 dead-letter ở consumer paper-bots" in dead
    assert "bỏ qua vĩnh viễn" in dead
    backup = telegram.ops_alert_line("backup.heartbeat", "open", "process", "critical", {
        "heartbeat_age_seconds": 130_000, "heartbeat_missing": False}, 0)
    assert "backup không có heartbeat thành công trong 130000 s" in backup
    missing_backup = telegram.ops_alert_line("backup.heartbeat", "open", "process", "warning", {
        "heartbeat_missing": True}, 0)
    assert "backup đã cấu hình nhưng chưa từng ghi heartbeat thành công" in missing_backup


def test_tick_forwards_each_ops_alert_change_once(sent):
    messages, _ = sent

    async def scenario(engine):
        async with engine.begin() as connection:
            db_now = await connection.scalar(select(func.now()))
            await connection.execute(delete(ops_alerts).where(ops_alerts.c.key.like("telegram.test.%")))
            rows = {
                "old": db_now - timedelta(minutes=11),
                "opened": db_now - timedelta(minutes=7),
                "resolved": db_now - timedelta(minutes=6),
                "settling": db_now - timedelta(minutes=1),
            }
            await connection.execute(insert(ops_alerts), [{
                "key": f"telegram.test.{name}", "kind": "process", "severity": "critical",
                "status": "resolved" if name == "resolved" else "open", "detail": {},
                "opened_at": at, "last_seen_at": at, "changed_at": at,
                "resolved_at": at if name == "resolved" else None,
            } for name, at in rows.items()])
            await connection.execute(delete(telegram_state))
            await connection.execute(insert(telegram_state).values(
                id=1, cursor=db_now - timedelta(minutes=10),
                report_day=db_now.astimezone(timezone.utc).date() + timedelta(days=1),
            ))
        try:
            await telegram.tick({"engine": engine})
            await telegram.tick({"engine": engine})
        finally:
            async with engine.begin() as connection:
                await connection.execute(delete(ops_alerts).where(ops_alerts.c.key.like("telegram.test.%")))

    run(scenario)
    assert len(messages) == 1
    assert "CẢNH BÁO vận hành NGHIÊM TRỌNG (tiến trình): telegram.test.opened" in messages[0]
    assert "ĐÃ HỒI PHỤC vận hành (mở từ " in messages[0] and "): telegram.test.resolved" in messages[0]
    assert "telegram.test.old" not in messages[0] and "telegram.test.settling" not in messages[0]


from collections import namedtuple  # noqa: E402

_Change = namedtuple("_Change", "key status kind severity detail reopen_count opened_at")


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def __iter__(self):
        return iter(self.rows)


class _Batch:
    """Stub connection answering the bot-event, halt and ops-alert queries of `alerts` in order."""

    def __init__(self, events, halts, changes):
        self.answers = [events, halts, changes]

    async def execute(self, _statement):
        return _Rows(self.answers.pop(0))


def _window():
    now = datetime(2026, 12, 22, tzinfo=timezone.utc)
    return now - timedelta(minutes=1), now


def test_ops_alert_lines_survive_a_trading_backlog():
    batch = _Batch(
        [("bot", "BTCUSDT", "paper", "BUY", None)] * 40,
        [("admin", "controls.global_halt", {"reason": "test"})],
        [_Change("worker.heartbeat", "open", "process", "critical", {"heartbeat_age_seconds": 400}, 0, None)],
    )
    lines = asyncio.run(telegram.alerts(batch, *_window()))
    assert lines[0].startswith(telegram.SYSTEM_HALT_ACTIONS["controls.global_halt"])
    assert lines[1] == "CẢNH BÁO vận hành NGHIÊM TRỌNG (tiến trình): worker mất heartbeat (400 s)"
    assert len(lines) == telegram.MAX_ALERT_LINES + 1
    assert lines[-1] == f"… và {42 - telegram.MAX_ALERT_LINES} sự kiện khác"


def test_alerts_drop_whole_lines_with_a_count_instead_of_clipping():
    opened = datetime(2026, 12, 22, 8, tzinfo=timezone.utc)
    changes = [_Change(f"bot.decision_overdue.{index}", "resolved", "decisions", "warning", {}, 0, opened)
               for index in range(10)]
    batch = _Batch([("bot", "BTCUSDT", "paper", "BUY", "x" * 300)] * 20, [], changes)
    lines = asyncio.run(telegram.alerts(batch, *_window()))
    assert len("\n".join(lines)) <= telegram.MESSAGE_LIMIT
    assert all(line.startswith("ĐÃ HỒI PHỤC") for line in lines[:10])
    dropped = int(lines[-1].split()[2])
    assert len(lines) - 1 + dropped == 30


def test_a_worker_outage_outranks_a_flood_of_overdue_decisions():
    overdue = [_Change(f"bot.decision_overdue.{index}", "open", "decisions", "warning", {}, 0, None)
               for index in range(40)]
    worker = _Change("worker.heartbeat", "open", "process", "critical", {"heartbeat_age_seconds": 400}, 0, None)
    lines = asyncio.run(telegram.alerts(_Batch([], [], [*overdue, worker]), *_window()))
    assert lines[0] == "CẢNH BÁO vận hành NGHIÊM TRỌNG (tiến trình): worker mất heartbeat (400 s)"
    assert lines[-1] == f"… và {41 - telegram.MAX_ALERT_LINES} sự kiện khác"
