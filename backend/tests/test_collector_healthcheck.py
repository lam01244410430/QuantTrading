from backend import collector_healthcheck, streams


def test_collector_health_key_matches_stream_stats_key():
    assert collector_healthcheck.COLLECTOR_HEALTH_KEY == f"{streams.stats_key()}:alive"
