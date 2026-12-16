"""웹 화면 서버 (표준 라이브러리만 사용).

실행: python -m ma_scanner.web [--port 8000] [--host 127.0.0.1]

API
  POST /api/scan              스캔 시작 -> {"id": ...}
  GET  /api/jobs/<id>         진행 상황/결과
  GET  /api/jobs/<id>/csv     결과 CSV
  GET  /api/chart?symbol=&tf=&fast=&slow=   종가+이평 차트 데이터
"""
from __future__ import annotations

import argparse
import io
import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pandas as pd

from ..service import run_scan
from ..sources import tradingview
from ..timeframes import parse_timeframe

STATIC = Path(__file__).parent / "static"
STATIC_TYPES = {".woff2": "font/woff2", ".css": "text/css; charset=utf-8",
                ".js": "text/javascript; charset=utf-8", ".txt": "text/plain; charset=utf-8",
                ".svg": "image/svg+xml", ".png": "image/png"}
JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
MAX_JOBS = 20


def _params(body: dict) -> SimpleNamespace:
    source = body.get("source", "auto")
    if source not in ("auto", "screen", "chart"):
        raise ValueError("source")
    markets = [m for m in body.get("market", ["KOSPI", "KOSDAQ"]) if m in tradingview.MARKETS]
    kind = body.get("kind", "golden")
    if kind not in ("golden", "dead", "both"):
        raise ValueError("kind")
    symbols = [s.strip() for s in body.get("symbols") or [] if s.strip()] or None
    top = int(body["top"]) if body.get("top") else None
    top_value = int(body["top_value"]) if body.get("top_value") else None
    return SimpleNamespace(
        source=source,
        timeframes=body.get("timeframes") or ["1d"],
        market=markets or ["KOSPI", "KOSDAQ"],
        symbols=symbols,
        top=top,
        top_value=top_value,
        include_etf=bool(body.get("include_etf")),
        fast=max(1, int(body.get("fast", 50))),
        slow=max(2, int(body.get("slow", 200))),
        lookback=max(1, min(int(body.get("lookback", 1)), 50)),
        kind=kind,
        confirmed=bool(body.get("confirmed")),
        us_session="regular" if body.get("us_extended") is False else "extended",
        workers=8,
    )


def _records(df: pd.DataFrame) -> list[dict]:
    out = []
    for r in df.to_dict("records"):
        t = r.get("cross_time")
        r["cross_time"] = None if t is None or pd.isna(t) else pd.Timestamp(t).isoformat()
        for k in ("close", "price", "fast_ma", "slow_ma", "value_traded"):
            v = r.get(k)
            r[k] = None if v is None or pd.isna(v) else float(v)
        r["bars_ago"] = int(r["bars_ago"])
        out.append(r)
    return out


def _start_job(args: SimpleNamespace) -> str:
    tfs = [parse_timeframe(t) for t in args.timeframes]
    job_id = uuid.uuid4().hex[:12]
    job = {
        "id": job_id, "status": "running", "done": 0, "total": 0,
        "message": "종목 목록을 불러오고 있어요", "started": time.time(),
        "params": vars(args) | {"timeframes": [t.key for t in tfs]},
        "results": None, "warnings": [], "df": None,
    }
    with JOBS_LOCK:
        if len(JOBS) >= MAX_JOBS:  # 오래된 작업 정리
            for k in sorted(JOBS, key=lambda k: JOBS[k]["started"])[: len(JOBS) - MAX_JOBS + 1]:
                JOBS.pop(k)
        JOBS[job_id] = job

    def progress(done: int, total: int) -> None:
        job["done"], job["total"] = done, total
        job["message"] = "시세를 확인하고 있어요"

    def log(msg: str) -> None:
        job["message"] = msg

    def run() -> None:
        try:
            df, warnings = run_scan(args, tfs, log=log, on_progress=progress)
            job["df"] = df
            job["results"] = _records(df)
            job["warnings"] = [w for w in warnings if not w.startswith("조회 실패")]
            fails = len(warnings) - len(job["warnings"])
            if fails:
                job["warnings"].append(f"{fails}건은 시세를 불러오지 못해 건너뛰었어요")
            job["status"] = "done"
        except Exception as e:  # noqa: BLE001
            job["status"] = "error"
            job["message"] = str(e)
        job["elapsed"] = round(time.time() - job["started"], 1)

    threading.Thread(target=run, daemon=True).start()
    return job_id


