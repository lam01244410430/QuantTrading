"""Telegram alerts and the daily PnL report, sent by the worker.

Read-only over trading state: it reports committed rows and never places,
changes or cancels an order. Without a bot token and chat id it does nothing.
"""
import logging
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from os import environ

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from . import monitor
from .database import (
    audit_log, live_equity_snapshots, ops_alerts, paper_bot_events, paper_bots, paper_equity_snapshots, paper_trade_orders,
    telegram_state,
)

logger = logging.getLogger(__name__)

API_URL = "https://api.telegram.org"
MESSAGE_LIMIT = 4000
MAX_ALERT_LINES = 30
REPORT_AFTER = time(0, 5)  # UTC; the day's opening equity snapshots exist by then.
# Rows are stamped when their transaction starts; jobs commit within their 130 s timeout.
SETTLE = timedelta(minutes=5)
ACTIONS = {"BUY": "MUA", "SELL": "BÁN", "REJECTED": "BỊ TỪ CHỐI"}
SYSTEM_HALT_ACTIONS = {
    "controls.global_halt": "DỪNG GIAO DỊCH TOÀN HỆ THỐNG",
    "controls.exchange_halt": "DỪNG LỆNH SÀN DÙNG KEY CHUNG (key riêng vẫn giao dịch)",
}
USER_HALT_ACTIONS = {
    "paper.halt": "DỪNG GIAO DỊCH (paper)",
    "risk.halt": "DỪNG GIAO DỊCH (sàn)",
}
STATUS_VI = {
    "ok": "ổn",
    "decay": "SUY YẾU",
    "insufficient_data": "chưa đủ dữ liệu",
    "no_research": "chưa có nghiên cứu",
    "unsupported": "chưa hỗ trợ",
}


def configured() -> tuple[str, str] | None:
    token = environ.get("QT_TELEGRAM_BOT_TOKEN", "").strip()
    chat = environ.get("QT_TELEGRAM_CHAT_ID", "").strip()
    return (token, chat) if token and chat else None


async def send(client: httpx.AsyncClient, text: str) -> bool:
    token, chat = configured()
    try:
        response = await client.post(
            f"{API_URL}/bot{token}/sendMessage",
            json={"chat_id": chat, "text": text[:MESSAGE_LIMIT], "disable_web_page_preview": True},
        )
    except httpx.HTTPError:
        # The request URL holds the token; log nothing from the exception.
        logger.warning("Telegram send failed")
        return False
    if response.status_code != 200:
        logger.warning("Telegram send refused with status %s", response.status_code)
        return False
    return True


OPS_SEVERITY = {"critical": "NGHIÊM TRỌNG", "warning": "cảnh báo"}
OPS_KIND = {"telemetry": "telemetry", "data": "mất dữ liệu", "process": "tiến trình", "decisions": "quyết định bot"}


def ops_alert_line(
    key: str, status: str, kind: str, severity: str, detail: dict, reopen_count: int = 0, opened_at=None,
) -> str:
    """One ops alert state change (ADR 041); telemetry-only is labelled so it is not read as data loss.

    An incident can open and recover inside one settle window, so a recovery names its opening time.
    """
    detail = detail or {}
    if key == "collector.heartbeat":
        what = f"collector mất heartbeat ({detail.get('heartbeat_age_seconds')} s)"
        if detail.get("candles_fresh"):
            what += ", nến vẫn mới (REST)"
    elif key == "worker.heartbeat":
        what = ("worker chưa từng ghi heartbeat trên Redis này" if detail.get("heartbeat_missing")
                else f"worker mất heartbeat ({detail.get('heartbeat_age_seconds')} s)")
    elif key == "backup.heartbeat":
        what = ("backup đã cấu hình nhưng chưa từng ghi heartbeat thành công trên Redis này" if detail.get("heartbeat_missing")
                else f"backup không có heartbeat thành công trong {detail.get('heartbeat_age_seconds')} s")
    elif key.startswith("candles.stale."):
        what = f"nến {detail.get('timeframe')} cũ: {', '.join(detail.get('symbols') or [])}"
    elif key.startswith("bot.decision_overdue."):
        what = (f"bot {detail.get('bot')} ({detail.get('symbol')} {detail.get('interval')}) chưa quyết định, "
                f"nến đã xử lý cuối {detail.get('last_decision_open')}")
    elif key == "stream.consumer_lag":
        group = detail.get("consumer_group") or "candle-monitor"
        what = (f"stream lag consumer {group} {detail.get('consumer_lag')} mục, "
                f"pending {detail.get('consumer_pending')}, Redis {detail.get('entries')} mục")
    elif key == "stream.outbox_backlog":
        what = (f"outbox nến chưa phát {detail.get('outbox_unpublished')} mục, "
                f"cũ nhất {detail.get('oldest_unpublished_age_seconds')} s")
    elif key.startswith("stream.dead_letters."):
        what = (f"stream có {detail.get('dead_letter_count')} dead-letter ở consumer "
                f"{detail.get('dead_letter_group')}; sự kiện đã bị bỏ qua vĩnh viễn")
    else:
        what = key
    if status == "resolved":
        since = f" (mở từ {opened_at.astimezone(timezone.utc):%Y-%m-%d %H:%M} UTC)" if opened_at else ""
        return f"ĐÃ HỒI PHỤC vận hành{since}: {what}"
    again = f", tái phát lần {reopen_count}" if reopen_count else ""
    return f"CẢNH BÁO vận hành {OPS_SEVERITY.get(severity, severity)} ({OPS_KIND.get(kind, kind)}{again}): {what}"


