"""Tests voor prices.py (zonder Home Assistant)."""

import copy
from datetime import date, datetime, timedelta

import pytest

from custom_components.stroomvoorspeller.prices import TZ, next_interval, parse_feed


def test_parse_and_all_in_matches_site(feed_raw):
    feed = parse_feed(feed_raw)
    assert len(feed.hours) == 48
    markup = feed.suppliers["average"].markup_per_kwh
    for item, hour in zip(feed_raw["day_ahead"], feed.hours):
        # ha-v2.json rondt market en all_in af op 4 decimalen; de site rekent met 5.
        assert feed.all_in(hour, markup) == pytest.approx(item["all_in"], abs=0.00015)


def test_days_complete(feed_raw):
    feed = parse_feed(feed_raw)
    assert feed.day_complete(date(2026, 12, 16))
    assert feed.day_complete(date(2026, 12, 17))
    assert not feed.day_complete(date(2026, 12, 18))
    assert len(feed.hours_on(date(2026, 12, 17))) == 24


def test_hour_at(feed_raw):
    feed = parse_feed(feed_raw)
    moment = datetime(2026, 12, 17, 9, 30, tzinfo=TZ)
    hour = feed.hour_at(moment)
    assert hour is not None
    assert hour.start == datetime(2026, 12, 17, 9, 0, tzinfo=TZ)
    assert hour.market == pytest.approx(0.1885)
    assert feed.hour_at(datetime(2026, 12, 19, 9, 0, tzinfo=TZ)) is None


def test_next_year_tax(feed_raw):
    raw = copy.deepcopy(feed_raw)
    raw["day_ahead"] = [{"start": "2027-01-01T00:00:00+01:00", "market": 0.1, "level": "normal"}]
    raw["day_ahead_until"] = "2027-01-01T01:00:00+01:00"
    feed = parse_feed(raw)
    hour = feed.hours[0]
    assert feed.energy_tax(hour.start) == pytest.approx(0.088)
    assert feed.all_in(hour, 0.017) == pytest.approx(round((0.1 + 0.017 + 0.088) * 1.21, 5))


def test_supplier_list(feed_raw):
    feed = parse_feed(feed_raw)
    assert feed.suppliers["tibber"].markup_per_kwh == pytest.approx(0.01488)
    assert len(feed.suppliers) == len(feed_raw["tariffs"]["suppliers"])


def test_bad_feed():
    with pytest.raises(ValueError):
        parse_feed({"schema_version": 1})
    with pytest.raises(ValueError):
        parse_feed([])


def test_next_interval(feed_raw):
    feed = parse_feed(feed_raw)
    # 17 dec 13:00: morgen (18 dec) nog niet binnen -> elk kwartier.
    assert next_interval(datetime(2026, 12, 17, 13, 0, tzinfo=TZ), feed) == timedelta(minutes=15)
    # 16 dec 13:00: morgen (17 dec) al binnen -> elk uur.
    assert next_interval(datetime(2026, 12, 16, 13, 0, tzinfo=TZ), feed) == timedelta(hours=1)
    assert next_interval(datetime(2026, 12, 17, 10, 0, tzinfo=TZ), feed) == timedelta(hours=1)
    assert next_interval(datetime(2026, 12, 17, 15, 0, tzinfo=TZ), feed) == timedelta(hours=1)
