"""정기 스냅샷: 한국/미국 크로스 결과를 JSON 으로 저장 (claude.ai 페이지용).

python -m ma_scanner.snapshot --out site/data.json

담는 것
- 거래대금 상위 종목(나라별 --top-value, 기본 100): 시간대별 골든/데드크로스 (차트 시세로 직접 계산)
  분·시간봉·일봉은 최근 5거래일, 주·월봉은 지금 봉. 행마다 d = 며칠 전 거래일(0 = 마지막 거래일)
- 같은 종목의 '마지막 봉' 크로스를 스캐너 API로 한 번 더 확인 (차트 계산 실패 대비)
- 결과 종목마다 최근 120봉 종가/50선/200선 (상세 차트용) -> 같은 폴더의 charts-<tf>.json
- 종목마다 나라별 거래대금 순위(vt_rank) -> 페이지에서 'N위 안' 필터
- 회사 로고 SVG -> 같은 폴더의 logos.json ({logoid: svg}). 종목에는 logo(=logoid)만 둔다
- 거래대금 상위 종목의 시간대별 이평 배열(trend): 50선 > 200선 정배열(up),
  50선 < 200선 역배열(down)
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import pandas as pd

from .signals import find_crosses
from .sources import tradingview
from .timeframes import parse_timeframe

COUNTRIES = {"korea": ["KOSPI", "KOSDAQ"], "america": ["NASDAQ", "NYSE"]}
CHART_BARS = 120
TREND_MAS = (50, 200)
DAYS = 5   # 신호를 담는 기간: 최근 5거래일 (페이지에서 오늘/3일/5일로 거름)


def _country(sym: str) -> str:
    return "korea" if sym.startswith("KRX:") else "america"


def _trade_date(ts, country: str):
    """봉 시각 -> 거래일. 미국 24시간 세션은 저녁 8시(ET)부터 다음 거래일이다."""
    ts = pd.Timestamp(ts)
    if country == "america":
        ts = ts + pd.Timedelta(hours=4)
    return ts.date()


TZ = {"korea": "Asia/Seoul", "america": "America/New_York"}
# 비교용 지수. 한국은 지수 자체(정규장), 미국은 종목과 같은 24시간 기준이 되도록
# 지수를 따라가는 ETF 로 본다 (지수 자체는 정규장 값만 있다)
INDEXES = [("KRX:KOSPI", "코스피", "KR", "regular"), ("KRX:KOSDAQ", "코스닥", "KR", "regular"),
           ("AMEX:SPY", "S&P 500 (SPY)", "US", "24h"), ("NASDAQ:QQQ", "나스닥 100 (QQQ)", "US", "24h")]


def build_indexes(tfs, slow: int, workers: int) -> list[dict]:
    """지수별 시간대 이평 배열(50/200)과 일봉 등락률"""
    out = {sym: {"symbol": sym, "name": name, "region": region, "session": ses, "tr": {},
                 "price": None, "chg": None} for sym, name, region, ses in INDEXES}

    def job(sym, tf):
        ses = out[sym]["session"] if tf.is_intraday else "regular"
        return sym, tf, tradingview.fetch_ohlcv(sym, tf, slow + 20, session=ses)

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for fut in as_completed([ex.submit(job, s, t) for s, *_ in INDEXES for t in tfs]):
            try:
                sym, tf, df = fut.result()
            except Exception:  # noqa: BLE001
                continue
            close = df["close"].astype(float)
            t = ma_trend(close)
            if t:
                out[sym]["tr"][tf.key] = [t[0], *[_num(v, 4) for v in t[1]], _num(close.iloc[-1])]
            if tf.key == "1d" and len(close) >= 2:
                out[sym]["price"] = _num(close.iloc[-1])
                out[sym]["chg"] = _num((close.iloc[-1] / close.iloc[-2] - 1) * 100, 2)
    return list(out.values())


def _epoch(ts, country: str) -> int:
    """거래소 현지 시각(타임존 없음) -> 유닉스 초"""
    return int(pd.Timestamp(ts).tz_localize(TZ[country]).timestamp())


def _bars_needed(tf, slow: int, lookback: int) -> int:
    """분·시간봉은 최근 DAYS+1일 치(하루 24시간 기준)를 덮을 만큼, 그 밖은 lookback 봉."""
    if tf.is_intraday:
        return min(5000, slow + CHART_BARS + math.ceil((DAYS + 1) * 1440 / tf.minutes))
    return slow + lookback + CHART_BARS


def _num(v, nd=4):
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, nd)


def _to_kst(idx, country: str):
    """거래소 현지 시각 -> 한국 시각 (타임존 없음)"""
    if country == "korea":
        return idx
    return (pd.DatetimeIndex(idx).tz_localize(TZ[country], ambiguous="NaT", nonexistent="NaT")
            .tz_convert("Asia/Seoul").tz_localize(None))


def _series(df: pd.DataFrame, fast: int, slow: int, intraday: bool, country: str = "korea") -> dict:
    """상세 차트용. 분·시간봉 시각은 한국 시간으로."""
    close = df["close"].astype(float)
    fm = close.rolling(fast).mean()
    sm = close.rolling(slow).mean()
    tail = slice(max(0, len(df) - CHART_BARS), len(df))
    fmt = "%m/%d %H:%M" if intraday else "%Y/%m/%d"
    idx = _to_kst(df.index[tail], country) if intraday else df.index[tail]
    return {
        "t": ["" if pd.isna(t) else t.strftime(fmt) for t in idx],
        "c": [_num(v) for v in close.iloc[tail]],
        "f": [_num(v) for v in fm.iloc[tail]],
        "s": [_num(v) for v in sm.iloc[tail]],
    }


def ma_trend(close: pd.Series, mas=TREND_MAS):
    """마지막 봉 기준 이평 배열. 반환: (state, [ma...]) / 데이터가 모자라면 None"""
    if len(close) < max(mas):
        return None
    vals = [float(close.iloc[-n:].mean()) for n in mas]
    if all(a > b for a, b in zip(vals, vals[1:])):
        state = "up"
    elif all(a < b for a, b in zip(vals, vals[1:])):
        state = "down"
    else:
        state = "mix"
    return state, vals


def build(tfs, top_value: int, lookback: int, fast: int, slow: int, workers: int,
          log=print) -> dict:
    t0 = time.time()
    # 1) 종목 목록 + 나라별 거래대금 순위
    unis = []
    for country, markets in COUNTRIES.items():
        u = tradingview.list_symbols(country)
        u = u[u["market"].isin(markets)].copy()
        u = u.sort_values("value_traded", ascending=False, na_position="last")
        u["vt_rank"] = range(1, len(u) + 1)
        u["country"] = country
        unis.append(u)
        log(f"{country}: {len(u)}종목")
    uni = pd.concat(unis, ignore_index=True).set_index("symbol")
    top = uni[uni["vt_rank"] <= top_value]

    rows: dict[tuple, dict] = {}
    charts: dict[str, dict] = {}
    trend: dict[str, dict] = {}   # sym -> {tf: [state, ma50, ma200, close]}
    daily: dict[str, tuple] = {}  # sym -> (종가, 전일 대비 %)
    cal: dict[str, set] = {c: set() for c in COUNTRIES}  # 나라별 거래일 (받은 봉에서 모음)
    last_ts: dict[str, int] = {c: 0 for c in COUNTRIES}   # 나라별 마지막 분봉 시각 (시간 단위 필터 기준)
    min_intraday = min((t.minutes for t in tfs if t.is_intraday), default=0)

    def add(sym, tf, sig_kind, bars_ago, cross_time, close, price, fm, sm, src):
        key = (sym, tf.key, sig_kind, bars_ago)
        if key in rows:
            return
        info = uni.loc[sym]
        rows[key] = {
            "symbol": sym, "code": info["code"], "name": info["name"],
            "market": info["market"], "currency": info["currency"],
            "vt": _num(info["value_traded"], 0), "rank": int(info["vt_rank"]),
            "logo": info["logoid"] if isinstance(info["logoid"], str) else None, "tf": tf.key, "signal": sig_kind, "ago": int(bars_ago),
            "at": None if cross_time is None or pd.isna(cross_time) else
            pd.Timestamp(cross_time).isoformat(),
            "close": _num(close), "price": _num(price),
            "fast": _num(fm, 2), "slow": _num(sm, 2), "src": src,
        }

    # 2) 거래대금 상위: 차트 시세로 최근 N봉 계산
    jobs = [(sym, tf) for sym in top.index for tf in tfs]
    log(f"차트 계산: {len(top)}종목 x {len(tfs)}개 = {len(jobs)}건")

    def work(sym, tf):
        df = tradingview.fetch_ohlcv(sym, tf, _bars_needed(tf, slow, lookback))
        return sym, tf, df

    fails = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(work, s, t) for s, t in jobs]
        for i, fut in enumerate(as_completed(futs), 1):
            if i % 300 == 0:
                log(f"  {i}/{len(jobs)}")
            try:
                sym, tf, df = fut.result()
            except Exception:  # noqa: BLE001
                fails += 1
                continue
            close = df["close"].astype(float)
            if len(close):
                t = ma_trend(close)
                if t:
                    trend.setdefault(sym, {})[tf.key] = [t[0], *[_num(v, 4) for v in t[1]],
                                                         _num(close.iloc[-1])]
                if tf.key == "1d" and len(close) >= 2:
                    daily[sym] = (_num(close.iloc[-1]), _num((close.iloc[-1] / close.iloc[-2] - 1) * 100, 2))
            if tf.is_intraday or tf.key == "1d":
                c = _country(sym)
                cal[c].update(_trade_date(t, c) for t in df.index[-(DAYS + 2) * 300:])
                if tf.minutes == min_intraday and len(df):
                    last_ts[c] = max(last_ts[c], _epoch(df.index[-1], c) + tf.minutes * 60)
            if len(df) < slow + 1:
                continue
            sigs = find_crosses(df, fast, slow, len(df) if tf.is_intraday else lookback, "both")
            if not sigs:
                continue
            price = float(df["close"].iloc[-1])
            for s in sigs:
                add(sym, tf, s.kind, s.bars_ago, s.cross_time, s.close, price,
                    s.fast_ma, s.slow_ma, "chart")
            charts[f"{sym}|{tf.key}"] = _series(df, fast, slow, tf.is_intraday, _country(sym))

    # 3) 전 종목: 마지막 봉 크로스 (스캐너 API)
    #    스캐너의 분·시간봉 이평은 정규장 기준이라, 야간·연장거래로 계산하는 미국 분·시간봉은 건너뜀
    for tf in tfs:
        for country in COUNTRIES:
            if country == "america" and tf.is_intraday:
                continue
            hit = tradingview.screen_cross(country, tf, fast, slow, "both")
            hit = hit[hit["symbol"].isin(top.index)]  # 거래대금 상위 종목만
            for r in hit.itertuples(index=False):
                add(r.symbol, tf, r.signal, 0, None, r.close, r.price,
                    r.fast_ma, r.slow_ma, "screen")
    # 며칠 전 거래일인지(d) 매기고, 최근 DAYS거래일 밖은 버린다
    days = {c: sorted(v) for c, v in cal.items()}
    tf_map = {t.key: t for t in tfs}
    for key in list(rows):
        r = rows[key]
        tf = tf_map[r["tf"]]
        if r["at"] is None or r["ago"] == 0:
            d = 0   # 지금 봉 (스캐너 결과 포함)
        elif tf.is_intraday or tf.key == "1d":
            c = _country(r["symbol"])
            dt = _trade_date(r["at"], c)
            d = sum(1 for x in days[c] if x > dt)
        else:
            d = DAYS  # 주·월봉은 지금 봉만
        if d >= DAYS:
            del rows[key]
        else:
            r["d"] = d
            # 봉이 끝나는 시각 (유닉스 초). 지금 봉/시각 없음은 None
            if r["at"] is not None and tf.is_intraday:
                c = _country(r["symbol"])
                r["ts"] = _epoch(r["at"], c) + tf.minutes * 60
                if c != "korea":  # 화면에는 한국 시간으로
                    r["kst"] = pd.Timestamp(r["ts"] - tf.minutes * 60, unit="s", tz="UTC") \
                        .tz_convert("Asia/Seoul").tz_localize(None).isoformat()
    log(f"결과 {len(rows)}건")

    # 4) 스캐너로만 잡힌 종목의 상세 차트
    need = {(r["symbol"], r["tf"]) for r in rows.values()
            if f"{r['symbol']}|{r['tf']}" not in charts}
    keep = {f"{r['symbol']}|{r['tf']}" for r in rows.values()}
    charts = {k: v for k, v in charts.items() if k in keep}

    def chart_job(sym, tfk):
        tf = tf_map[tfk]
        df = tradingview.fetch_ohlcv(sym, tf, slow + CHART_BARS)
        return sym, tfk, _series(df, fast, slow, tf.is_intraday, _country(sym))

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for fut in as_completed([ex.submit(chart_job, s, t) for s, t in need]):
            try:
                sym, tfk, ser = fut.result()
                charts[f"{sym}|{tfk}"] = ser
            except Exception:  # noqa: BLE001
                fails += 1

    return {
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "elapsed": round(time.time() - t0, 1),
        "params": {"timeframes": [t.key for t in tfs], "top_value": top_value,
                   "lookback": lookback, "days": DAYS, "fast": fast, "slow": slow, "us_session": tradingview.DEFAULT_US_SESSION,
                   "counts": {c: int((uni["country"] == c).sum()) for c in COUNTRIES},
                   # 나라별 최근 거래일 (마지막이 '오늘')
                   "last_ts": last_ts,
                   "trade_days": {c: [x.isoformat() for x in v[-DAYS:]] for c, v in days.items()}},
        "fails": fails,
        "rows": list(rows.values()),
        "charts": charts,
        "trend_mas": list(TREND_MAS),
        "indexes": build_indexes(tfs, slow, workers),
        "stocks": [{
            "symbol": sym, "code": info["code"], "name": info["name"], "market": info["market"],
            "currency": info["currency"], "vt": _num(info["value_traded"], 0),
            "logo": info["logoid"] if isinstance(info["logoid"], str) else None,
            "rank": int(info["vt_rank"]),
            "price": daily.get(sym, (None, None))[0] if sym in daily else
            next((v[-1] for v in trend.get(sym, {}).values()), None),
            "chg": daily.get(sym, (None, None))[1],
            "tr": trend.get(sym, {}),
        } for sym, info in top.iterrows()],
    }


def fetch_logos(data: dict, workers: int, log=print) -> dict:
    """결과·추세 종목에 쓰인 로고만 받는다."""
    ids = sorted({r["logo"] for r in data["rows"] + data.get("stocks", []) if r.get("logo")})
    logos: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(tradingview.fetch_logo, i): i for i in ids}
        for fut in as_completed(futs):
            try:
                svg = fut.result()
            except Exception:  # noqa: BLE001
                svg = None
            if svg:
                logos[futs[fut]] = svg
    log(f"로고 {len(logos)}/{len(ids)}개")
    return logos


def _write_json(path: str, obj) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="ma_scanner.snapshot")
    p.add_argument("--out", default="site/data.json")
    p.add_argument("-t", "--timeframes", nargs="+", default=["5m", "15m", "30m", "60m", "240m", "1d", "1w"])
    p.add_argument("--top-value", type=int, default=100)
    p.add_argument("-l", "--lookback", type=int, default=10)
    p.add_argument("--fast", type=int, default=50)
    p.add_argument("--slow", type=int, default=200)
    p.add_argument("-w", "--workers", type=int, default=12)
    p.add_argument("--no-logos", action="store_true", help="회사 로고(logos.json)를 받지 않음")
    a = p.parse_args(argv)
    tfs = [parse_timeframe(t) for t in a.timeframes]
    log = lambda m: print(m, file=sys.stderr, flush=True)  # noqa: E731
    data = build(tfs, a.top_value, a.lookback, a.fast, a.slow, a.workers, log)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    if not a.no_logos:
        logo_path = os.path.join(os.path.dirname(a.out) or ".", "logos.json")
        _write_json(logo_path, fetch_logos(data, a.workers, log))
        log(f"저장: {logo_path} ({os.path.getsize(logo_path)/1024:.0f} KB)")
    # 상세 차트는 종목을 열 때만 쓰니 시간대별 파일로 따로 (charts-<tf>.json)
    charts = data.pop("charts")
    for tf in tfs:
        part = {k: v for k, v in charts.items() if k.endswith("|" + tf.key)}
        path = os.path.join(os.path.dirname(a.out) or ".", f"charts-{tf.key}.json")
        _write_json(path, part)
        log(f"저장: {path} ({os.path.getsize(path)/1024:.0f} KB)")
    _write_json(a.out, data)
    log(f"저장: {a.out} ({os.path.getsize(a.out)/1024:.0f} KB, {data['elapsed']}초, 실패 {data['fails']}건)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