def _money(value) -> str:
    return f"{Decimal(value):,.2f}"


def _change(start, end) -> str:
    start, end = Decimal(start), Decimal(end)
    change = end - start
    percent = f" ({change / start * 100:+.2f}%)" if start > 0 else ""
    return f"{change:+,.2f} USDT{percent}"


async def alerts(connection, after: datetime, until: datetime) -> list[str]:
    """Bot orders and refusals, trading halts and ops alert changes, committed in (after, until]."""
    lines = []
    events = await connection.execute(
        select(
            paper_bots.c.name, paper_bots.c.symbol, paper_bots.c.venue,
            paper_bot_events.c.action, paper_bot_events.c.detail,
        ).select_from(paper_bot_events.join(paper_bots))
        .where(paper_bot_events.c.created_at > after, paper_bot_events.c.created_at <= until)
        .order_by(paper_bot_events.c.created_at)
    )
    trading = []
    for name, symbol, venue, action, detail in events:
        trading.append(f"Bot {name} ({symbol}, {venue}): {ACTIONS[action]}" + (f" — {detail}" if detail else ""))
    halt_actions = (*USER_HALT_ACTIONS, *SYSTEM_HALT_ACTIONS)
    halts = await connection.execute(
        select(audit_log.c.username, audit_log.c.action, audit_log.c.detail)
        .where(
            audit_log.c.action.in_(halt_actions),
            audit_log.c.created_at > after,
            audit_log.c.created_at <= until,
        )
        .order_by(audit_log.c.created_at)
    )
    for username, action, detail in halts:
        reason = detail.get("reason") if isinstance(detail, dict) else None
        if action in USER_HALT_ACTIONS:
            line = f"{USER_HALT_ACTIONS[action]} cho {username}"
        else:
            line = SYSTEM_HALT_ACTIONS[action]
        lines.append(line + (f" — {reason}" if reason else ""))
    changes = await connection.execute(
        select(ops_alerts.c.key, ops_alerts.c.status, ops_alerts.c.kind, ops_alerts.c.severity,
               ops_alerts.c.detail, ops_alerts.c.reopen_count, ops_alerts.c.opened_at)
        .where(ops_alerts.c.changed_at > after, ops_alerts.c.changed_at <= until)
        .order_by(ops_alerts.c.changed_at, ops_alerts.c.key)
    )
    # Halts, then ops changes, then bot events: the caps below cut the bot-event backlog first.
    # Process, data and telemetry changes outrank per-bot overdue decisions, critical before warning.
    ranked = sorted(changes, key=lambda row: (row.kind == "decisions", row.severity != "critical"))
    lines.extend(ops_alert_line(*row) for row in ranked)
    lines.extend(trading)
    total = len(lines)

    def message(kept: list[str]) -> list[str]:
        return kept + [f"… và {total - len(kept)} sự kiện khác"] if len(kept) < total else kept

    # Lines are dropped here, with a count, never clipped mid-text by `send`.
    kept = lines[:MAX_ALERT_LINES]
    while kept and len("\n".join(message(kept))) > MESSAGE_LIMIT:
        kept.pop()
    kept = message(kept)
    return kept


async def monitor_lines(connection) -> tuple[list[str], list[str]]:
    bots = (await connection.execute(select(paper_bots).where(
        paper_bots.c.status == "running",
        paper_bots.c.research_run_id.is_not(None),
        paper_bots.c.strategy.in_(monitor.MONITOR_STRATEGIES),
    ).order_by(paper_bots.c.username, paper_bots.c.name))).mappings().all()
    lines = []
    decaying_names = []
    for bot in bots:
        try:
            async with connection.begin_nested():
                result = await monitor.monitor_for_bot(connection, bot)
        except Exception:
            logger.exception("A6b Telegram monitor calculation failed")
            lines.append(f"{bot['name']}: lỗi tính theo dõi")
            continue
        line = f"{bot['name']} ({bot['symbol']} {bot['interval']}): {STATUS_VI[result.status]}"
        if result.live_bars is not None:
            line += f", {result.live_bars}/{monitor.MONITOR_MIN_BARS} nến"
        if result.sharpe_z is not None:
            line += (
                f", Sharpe {result.live_sharpe or '—'} so với {result.research_sharpe}"
                f" (z {result.sharpe_z})"
            )
        if result.ic_z is not None:
            line += f", IC z {result.ic_z}"
        if result.decisions_matched is not None:
            line += (
                f", khớp {result.decisions_matched}, thiếu {result.decisions_missed},"
                f" thừa {result.decisions_extra}"
            )
        if result.hedge_actions is not None:
            line += f", hedge {result.hedge_actions}"
        lines.append(line)
        if result.status == "decay":
            decaying_names.append(bot["name"])
    if len(lines) > MAX_ALERT_LINES:
        lines = lines[:MAX_ALERT_LINES] + [f"… và {len(lines) - MAX_ALERT_LINES} bot khác"]
    return lines, decaying_names


