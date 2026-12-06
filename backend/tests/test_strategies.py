from decimal import Decimal

from backend.strategies import signal


def series(*values: int) -> list[Decimal]:
    return [Decimal(value) for value in values]


def test_sma_cross_up_and_down_respect_position():
    cross_up = series(3, 2, 1, 3, 4)
    assert signal("sma_cross", {"fast": 2, "slow": 3}, cross_up, False) == "BUY"
    assert signal("sma_cross", {"fast": 2, "slow": 3}, cross_up, True) is None
    cross_down = series(1, 2, 4, 2, 1)
    assert signal("sma_cross", {"fast": 2, "slow": 3}, cross_down, True) == "SELL"


def test_rsi_reversion_actions_and_wilder_flat_case():
    assert signal("rsi_reversion", {"period": 2, "oversold": 30}, series(5, 4, 3), False) == "BUY"
    assert signal("rsi_reversion", {"period": 2, "overbought": 70}, series(1, 2, 3), True) == "SELL"
    assert signal("rsi_reversion", {"period": 2}, series(1, 2, 3), False) is None
    assert signal("rsi_reversion", {"period": 2}, series(3, 3, 3), True) == "SELL"


def test_strategies_wait_for_required_history():
    assert signal("sma_cross", {"fast": 2, "slow": 3}, series(1, 2, 3), False) is None
    assert signal("rsi_reversion", {"period": 3}, series(1, 2, 3), False) is None


def test_ma_deviation_enters_below_the_average_and_leaves_at_it_or_at_the_stop():
    params = {"period": 4, "entry_pct": 5, "exit_pct": 0, "stop_pct": 10}
    dip = series(100, 100, 100, 92)  # average 98, deviation about -6.1%
    assert signal("ma_deviation", params, dip, False) == "BUY"
    assert signal("ma_deviation", params, dip, True) is None
    assert signal("ma_deviation", params, series(100, 100, 100, 97), False) is None
    recovered = series(100, 92, 94, 96)  # average 95.5, above it
    assert signal("ma_deviation", params, recovered, True) == "SELL"
    assert signal("ma_deviation", params, recovered, False) is None
    crash = series(100, 100, 100, 80)  # average 95, deviation about -15.8%
    assert signal("ma_deviation", params, crash, True) == "SELL"
    assert signal("ma_deviation", params, crash, False) is None
    assert signal("ma_deviation", params, series(100, 100, 92), False) is None


def test_ma_deviation_counts_a_close_exactly_on_a_level():
    params = {"period": 3, "entry_pct": 5, "exit_pct": 0, "stop_pct": 10}
    # other = 80/3 is not exact, so a rounded percentage could land just off the level.
    for pct, held, expected in ((95, False, "BUY"), (90, True, "SELL"), (90, False, None), (100, True, "SELL")):
        last = Decimal(pct)
        other = (Decimal(300) - last) / 2  # average is exactly 100
        assert signal("ma_deviation", params, [other, other, last], held) == expected
    third = Decimal(1) / 3
    assert signal("ma_deviation", {**params, "exit_pct": 0}, [third, third, third], True) == "SELL"


def test_breakout_enters_above_the_highest_close_and_leaves_below_the_lowest():
    params = {"period": 3, "exit_period": 2}
    assert signal("breakout", params, series(10, 11, 12, 13), False) == "BUY"
    assert signal("breakout", params, series(10, 11, 12, 13), True) is None
    assert signal("breakout", params, series(10, 11, 12, 12), False) is None  # equal to the high is no breakout
    assert signal("breakout", params, series(9, 12, 11, 10), True) == "SELL"
    assert signal("breakout", params, series(9, 12, 11, 11), True) is None
    # The exit window is shorter than the entry window: 10 is above the low of the last two closes only.
    assert signal("breakout", params, series(9, 12, 13, 10), True) == "SELL"
    assert signal("breakout", params, series(9, 8, 12, 10), True) is None
    assert signal("breakout", params, series(11, 12, 13), False) is None


def test_momentum_enters_on_a_rise_over_the_lookback_and_leaves_when_it_is_gone():
    params = {"period": 2, "entry_pct": 5, "exit_pct": 0}
    assert signal("momentum", params, series(100, 90, 105), False) == "BUY"  # exactly on the level
    assert signal("momentum", params, series(100, 90, 104), False) is None
    assert signal("momentum", params, series(100, 90, 105), True) is None
    assert signal("momentum", params, series(100, 120, 100), True) == "SELL"
    assert signal("momentum", params, series(100, 120, 101), True) is None
    assert signal("momentum", {**params, "exit_pct": 10}, series(100, 120, 91), True) is None
    assert signal("momentum", {**params, "exit_pct": 10}, series(100, 120, 90), True) == "SELL"
    assert signal("momentum", params, series(100, 105), False) is None


def test_consensus_counts_agreeing_strategies_and_sizes_by_tier():
    from backend.strategies import consensus_exit, consensus_tier_pct, consensus_votes

    flat = [Decimal(100)] * 30
    assert consensus_votes(flat) == []
    assert consensus_votes(flat + [Decimal(96)]) == ["rsi_reversion"]
    dip = flat + [Decimal(94)]
    assert consensus_votes(dip) == ["rsi_reversion", "ma_deviation"]
    assert [consensus_tier_pct({}, votes) for votes in (1, 2, 3)] == [5, 8, 40]
    assert consensus_tier_pct({"tier2_pct": 10}, 2) == 10
    assert not consensus_exit(["rsi_reversion", "ma_deviation"], dip)
    # Back at the average: the dip-buying member that opened the position closes it.
    assert consensus_exit(["ma_deviation"], dip + [Decimal(100)])
    assert not consensus_exit(["sma_cross"], dip + [Decimal(100)])


def test_stop_and_bitcoin_guard_thresholds_are_inclusive():
    from backend.strategies import btc_guard_hit, stop_hit

    assert stop_hit({}, Decimal(100), Decimal(80)) and not stop_hit({}, Decimal(100), Decimal("80.01"))
    assert stop_hit({"stop_loss_pct": 5}, Decimal(100), Decimal(95))
    assert btc_guard_hit({}, Decimal(100), Decimal("97.5")) and not btc_guard_hit({}, Decimal(100), Decimal("97.51"))
    assert not btc_guard_hit({}, None, Decimal(90)) and not btc_guard_hit({}, Decimal(100), None)
