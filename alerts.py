"""Read Clean decisions without changing the collector or its experiment hash."""
import fcntl
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.request import build_opener, HTTPRedirectHandler
from urllib.parse import urlencode
from urllib.error import HTTPError

from clean import DB, ROOT, NY, PLANS, STAKE, pnl, summary, log

TITLE = "clean b1\n"
ENV = Path.home() / "btc15-smart-bot/.env"


def config(path=ENV):
    keys = {}
    for line in path.read_text().splitlines():
        match = re.fullmatch(r"""\s*(?:export\s+)?TELEGRAM_(BOT_TOKEN|CHAT_ID|ENABLED)\s*=\s*['"]?([\w:@-]+)['"]?\s*(?:#.*)?""", line)
        if match:
            keys[match[1]] = match[2]
    if (not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", keys.get("BOT_TOKEN", ""))
            or not re.fullmatch(r"-?[0-9]+|@[A-Za-z0-9_]+", keys.get("CHAT_ID", ""))
            or keys.get("ENABLED","true").lower() not in ("1","yes","true","on")):
        raise SystemExit("Check TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID and TELEGRAM_ENABLED in paper .env")
    return keys["BOT_TOKEN"], keys["CHAT_ID"]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def send(credentials, body):
    token, chat = credentials
    data = urlencode(dict(chat_id=chat, text=TITLE + body)).encode()
    try:
        with build_opener(NoRedirect).open(
                "https://api.telegram.org/bot"+token+"/sendMessage", data, timeout=8) as r:
            if json.load(r).get("ok") is True:
                return 0
    except HTTPError as exc:
        log("Telegram HTTP", exc.code)
        if exc.code == 429:
            try:
                return max(5, int(json.load(exc)["parameters"]["retry_after"]))
            except Exception:
                pass
    except Exception as exc:
        log("Telegram unavailable", type(exc).__name__)
    return 60


def trade(d, result=None):
    buyers = [p for p in d["plans"] if d["plans"][p]=="PAPER_BUY"]
    if not buyers:
        return None
    c, o = d["final"], d["orange"]
    label = "🟢 PAPER BUY"
    if result in ("yes", "no"):
        value = pnl(d, result)
        label = ("✅ WIN" if value>0 else "🔴 LOSS" if value<0 else "BREAK EVEN")
        label += f" | PAPER {value:+.2f} USD gross"
    return "\n".join([label, d["ticker"], f'{c["side"]} | {c["route"]} | {c["seconds"]:.1f}s at entry',
        f'Ask {d["ask"]:.4f} | Stake ${STAKE} per plan',
        f'Score {c["score"]:.2f} | Distance ${c["distance"]:+.2f}',
        f'Orange nearest {o.get("nearest","?")} ({o["quality"]}) | Calm {d["calm"][-1]}',
        *([f'V5 360s | Dynamic ±${o.get("dynamic_width","?")} | Fixed ±$20']
          if "v5_dynamic" in d["plans"] else []),
        "Plans " + ", ".join(buyers)])


def enqueue(out, key, body):
    out.execute("INSERT OR IGNORE INTO queue(id,body) VALUES(?,?)", (key,body))


def setup(out, now):
    out.executescript("""
        CREATE TABLE IF NOT EXISTS queue(id TEXT PRIMARY KEY,body TEXT);
        CREATE TABLE IF NOT EXISTS meta(start REAL,day TEXT,cursor INTEGER);
    """)
    if not out.execute("SELECT 1 FROM meta").fetchone():
        with out:
            out.execute("INSERT INTO meta VALUES(?,?,0)",(now,datetime.fromtimestamp(now,NY).date().isoformat()))
            enqueue(out,"start","🟢 Clean V1 | PAPER ONLY\nNotifications enabled")


def poll(db, out, now):
    start, day, cursor = out.execute("SELECT * FROM meta").fetchone()
    # Leave the earliest unfinished row in the scan, even across restarts.
    records = db.execute("""SELECT rowid,state,event,result FROM study
        WHERE rowid>? ORDER BY rowid""",(cursor,)).fetchall()
    with out:
        advance = True
        for rid,state,raw,result in records:
            d = json.loads(raw)
            if state!="DONE" or (not result and d.get("checked",0)>=start and "PAPER_BUY" in d["plans"].values()):
                advance = False
            if advance:
                cursor = rid
            if state!="DONE" or d.get("checked",d.get("start",d["close"]))<start:
                continue
            k = d["ticker"]
            body = trade(d)
            if body:
                enqueue(out,k+"/buy",body)
                if result in ("yes","no"):
                    enqueue(out,k+"/final",trade(d,result))
            elif next(iter(d["plans"].values())).startswith(("UNKNOWN","INTERRUPTED","SKIP_OLD_QUOTE")):
                enqueue(out,k+"/issue","⚠️ PAPER data issue\n"+k+"\n"+next(iter(d["plans"].values())))
        out.execute("UPDATE meta SET cursor=?",(cursor,))
        midnight = datetime.fromisoformat(day).replace(tzinfo=NY)
        end = midnight + timedelta(days=1)
        if now >= end.timestamp()+600:
            rows = db.execute("""SELECT experiment,version,event,result,settled FROM study
                WHERE close>=? AND close<? AND state='DONE' ORDER BY close""",
                (max(start,midnight.timestamp()),end.timestamp())).fetchall()
            groups = {}
            for exp,v,raw,r,s in rows:
                d = json.loads(raw)
                if d.get("checked",0)>=start:
                    groups.setdefault((exp,v),[]).append((d,r,s))
            for (exp,v),items in groups.items():
                lines = [f"PAPER DAILY {day} ET | {exp} {v}", "By close | W/L/pending | gross USD"]
                for name in items[0][0]['plans']:
                    w,l,p,total,*_ = summary(items,name)
                    lines.append(f"{name} {w}/{l}/{p} {total:+.2f}")
                enqueue(out,day+exp+v,"\n".join(lines))
            out.execute("UPDATE meta SET day=?",(end.date().isoformat(),))


def deliver(out, credentials):
    row = out.execute("SELECT id,body FROM queue WHERE body IS NOT NULL ORDER BY rowid LIMIT 1").fetchone()
    if not row:
        return 0
    delay = send(credentials,row[1])
    if not delay:
        with out:
            out.execute("UPDATE queue SET body=NULL WHERE id=?",(row[0],))
        log("Telegram sent",row[0])
    return delay


def main():
    credentials = config()
    db = sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True,timeout=2)
    db.execute("SELECT state,event,result FROM study LIMIT 1").fetchone()
    if sys.argv[1:]==["check"]:
        print("Paper Telegram config and study readable. No message sent.")
        return
    if sys.argv[1:]!=["run"]:
        raise SystemExit("Use check or run")
    with (ROOT/"alerts.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        out = sqlite3.connect(ROOT/"alerts.sqlite3")
        setup(out,time.time())
        retry = 0
        while True:
            try:
                now = time.time()
                poll(db,out,now)
                if now>=retry:
                    retry = time.time()+deliver(out,credentials)
            except Exception as exc:
                log("Alert worker error",type(exc).__name__)
                time.sleep(20)
            time.sleep(3)


if __name__=="__main__":
    os.umask(0o077)
    main()