def _chart(q: dict) -> dict:
    code = q.get("code", [""])[0]
    symbol = q.get("symbol", [""])[0] or f"KRX:{code}"
    tf = parse_timeframe(q.get("tf", ["1d"])[0])
    fast = int(q.get("fast", ["50"])[0])
    slow = int(q.get("slow", ["200"])[0])
    show = 120
    bars = slow + show + 10
    us_ext = q.get("us_extended", ["1"])[0] != "0"
    df = tradingview.fetch_ohlcv(symbol, tf, bars, us_extended=us_ext)
    close = df["close"].astype(float)
    fm = close.rolling(fast).mean()
    sm = close.rolling(slow).mean()
    tail = slice(max(0, len(df) - show), len(df))
    fmt = "%m/%d %H:%M" if tf.is_intraday else "%Y/%m/%d"
    return {
        "t": [t.strftime(fmt) for t in df.index[tail]],
        "close": [None if pd.isna(v) else float(v) for v in close.iloc[tail]],
        "fast": [None if pd.isna(v) else round(float(v), 2) for v in fm.iloc[tail]],
        "slow": [None if pd.isna(v) else round(float(v), 2) for v in sm.iloc[tail]],
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "ma-scanner"

    def log_message(self, fmt, *a):  # 조용히
        pass

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        extra = dict(extra or {})
        self.send_header("Cache-Control", extra.pop("Cache-Control", "no-store"))
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _static(self, rel: str) -> None:
        """static/ 폴더 파일 제공 (폰트 등). 폴더 밖 경로는 거부."""
        base = STATIC.resolve()
        path = (base / rel).resolve()
        if base not in path.parents or not path.is_file():
            return self._json({"error": "not found"}, 404)
        ctype = STATIC_TYPES.get(path.suffix, "application/octet-stream")
        self._send(200, path.read_bytes(), ctype,
                   {"Cache-Control": "public, max-age=31536000, immutable"})

    def do_GET(self) -> None:  # noqa: N802
        u = urlparse(self.path)
        parts = [p for p in u.path.split("/") if p]
        try:
            if u.path in ("/", "/index.html"):
                self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif u.path.startswith("/static/"):
                return self._static(u.path[len("/static/"):])
            elif parts[:2] == ["api", "jobs"] and len(parts) >= 3:
                job = JOBS.get(parts[2])
                if not job:
                    return self._json({"error": "not found"}, 404)
                if len(parts) == 4 and parts[3] == "csv":
                    if job["df"] is None:
                        return self._json({"error": "not ready"}, 409)
                    buf = io.StringIO()
                    job["df"].to_csv(buf, index=False)
                    name = f"{job['params']['kind']}_cross_{time.strftime('%Y%m%d_%H%M')}.csv"
                    return self._send(200, ("﻿" + buf.getvalue()).encode(), "text/csv; charset=utf-8",
                                      {"Content-Disposition": f'attachment; filename="{name}"'})
                self._json({k: v for k, v in job.items() if k != "df"})
            elif u.path == "/api/chart":
                self._json(_chart(parse_qs(u.query)))
            else:
                self._json({"error": "not found"}, 404)
        except Exception as e:  # noqa: BLE001
            self._json({"error": str(e)}, 500)

    def do_POST(self) -> None:  # noqa: N802
        if urlparse(self.path).path != "/api/scan":
            return self._json({"error": "not found"}, 404)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            job_id = _start_job(_params(body))
            self._json({"id": job_id})
        except (ValueError, TypeError) as e:
            self._json({"error": f"잘못된 요청: {e}"}, 400)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="ma_scanner.web", description="골든크로스 스캐너 웹 화면")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    a = p.parse_args(argv)
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print(f"브라우저에서 열기: http://{a.host}:{a.port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0
