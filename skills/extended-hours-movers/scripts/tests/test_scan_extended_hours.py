"""Offline tests: every provider response is faked."""

import csv
import io
import json
import urllib.error
from datetime import date, datetime

import pytest
import scan_extended_hours as s

DAY = date(2026, 12, 21)  # a Monday
CLOSE = s.at(DAY, 16)
NOW = s.at(DAY, 19)


def bars(start, prices, step=300):
    first = int(start.timestamp())
    return [(first + i * step, p) for i, p in enumerate(prices)]


def series(points, price=100.0, market_time=CLOSE, previous=95.0):
    return {
        "meta": {
            "regularMarketPrice": price,
            "regularMarketTime": int(market_time.timestamp()),
            "chartPreviousClose": previous,
        },
        "points": points,
    }


def headline(title, when=None, count=1):
    return {
        "title": title,
        "source": "Wire",
        "url": "https://example.com/a",
        "time": when or s.at(DAY, 16, 5),
        "ticker_count": count,
    }


def judge(titles, move=8.0, **kwargs):
    news = [t if isinstance(t, dict) else headline(t) for t in titles]
    return s.judge_catalyst(news, move, s.at(DAY, 15), NOW, **kwargs)


# ---- the move


def test_sustained_trading_is_solid():
    data = series(bars(CLOSE, [106, 107, 108, 107, 108, 109, 108]))
    move = s.measure_move(data, s.post_window(data, NOW), 4, NOW)
    assert (move["tape"], move["move_pct"], move["support_bars"]) == ("SOLID", 8.0, 7)


def test_one_stray_print_is_not_a_move():
    data = series(bars(CLOSE, [100, 90]))
    assert s.measure_move(data, s.post_window(data, NOW), 4, NOW)["tape"] == "SINGLE_PRINT"


def test_two_prints_in_one_bar_count_once():
    data = series(bars(CLOSE, [90, 90], step=60))
    assert s.measure_move(data, s.post_window(data, NOW), 4, NOW)["support_bars"] == 1


def test_a_move_that_reverses_is_faded():
    data = series(bars(CLOSE, [108, 109, 108, 107, 106, 105, 101]))
    assert s.measure_move(data, s.post_window(data, NOW), 4, NOW)["tape"] == "FADED"


def test_early_session_needs_fewer_bars():
    now = s.at(DAY, 16, 16)
    data = series(bars(CLOSE, [106, 107, 108]))
    move = s.measure_move(data, s.post_window(data, now), 4, now)
    assert (move["required_bars"], move["tape"]) == (2, "SOLID")


def test_regular_session_bars_are_ignored():
    data = series(bars(s.at(DAY, 10), [120] * 10))
    assert s.measure_move(data, s.post_window(data, NOW), 4, NOW) is None


def test_early_close_starts_the_window_at_one_pm():
    window = s.post_window(
        series([], market_time=s.at(date(2026, 12, 24), 13)), NOW.replace(day=24)
    )
    assert window["start"].hour == 13


def test_mid_session_quote_is_not_a_close():
    quote = s.at(DAY, 14, 30)
    assert s.post_window(series([], market_time=quote), s.at(DAY, 14, 31)) is None


def test_premarket_base_is_last_close_before_the_open():
    tuesday = date(2026, 12, 22)
    assert s.pre_window(series([], price=100, market_time=CLOSE), tuesday)["base"] == 100
    opened = series([], price=110, market_time=s.at(tuesday, 11), previous=100)
    assert s.pre_window(opened, tuesday)["base"] == 100


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (s.at(DAY, 3, 59), "post"),
        (s.at(DAY, 4), "pre"),
        (s.at(DAY, 11), "pre"),
        (s.at(DAY, 16), "post"),
        (s.at(date(2026, 12, 20), 10), "post"),
    ],
)
def test_auto_session(moment, expected):
    assert s.resolve_session("auto", moment) == expected


# ---- the catalyst


