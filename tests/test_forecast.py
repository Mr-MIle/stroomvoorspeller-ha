"""Tests voor voorspelling, wachten-loont en negatieve perioden (v0.2)."""

import copy
from datetime import date, datetime

import pytest

from custom_components.stroomvoorspeller.prices import (
    TZ,
    WAIT_MARGIN,
    expected_day,
    forecast_days,
    next_negative_period,
    parse_feed,
    probable_negative_forecast,
    wait_signal,
)

NOW = datetime(2026, 12, 17, 9, 30, tzinfo=TZ)
MARKUP = 0.017


def test_forecast_parsed(feed_raw):
    feed = parse_feed(feed_raw)
    assert len(feed.forecast) == 144
    assert feed.forecast[0].start == datetime(2026, 12, 18, 0, 0, tzinfo=TZ)
    assert feed.forecast_model == "5.5"
    days = forecast_days(feed, MARKUP)
    assert [d["date"] for d in days][:2] == ["2026-12-18", "2026-12-19"]
    for d in days:
        assert d["hours"] == 24
        assert d["low"] <= d["average"] <= d["high"]


def test_forecast_unavailable(feed_raw):
    raw = copy.deepcopy(feed_raw)
    raw["forecast_info"]["available"] = False
    feed = parse_feed(raw)
    assert feed.forecast == []
    assert wait_signal(feed, NOW, MARKUP) is None


def test_expected_day(feed_raw):
    feed = parse_feed(feed_raw)
    known = expected_day(feed, date(2026, 12, 17), MARKUP)
    assert known["source"] == "day_ahead"
    hours = feed.hours_on(date(2026, 12, 17))
    assert known["average"] == pytest.approx(
        sum(feed.all_in(h, MARKUP) for h in hours) / 24, abs=1e-5
    )
    guess = expected_day(feed, date(2026, 12, 18), MARKUP)
    assert guess["source"] == "forecast"
    assert guess["low"] < guess["average"] < guess["high"]
    assert expected_day(feed, date(2026, 12, 30), MARKUP) is None


def test_wait_signal_real_data(feed_raw):
    feed = parse_feed(feed_raw)
    signal = wait_signal(feed, NOW, MARKUP)
    known = min((h for h in feed.hours if h.end > NOW), key=lambda h: h.market)
    cautious = min(h.high for h in feed.forecast)
    assert signal["wait"] is (cautious < known.market - WAIT_MARGIN)
    assert signal["best_known_start"] == known.start.isoformat()


def test_wait_signal_cheap_later(feed_raw):
    raw = copy.deepcopy(feed_raw)
    for item in raw["forecast"]:
        if item["start"].startswith("2026-12-20T03"):
            item.update(market=-0.02, low=-0.05, high=0.0)
    feed = parse_feed(raw)
    signal = wait_signal(feed, NOW, MARKUP)
    assert signal["wait"] is True
    assert signal["probably_cheaper_later"] is True
    assert signal["best_forecast_start"] == "2026-12-20T03:00:00+01:00"


def test_wait_signal_not_when_band_is_wide(feed_raw):
    raw = copy.deepcopy(feed_raw)
    for item in raw["forecast"]:
        item.update(market=0.05, low=0.0, high=0.5)
    feed = parse_feed(raw)
    signal = wait_signal(feed, NOW, MARKUP)
    assert signal["wait"] is False
    assert signal["probably_cheaper_later"] is True


def test_next_negative_period(feed_raw):
    raw = copy.deepcopy(feed_raw)
    for item in raw["day_ahead"]:
        if item["start"][:13] in ("2026-12-17T12", "2026-12-17T13", "2026-12-17T14"):
            item["market"] = -0.01
        if item["start"][:13] == "2026-12-17T20":
            item["market"] = -0.03
    feed = parse_feed(raw)
    period = next_negative_period(feed, NOW)
    assert period["start"] == datetime(2026, 12, 17, 12, 0, tzinfo=TZ)
    assert period["end"] == datetime(2026, 12, 17, 15, 0, tzinfo=TZ)
    assert period["hours"] == 3
    # Midden in de reeks: telt vanaf het lopende uur.
    period = next_negative_period(feed, datetime(2026, 12, 17, 13, 30, tzinfo=TZ))
    assert period["start"] == datetime(2026, 12, 17, 13, 0, tzinfo=TZ)
    # Na de eerste reeks: de volgende.
    period = next_negative_period(feed, datetime(2026, 12, 17, 16, 0, tzinfo=TZ))
    assert period["start"] == datetime(2026, 12, 17, 20, 0, tzinfo=TZ)
    assert period["lowest_market"] == pytest.approx(-0.03)
    assert next_negative_period(parse_feed(feed_raw), NOW) is None


def test_probable_negative(feed_raw):
    raw = copy.deepcopy(feed_raw)
    raw["forecast"][30]["p_negative"] = 0.7
    feed = parse_feed(raw)
    assert probable_negative_forecast(feed).start == feed.forecast[30].start
    assert probable_negative_forecast(parse_feed(feed_raw)) is None


def test_forecast_level_follows_site_rule(feed_raw):
    """De feed geeft vaste uren al een niveau; onze regel moet daar hetzelfde uit halen."""
    feed = parse_feed(feed_raw)
    seen = {feed.forecast_level(h) for h in feed.hours}
    assert len(seen) >= 2
    assert all(feed.forecast_level(h) == h.level for h in feed.hours)

    feed.week_average_all_in = None
    assert feed.forecast_level(feed.forecast[0]) is None
