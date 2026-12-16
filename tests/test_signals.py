import numpy as np
import pandas as pd
import pytest

from ma_scanner.signals import find_crosses
from ma_scanner.timeframes import parse_timeframe


def make(prices):
    idx = pd.date_range("2024-01-01", periods=len(prices), freq="D")
    return pd.DataFrame({"close": prices}, index=idx)


def test_golden_cross_on_last_bar():
    # 하락 후 급반등 -> 50선이 200선을 위로 돌파하는 시점 탐색
    prices = list(np.linspace(200, 100, 250)) + list(np.linspace(100, 300, 120))
    df = make(prices)
    f = df.close.rolling(50).mean()
    s = df.close.rolling(200).mean()
    d = f - s
    i = int(np.where((d.shift(1) <= 0) & (d > 0))[0][0])
    cut = df.iloc[: i + 1]
    sigs = find_crosses(cut, lookback=1)
    assert len(sigs) == 1 and sigs[0].kind == "golden" and sigs[0].bars_ago == 0
    # 3봉 뒤에서 lookback=3 이면 bars_ago=2... 로 잡혀야 함
    later = df.iloc[: i + 3]
    assert find_crosses(later, lookback=1) == []
    sigs = find_crosses(later, lookback=3)
    assert len(sigs) == 1 and sigs[0].bars_ago == 2


def test_dead_cross():
    prices = list(np.linspace(100, 200, 250)) + list(np.linspace(200, 50, 150))
    df = make(prices)
    sigs = find_crosses(df, lookback=400, kind="dead")
    assert len(sigs) == 1 and sigs[0].kind == "dead"
    assert find_crosses(df, lookback=400, kind="golden") == []


def test_not_enough_bars():
    assert find_crosses(make([1.0] * 150)) == []


@pytest.mark.parametrize(
    "text,key,tv,sfx",
    [("15m", "15m", "15", "|15"), ("1h", "60m", "60", "|60"), ("4h", "240m", "240", "|240"),
     ("1d", "1d", "1D", ""), ("1w", "1w", "1W", "|1W"), ("1M", "1M", "1M", "|1M")],
)
def test_timeframes(text, key, tv, sfx):
    tf = parse_timeframe(text)
    assert (tf.key, tf.tv_interval, tf.tv_suffix) == (key, tv, sfx)


def test_bad_timeframe():
    with pytest.raises(ValueError):
        parse_timeframe("7x")


def test_clean_name():
    from ma_scanner.sources.tradingview import clean_name
    assert clean_name("삼성전자보통주") == "삼성전자"
    assert clean_name("진도 보통주") == "진도"
    assert clean_name("삼성전자1우선주") == "삼성전자1우선주"


def test_ma_trend():
    import pandas as pd
    from ma_scanner.snapshot import ma_trend

    assert ma_trend(pd.Series(range(1, 300), dtype=float))[0] == "up"
    assert ma_trend(pd.Series(range(300, 1, -1), dtype=float))[0] == "down"
    assert ma_trend(pd.Series([1.0] * 250))[0] == "mix"
    assert ma_trend(pd.Series([1.0] * 50)) is None