@pytest.mark.parametrize(
    ("title", "label", "polarity"),
    [
        ("Acme raises full-year guidance after record demand", "GUIDANCE_RAISE", 1),
        ("Acme cuts fiscal 2027 outlook", "GUIDANCE_CUT", -1),
        ("Acme shares slide 10% after weak cloud outlook", "GUIDANCE_CUT", -1),
        ("Acme Q3 earnings beat estimates", "EARNINGS_BEAT", 1),
        ("Acme misses revenue estimates", "EARNINGS_MISS", -1),
        ("FDA approves Acme's lung drug", "FDA_POSITIVE", 1),
        ("Acme receives complete response letter", "FDA_NEGATIVE", -1),
        ("Acme's Phase 3 trial failed to meet its endpoint", "FDA_NEGATIVE", -1),
        ("Acme prices $200 million public offering", "OFFERING", -1),
        ("Acme Files $500 Million Shelf Registration", "OFFERING", -1),
        ("Ares Management to Acquire Acme for $11 per Unit in Cash", "DEAL", 1),
        ("Acme awarded U.S. Army contract", "CONTRACT", 1),
        ("Acme reports third quarter results", "EARNINGS_REPORT", 0),
        ("Broker upgrades Acme to buy", "ANALYST_UP", 1),
        ("Broker downgrades Acme", "ANALYST_DOWN", -1),
    ],
)
def test_headline_rules(title, label, polarity):
    found = s.classify_headline(title)
    assert (found[0], found[2]) == (label, polarity)


@pytest.mark.parametrize(
    "title",
    ["Why Acme Stock Popped on Wednesday", "Top Premarket Decliners", "Acme opens new office"],
)
def test_recaps_and_filler_are_not_catalysts(title):
    assert s.classify_headline(title) is None


def test_news_before_the_window_never_counts():
    assert judge([headline("FDA approves drug", s.at(DAY, 9))])["grade"] == "NONE"


def test_news_against_the_move_is_a_conflict_not_a_catalyst():
    result = judge(["Acme prices public offering of stock"], move=8)
    assert result["grade"] == "NONE"
    assert result["conflicting"]["label"] == "OFFERING"
    assert judge(["Acme prices public offering of stock"], move=-8)["label"] == "OFFERING"


def test_round_up_headlines_are_downgraded():
    assert judge([headline("FDA approves drug", count=8)])["grade"] == "MODERATE"


def test_earnings_date_is_a_fallback():
    due = s.parse_earnings("12/21/2026 4:30:00 PM")
    assert judge([], earnings=due)["label"] == "EARNINGS_SCHEDULED"
    assert judge([], earnings=s.parse_earnings("10/28/2026 8:30:00 AM"))["grade"] == "NONE"


# ---- the verdict


def verdict(tape="SOLID", titles=("Acme awarded Army contract",), dollars=5e6, move=8.0, **kw):
    return s.decide({"tape": tape, "move_pct": move}, judge(list(titles), move), dollars, 5e5, **kw)


def test_both_tests_must_pass():
    assert verdict()[0] == "PASS_BOTH"
    assert verdict(titles=())[0] == "MOVE_ONLY"
    assert verdict(tape="THIN")[0] == "CATALYST_ONLY"
    assert verdict(dollars=1000) == ("CATALYST_ONLY", ["LOW_EXTENDED_VOLUME"])
    assert verdict(tape="FADED")[0] == "REJECT"


def test_deals_spacs_and_mixed_news_are_kept_apart():
    assert verdict(titles=["Acme to be acquired by Bolt"], move=40.0)[0] == "BUYOUT"
    assert verdict(industry="Shell Companies")[0] == "BUYOUT"
    mixed = verdict(titles=["Acme awarded Army contract", "Acme prices public offering of stock"])
    assert mixed[0] == "CONFLICTED"


def test_missing_volume_is_flagged_not_assumed():
    assert verdict(dollars=None) == ("PASS_BOTH", ["VOLUME_NOT_AVAILABLE"])


# ---- end to end


HEADER = [
    "Ticker", "Company", "Sector", "Industry", "Market Cap", "Average Volume", "Price", "Change",
    "Volume", "Earnings Date", "After-Hours Close", "After-Hours Change", "News Time", "News URL",
    "News Title", "After-Hours Volume",
]  # fmt: skip


def finviz_csv(header=None):
    rows = [
        ["GOOD", "Good Co", "Tech", "Software", "900", "900", "100", "1%", "1", "", "108", "8.00%",
         "2026-12-21 16:05:00", "https://example.com/g", "Good raises guidance", "50000"],
        ["LONE", "Lone Co", "Tech", "Software", "900", "900", "100", "1%", "1", "", "90", "-10.00%",
         "", "", "", "100"],
        ["CALM", "Calm Co", "Tech", "Software", "900", "900", "100", "1%", "1", "", "100.1", "0.10%",
         "", "", "", "100"],
        ["TINY", "Tiny Co", "Tech", "Software", "9", "5", "100", "1%", "1", "", "150", "50.00%",
         "", "", "", "100"],
    ]  # fmt: skip
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header or HEADER)
    writer.writerows(row[: len(header or HEADER)] for row in rows)
    return out.getvalue()


