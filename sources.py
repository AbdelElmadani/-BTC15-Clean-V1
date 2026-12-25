"""Read existing EC2 feeds. Only public market data GET requests."""
import json, math, os, re, sqlite3, subprocess, time
from pathlib import Path
from urllib.request import urlopen
from contextlib import closing

HOME=Path.home()
CALM=HOME/"btc15-market-calm-shadow/market-calm.sqlite3"
SIGNALS=HOME/"btc15-coinbase-shadow/coinbase-hub-v1.sqlite3"
BASE="https://external-api.kalshi.com/trade-api/v2/markets/"
TICKER=re.compile(r"KXBTC15M-[0-9]{2}[A-Z]{3}[0-9]{6}-[0-9]{2}")


def read(path,sql,args=()):
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.15)) as db:
        db.execute("PRAGMA query_only=ON")
        return db.execute(sql,args).fetchall()


def cache_path():
    path=os.getenv("CLEAN_QUOTE_CACHE")
    if not path:
        cmd=["systemctl","--user","show","btc15-streak-worker.service","-p","ExecStart","--value"]
        out=subprocess.check_output(cmd,text=True,timeout=4)
        match=re.search(r"--quote-cache[= ]+([^ ;}]+)",out)
        if not match:
            raise ValueError("Set CLEAN_QUOTE_CACHE to the existing quote file")
        path=match[1]
    path=Path(path).expanduser()
    if not path.is_absolute():
        raise ValueError("Absolute quote path required")
    return path


def market(now):
    rows=read(CALM,"SELECT ticker,target,opened,closed FROM market_targets WHERE opened<=? AND closed>? LIMIT 2",(now,now))
    if len(rows)!=1:
        return None
    k,target,opened,close=rows[0]
    if not TICKER.fullmatch(k) or not 899<=close-opened<=901 or not 100<target<1e9:
        raise ValueError("market")
    return dict(ticker=k,target=target,opened=opened,close=close)


def quote(path,m):
    with path.open("rb") as f:
        q=json.loads(f.read(4097))
    now=time.time()
    if not (q["version"]==1 and q["ticker"]==m["ticker"] and q["status"] in ("open","active")
            and abs(q["target"]-m["target"])<=.011 and q["closed"]==m["close"]
            and q["opened"]==m["opened"] and 0<=now-q["requested"]<=1.5
            and q["requested"]<=q["received"]<=now<q["closed"]
            and 0<q["yes_ask"]<=1 and 0<q["no_ask"]<=1):
        raise ValueError("stale or mismatched quote")
    return q


def prices(at,seconds):
    rows=read(CALM,"SELECT ts,price FROM raw_prices WHERE ts BETWEEN ? AND ? ORDER BY ts LIMIT 5000",(at-seconds,at))
    if (not rows or len(rows)>=5000 or at-rows[-1][0]>3 or
            any(not 100<p<1e9 for _,p in rows)):
        raise ValueError("BRTI unavailable")
    return rows


def calm(m,at):
    try:
        r=read(CALM,"SELECT published,ticker,target,status FROM decisions WHERE version='market-calm-15m-v4' AND published<=? ORDER BY published DESC LIMIT 1",(at,))
        if r:
            t,k,p,s=r[0]
            if k==m["ticker"] and abs(p-m["target"])<=.011 and at-t<=3 and s in ("RED","GREEN"):
                return s
    except (sqlite3.Error,TypeError):
        pass
    return "UNKNOWN"


def signals(start,end):
    return read(SIGNALS,"SELECT published,signal,cb_move,lead,cb_age_ms,brti_age_ms FROM signals WHERE published BETWEEN ? AND ? ORDER BY published LIMIT 501",(start,end))


def get(k,book=False):
    if not TICKER.fullmatch(k):
        raise ValueError("ticker")
    with urlopen(BASE+k+("/orderbook?depth=20" if book else ""),timeout=.85) as f:
        return json.loads(f.read(524288))


def best(payload,side):
    book=payload.get("orderbook_fp") or payload.get("orderbook") or {}
    key="no" if side=="UP" else "yes"
    dollars=key+"_dollars" in book
    levels=book.get(key+"_dollars" if dollars else key) or []
    if not levels:
        return None,0
    bids=[(float(p)/(1 if dollars else 100),float(n)) for p,n in levels]
    if any(not 0<p<1 or not math.isfinite(n) or n<=0 for p,n in bids):
        raise ValueError("invalid book")
    bid,size=max(bids)
    return round(1-bid,6),size


def result(k):
    m=get(k)["market"]
    if m["ticker"]==k and m["status"]=="finalized" and m.get("result") in ("yes","no"):
        return m["result"]
