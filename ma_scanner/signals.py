"""이동평균 골든크로스 / 데드크로스 판정."""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass
class CrossSignal:
    kind: str            # "golden" | "dead"
    cross_time: pd.Timestamp
    bars_ago: int        # 0 = 가장 최근 봉에서 발생
    close: float
    fast_ma: float
    slow_ma: float


def find_crosses(
    df: pd.DataFrame,
    fast: int = 50,
    slow: int = 200,
    lookback: int = 1,
    kind: str = "golden",
) -> list[CrossSignal]:
    """최근 `lookback`개 봉 안에서 발생한 크로스를 찾는다.

    df: index=시간(오름차순), 'close' 컬럼 필수.
    골든크로스: 직전 봉 fast <= slow 이고 현재 봉 fast > slow.
    데드크로스: 직전 봉 fast >= slow 이고 현재 봉 fast < slow.
    """
    if kind not in ("golden", "dead", "both"):
        raise ValueError(kind)
    close = df["close"].astype(float)
    if len(close) < slow + 1:
        return []
    f = close.rolling(fast).mean()
    s = close.rolling(slow).mean()
    diff = f - s
    prev = diff.shift(1)

    golden = (prev <= 0) & (diff > 0)
    dead = (prev >= 0) & (diff < 0)

    n = len(df)
    start = max(n - lookback, slow)  # slow MA가 유효한 직전 봉이 있어야 함
    out: list[CrossSignal] = []
    for i in range(start, n):
        if pd.isna(prev.iloc[i]) or pd.isna(diff.iloc[i]):
            continue
        hit = None
        if kind in ("golden", "both") and golden.iloc[i]:
            hit = "golden"
        elif kind in ("dead", "both") and dead.iloc[i]:
            hit = "dead"
        if hit:
            out.append(
                CrossSignal(
                    kind=hit,
                    cross_time=df.index[i],
                    bars_ago=n - 1 - i,
                    close=float(close.iloc[i]),
                    fast_ma=float(f.iloc[i]),
                    slow_ma=float(s.iloc[i]),
                )
            )
    return out