def yahoo_result(points, **meta):
    return {
        "meta": series([], **meta)["meta"],
        "timestamp": [t for t, _ in points],
        "indicators": {"quote": [{"close": [p for _, p in points]}]},
    }


def fake_get(table=None, spark=None):
    charts = {"GOOD": [106, 107, 108, 108, 109, 108, 108], "LONE": [90]}

    def get(url):
        if "finviz" in url:
            return table or finviz_csv()
        if "/search" in url:
            return json.dumps({"news": []})
        if "/spark" in url:
            if spark is None:
                raise urllib.error.URLError("down")
            return json.dumps({"spark": {"result": spark}})
        symbol = url.split("/chart/")[1].split("?")[0]
        return json.dumps({"chart": {"result": [yahoo_result(bars(CLOSE, charts[symbol]))]}})

    return get


def args(*extra):
    return s.build_parser().parse_args(["--min-universe-rows", "1", *extra])


def test_post_scan_end_to_end():
    report = s.scan(args("--session", "post"), "k", NOW, fake_get())
    found = {m["symbol"]: m["verdict"] for m in report["movers"]}
    assert found == {"GOOD": "PASS_BOTH", "LONE": "REJECT"}
    assert report["movers"][0]["extended_dollar_volume"] == 5_400_000
    text = s.render(report)
    assert "[Good raises guidance](https://example.com/g)" in text
    assert "LONE (SINGLE_PRINT)" in text


def test_pre_scan_end_to_end():
    tuesday = date(2026, 12, 22)
    points = bars(s.at(tuesday, 7), [106, 107, 108, 108, 109, 108, 108])
    flat = bars(s.at(tuesday, 7), [100, 100])
    spark = [
        {"symbol": name, "response": [yahoo_result(p)]}
        for name, p in {"GOOD": points, "LONE": flat, "CALM": flat}.items()
    ]
    report = s.scan(args("--session", "pre"), "k", s.at(tuesday, 8), fake_get(spark=spark))
    assert [(m["symbol"], m["verdict"]) for m in report["movers"]] == [("GOOD", "PASS_BOTH")]
    assert report["session_date"] == "2026-12-22"


def test_provider_failures_are_errors_not_quiet_zero_results():
    with pytest.raises(s.ScanError, match="after-hours columns"):
        s.scan(args("--session", "post"), "k", NOW, fake_get(finviz_csv(HEADER[:10])))
    with pytest.raises(s.ScanError, match="priced"):
        s.scan(args("--session", "pre"), "k", NOW, fake_get())
    with pytest.raises(s.ScanError, match="partial scan"):
        s.scan(s.build_parser().parse_args(["--session", "post"]), "k", NOW, fake_get())


def test_key_never_leaks_in_errors():
    def get(url):
        raise urllib.error.HTTPError(url, 403, f"no {url}", {}, None)

    with pytest.raises(s.ScanError) as caught:
        s.fetch_finviz("SECRETKEY", get)
    assert "SECRETKEY" not in str(caught.value)
    assert "403" in str(caught.value)


def test_missing_key_exits_2(monkeypatch, capsys):
    monkeypatch.delenv("FINVIZ_API_KEY", raising=False)
    monkeypatch.delenv("FINVIZ_AUTH", raising=False)
    assert s.main([]) == 2
    assert "FINVIZ_API_KEY" in capsys.readouterr().err


def test_main_writes_reports(monkeypatch, tmp_path):
    monkeypatch.setenv("FINVIZ_API_KEY", "k")
    report = s.scan(args("--session", "post"), "k", NOW, fake_get())
    monkeypatch.setattr(s, "scan", lambda *a, **k: report)
    assert s.main(["--output-dir", str(tmp_path)]) == 0
    assert sorted(p.suffix for p in tmp_path.iterdir()) == [".json", ".md"]


def test_yahoo_news_requires_the_ticker_tag():
    stamp = int(datetime(2026, 12, 21, 16, 5, tzinfo=s.NY).timestamp())
    news = [
        {"title": "A", "relatedTickers": ["GOOD"], "providerPublishTime": stamp},
        {"title": "B", "relatedTickers": ["OTHER"], "providerPublishTime": stamp},
    ]
    found = s.fetch_yahoo_news("GOOD", lambda url: json.dumps({"news": news}))
    assert [n["title"] for n in found] == ["A"]
    assert s.fetch_yahoo_news("GOOD", lambda url: "not json") is None
