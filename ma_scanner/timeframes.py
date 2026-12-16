"""시간대(타임프레임) 표기 통일.

사용자 입력: 1m 3m 5m 10m 15m 30m 60m(=1h) 120m(=2h) 240m(=4h) 1d 1w 1M
"""
from __future__ import annotations

from dataclasses import dataclass

ALIASES = {
    "1h": "60m",
    "2h": "120m",
    "4h": "240m",
    "d": "1d",
    "day": "1d",
    "w": "1w",
    "week": "1w",
    "month": "1M",
    "1mo": "1M",
}


@dataclass(frozen=True)
class Timeframe:
    key: str          # 정규화된 키: "15m", "1d", "1w", "1M"
    minutes: int | None  # 분봉이면 분 단위, 아니면 None

    @property
    def is_intraday(self) -> bool:
        return self.minutes is not None

    # 트레이딩뷰 차트 인터벌 ("15", "60", "1D", "1W", "1M")
    @property
    def tv_interval(self) -> str:
        if self.minutes is not None:
            return str(self.minutes)
        return {"1d": "1D", "1w": "1W", "1M": "1M"}[self.key]

    # 트레이딩뷰 스캐너 컬럼 접미사 ("|15", "", "|1W")
    @property
    def tv_suffix(self) -> str:
        if self.key == "1d":
            return ""
        return "|" + self.tv_interval

    def __str__(self) -> str:
        return self.key


def parse_timeframe(text: str) -> Timeframe:
    raw = text.strip()
    key = ALIASES.get(raw, ALIASES.get(raw.lower(), raw))
    if key == "1M":
        return Timeframe("1M", None)
    key_l = key.lower()
    if key_l in ("1d", "1w"):
        return Timeframe(key_l, None)
    if key_l.endswith("m") and key_l[:-1].isdigit():
        mins = int(key_l[:-1])
        if mins <= 0:
            raise ValueError(f"잘못된 시간대: {text}")
        return Timeframe(f"{mins}m", mins)
    raise ValueError(
        f"알 수 없는 시간대: {text} (예: 5m 15m 30m 60m 240m 1d 1w 1M)"
    )
