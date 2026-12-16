"""Tests voor goedkoopste blok en laadplan (v0.3)."""

from datetime import datetime, time

import pytest

from custom_components.stroomvoorspeller.prices import (
    TZ,
    charging_plan,
    cheapest_block,
    next_deadline,
    parse_feed,
)

MARKUP = 0.017


def t(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=TZ)


def test_next_deadline():
    assert next_deadline(t(16, 22, 30), time(7, 0)) == t(17, 7)
    assert next_deadline(t(17, 6, 0), time(7, 0)) == t(17, 7)
    assert next_deadline(t(17, 7, 0), time(7, 0)) == t(18, 7)


def test_block_wait_then_start(feed_raw):
    feed = parse_feed(feed_raw)
    # 02:00 + 03:00 op 17 dec is het goedkoopste paar vóór 07:00.
    result = cheapest_block(feed, t(16, 22, 30), 2, t(17, 7), MARKUP)
    assert result["status"] == "wait"
    assert result["start"] == t(17, 2).isoformat()
    assert result["end"] == t(17, 4).isoformat()
    assert result["prices_complete"] is True
    assert len(result["hours"]) == 2
    result = cheapest_block(feed, t(17, 2, 10), 2, t(17, 7), MARKUP)
    assert result["status"] == "start_now"
    assert result["start_now"] is True


def test_block_waits_for_tomorrow(feed_raw):
    feed = parse_feed(feed_raw)
    # Prijzen voor 18 dec zijn er nog niet: wachten.
    result = cheapest_block(feed, t(17, 10), 2, t(18, 7), MARKUP)
    assert result["prices_complete"] is False
    assert result["status"] == "wait"


def test_block_last_chance(feed_raw):
    feed = parse_feed(feed_raw)
    # 3 uur, klaar vóór 02:00, het is 23:10 en de prijzen na middernacht ontbreken.
    result = cheapest_block(feed, t(17, 23, 10), 3, t(18, 2), MARKUP)
    assert result["prices_complete"] is False
    assert result["status"] == "start_now"


def test_block_does_not_fit(feed_raw):
    feed = parse_feed(feed_raw)
    result = cheapest_block(feed, t(17, 21), 5, t(17, 23), MARKUP)
    assert result["status"] == "no_block"
    assert "start" not in result


def test_charging_plan(feed_raw):
    feed = parse_feed(feed_raw)
    plan = charging_plan(feed, t(16, 22, 30), 20, 11, t(17, 7), MARKUP)
    assert plan["hours_needed"] == 2
    assert plan["prices_complete"] is True
    assert [h["start"] for h in plan["hours"]] == [t(17, 2).isoformat(), t(17, 3).isoformat()]
    assert [h["kwh"] for h in plan["hours"]] == [11, 9]
    assert plan["charge_now"] is False
    expected = 11 * plan["hours"][0]["price"] + 9 * plan["hours"][1]["price"]
    assert plan["estimated_cost"] == pytest.approx(round(expected, 2))
    assert charging_plan(feed, t(17, 2, 30), 20, 11, t(17, 7), MARKUP)["charge_now"] is True


def test_charging_plan_incomplete(feed_raw):
    feed = parse_feed(feed_raw)
    plan = charging_plan(feed, t(17, 10), 20, 11, t(18, 7), MARKUP)
    assert plan["prices_complete"] is False
    assert plan["charge_now"] is False
    # Weinig tijd over: dan wel laden.
    plan = charging_plan(feed, t(17, 23, 5), 20, 11, t(18, 1), MARKUP)
    assert plan["charge_now"] is True


def test_charging_plan_not_enough_time(feed_raw):
    feed = parse_feed(feed_raw)
    plan = charging_plan(feed, t(17, 20), 60, 11, t(17, 23), MARKUP)
    assert plan["hours_needed"] == 6
    assert plan["enough_time"] is False
    assert len(plan["hours"]) == 3