async def report(connection, day) -> str | None:
    """PnL of the UTC day before `day`, from the opening equity snapshots of both days."""
    previous = day - timedelta(days=1)
    start = datetime.combine(previous, time(), timezone.utc)
    end = datetime.combine(day, time(), timezone.utc)
    lines = [f"Báo cáo ngày {previous.isoformat()} (UTC)"]
    bot_lines, decaying_names = await monitor_lines(connection)
    if decaying_names:
        lines.append(f"CẢNH BÁO A6b: {len(decaying_names)} bot suy yếu: {', '.join(decaying_names)}")
    equity_line_start = len(lines)

    async def equity(table, label, *where, guard_credentials=False):
        columns = [table.c.username, table.c.day, table.c.equity_usdt]
        if guard_credentials:
            columns.append(table.c.created_at)
        rows = (await connection.execute(
            select(*columns)
            .where(table.c.day.in_((previous, day)), *where)
        )).all()
        by_user: dict[str, dict] = {}
        for row in rows:
            snapshot = {"equity": row[2]}
            if guard_credentials:
                snapshot["created_at"] = row[3]
            by_user.setdefault(row[0], {})[row[1]] = snapshot
        for username, values in sorted(by_user.items()):
            if day not in values:
                continue
            line = f"{label} {username}: {_money(values[day]['equity'])} USDT"
            if previous in values:
                changed_credentials = False
                if guard_credentials:
                    changed_credentials = await connection.scalar(
                        select(audit_log.c.id)
                        .where(
                            audit_log.c.username == username,
                            audit_log.c.action.in_(("credentials.update", "credentials.delete")),
                            audit_log.c.created_at > values[previous]["created_at"],
                        )
                        .limit(1)
                    ) is not None
                if changed_credentials:
                    line += ", đã đổi API key — không tính PnL"
                else:
                    line += f", PnL {_change(values[previous]['equity'], values[day]['equity'])}"
            lines.append(line)

    await equity(paper_equity_snapshots, "Paper")
    for sandbox in (await connection.execute(
        select(live_equity_snapshots.c.sandbox).where(live_equity_snapshots.c.day == day).distinct()
    )).scalars():
        await equity(
            live_equity_snapshots,
            f"Sàn ({sandbox})",
            live_equity_snapshots.c.sandbox == sandbox,
            guard_credentials=True,
        )
    has_equity = len(lines) > equity_line_start
    if not has_equity and not bot_lines:
        return None

    if has_equity:
        filled = await connection.scalar(select(func.count()).where(
            paper_trade_orders.c.status == "filled",
            paper_trade_orders.c.filled_at >= start, paper_trade_orders.c.filled_at < end,
        ))
        counts = dict((await connection.execute(
            select(paper_bot_events.c.action, func.count())
            .where(paper_bot_events.c.created_at >= start, paper_bot_events.c.created_at < end)
            .group_by(paper_bot_events.c.action)
        )).all())
        running = await connection.scalar(select(func.count()).where(paper_bots.c.status == "running"))
        lines.append(f"Lệnh paper khớp: {filled}")
        lines.append(
            f"Bot: {running} đang chạy; {counts.get('BUY', 0)} mua, {counts.get('SELL', 0)} bán, "
            f"{counts.get('REJECTED', 0)} bị từ chối"
        )
    if bot_lines:
        lines.extend(["Theo dõi suy yếu (A6b):", *bot_lines])
    return "\n".join(lines)


async def tick(ctx) -> None:
    """Send what happened since the last tick, and once a UTC day the report. A failed send is retried next tick."""
    if configured() is None:
        return
    async with ctx["engine"].begin() as connection:
        await connection.execute(pg_insert(telegram_state).values(id=1).on_conflict_do_nothing())
        state = (await connection.execute(select(telegram_state).where(telegram_state.c.id == 1).with_for_update())).one()
        now = await connection.scalar(select(func.now()))
        until = now - SETTLE
        values = {}
        async with httpx.AsyncClient(timeout=10.0) as client:
            if until > state.cursor:
                lines = await alerts(connection, state.cursor, until)
                if not lines or await send(client, "\n".join(lines)):
                    values["cursor"] = until
            today = now.astimezone(timezone.utc).date()
            if now.astimezone(timezone.utc).time() >= REPORT_AFTER and (state.report_day is None or state.report_day < today):
                text = await report(connection, today)
                if text is None or await send(client, text):
                    values["report_day"] = today
        if values:
            await connection.execute(update(telegram_state).where(telegram_state.c.id == 1).values(**values))
