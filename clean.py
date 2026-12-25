"""BTC15 Clean V1. Independent paper observer with durable, paired cohorts."""
import argparse, csv, fcntl, hashlib, json, os, sqlite3, time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import sources as src
from strategy import STAKE, PLANS, WINDOW, candidate, brake, orange, warning, decide

ROOT=Path.home()/"btc15-clean-state"
DB=ROOT/"study.sqlite3"
NY=ZoneInfo("America/New_York")
VERSION=hashlib.sha256(b"".join(Path(__file__).with_name(f).read_bytes()
    for f in ("strategy.py","sources.py","clean.py"))).hexdigest()[:12]


def log(*args):
    print(datetime.now(NY).isoformat(timespec="seconds"),*args,flush=True)


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS study(
        ticker TEXT PRIMARY KEY, experiment TEXT, version TEXT, close REAL,
        state TEXT, event TEXT, result TEXT, settled REAL, retry REAL DEFAULT 0)""")


def claim(db,m,experiment):
    with db:
        return db.execute("INSERT OR IGNORE INTO study(ticker,experiment,version,close,state,event) VALUES(?,?,?,?,?,?)",
            (m["ticker"],experiment,VERSION,m["close"],"WAIT",json.dumps(m))).rowcount


def save(db,d,state):
    payload=json.dumps(d,allow_nan=False,separators=(",",":"))
    with db:
        db.execute("UPDATE study SET state=?,event=? WHERE ticker=?",(state,payload,d["ticker"]))


def finish(db,d,reason=None):
    if reason:
        d["failure"]=reason
    d["plans"]={name:decide(d,name) for name in PLANS}
    # A restart may finalize a WAIT/REVIEW record from the previous release.
    if reason in ("SKIP_CHANGED_RUN","INTERRUPTED","NO_REVIEW"):
        old=db.execute("SELECT version FROM study WHERE ticker=?",(d["ticker"],)).fetchone()
        if old and old[0]=="9ae2a6685482":
            d["plans"]=dict.fromkeys(("clean_v2","clean_v4c",*PLANS[2:]),reason)
    save(db,d,"DONE")
    log(d["ticker"],*list(d["plans"].values())[:2])


def review(db,d,path):
    start=d["start"]
    side=d["initial"]["side"]
    if d["initial"]["seconds"]<=15 or not .5<=d["initial_ask"]<1:
        return finish(db,d,"SKIP_REVIEW_GUARD")
    time.sleep(max(0,start+5-time.time()))
    # Collect depth even on warnings, so the comparison has an independent book.
    d["book_request"]=time.time()
    book=src.get(d["ticker"],book=True)
    d["book_received"]=time.time()
    ask,size=src.best(book,side)
    d.update(ask=ask,depth=size)
    q=src.quote(path,d)
    at=time.time()
    if q["received"]<start:
        return finish(db,d,"SKIP_OLD_QUOTE")
    d.update(checked=at,elapsed=at-start,quote_received=q["received"])
    if not 5<=at-start<=6.25 or d["book_request"]<start+5 or at-d["book_received"]>.35:
        return finish(db,d,"SKIP_TIMING")
    rows=src.prices(at,WINDOW+2)
    signals=src.signals(start,at)
    d["warning"]=warning(signals,start,at,side)
    d["calm"].append(src.calm(d,at))
    final=candidate(rows[-1][1],d["target"],d["close"]-at)
    d.update(final=final,prices=rows,signals=signals,book=book)
    if not final or final["seconds"]<=10:
        return finish(db,d,"SKIP_ENTRY_TIME")
    d["orange"]=orange(rows,at,d["target"],final["route"])
    if not ask or not .50<=ask<1:
        return finish(db,d,"SKIP_ASK" if ask else "SKIP_NO_DEPTH")
    d["brakes"].append(brake(final,ask,rows))
    if size*ask+1e-8<STAKE:
        return finish(db,d,"SKIP_NO_DEPTH")
    if side!=final["side"] or not final["qualifies"]:
        return finish(db,d,"SKIP_RECHECK")
    if time.time()>min(start+6.25,at+.35,d["close"]-10):
        return finish(db,d,"SKIP_TIMING")
    finish(db,d)


def tick(db,m,path,exp,started):
    exists=db.execute("SELECT state FROM study WHERE ticker=?",(m["ticker"],)).fetchone()
    if exists and exists[0]!="WAIT":
        return
    if not exists and claim(db,m,exp) and m["opened"]<started:
        finish(db,m,"SKIP_STARTUP")
        return
    state,run,v=db.execute("SELECT state,experiment,version FROM study WHERE ticker=?",(m["ticker"],)).fetchone()
    if state!="WAIT":
        return
    if (run,v)!=(exp,VERSION):
        return finish(db,m,"SKIP_CHANGED_RUN")
    left=m["close"]-time.time()
    if left>450:
        return
    if left<=15:
        return finish(db,m,"NO_REVIEW")
    q=src.quote(path,m)
    start=time.time()
    rows=src.prices(start,63)
    first=candidate(rows[-1][1],m["target"],m["close"]-start)
    if not first or not first["qualifies"]:
        return "observed"
    ask=q["yes_ask" if first["side"]=="UP" else "no_ask"]
    d=dict(m,start=start,initial=first,initial_ask=ask,initial_rows=rows,quote=q,
           brakes=[brake(first,ask,rows)],calm=[src.calm(m,start)])
    save(db,d,"REVIEW")
    try:
        review(db,d,path)
    except Exception as exc:
        log("review unavailable",type(exc).__name__)
        finish(db,d,"UNKNOWN_"+type(exc).__name__)


def settle(db,now):
    row=db.execute("""SELECT ticker FROM study WHERE state='DONE' AND result IS NULL
        AND close<=? AND retry<=? AND event LIKE '%"initial"%'
        ORDER BY retry,close LIMIT 1""",(now-3,now)).fetchone()
    if not row:
        return
    k=row[0]
    with db:
        db.execute("UPDATE study SET retry=? WHERE ticker=?",(now+120,k))
    result=src.result(k)
    if result:
        with db:
            db.execute("UPDATE study SET result=?,settled=? WHERE ticker=?",(result,time.time(),k))
        log(k,"final",result)


def recover(db,now):
    for state,payload in db.execute("SELECT state,event FROM study WHERE state='REVIEW' OR (state='WAIT' AND close<=?)",(now,)).fetchall():
        finish(db,json.loads(payload),"INTERRUPTED" if state=="REVIEW" else "NO_REVIEW")


def run(exp):
    path=src.cache_path()
    ROOT.mkdir(mode=0o700,exist_ok=True)
    with (ROOT/"observer.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        db=sqlite3.connect(DB)
        init(db)
        started=time.time()
        recover(db,started)
        log("PAPER ONLY",exp,VERSION)
        next_settle=next_log=0
        last_good=0
        last_issue="none"
        while True:
            now=time.time()
            try:
                m=src.market(now)
                if m:
                    if tick(db,m,path,exp,started)=="observed":
                        last_good=now
                if now>=next_settle:
                    next_settle=now+15
                    recover(db,now)
                    settle(db,now)
                if now>=next_log:
                    log("heartbeat",m["ticker"] if m else "WAIT_MARKET","last_monitor_tick",last_good,"last_issue",last_issue)
                    next_log=now+60
            except Exception as exc:
                last_issue=type(exc).__name__
                if now>=next_log:
                    log("waiting",type(exc).__name__,str(exc)[:120])
                    next_log=now+30
            time.sleep(.5)


def pnl(d,result):
    if not result:
        return None
    won=(d["initial"]["side"]=="UP")==(result=="yes")
    return round(STAKE/d["ask"]-STAKE,2) if won else -STAKE


def summary(rows,name,managed=False):
    total=peak=dd=0
    pos=neg=pending=paused=0
    until=0
    for d,result,settled in rows:
        if d["plans"][name]!="PAPER_BUY":
            continue
        if managed and d["start"]<until:
            paused+=1
            continue
        value=pnl(d,result)
        if value is None:
            pending+=1
            if managed:
                until=float("inf")
            continue
        total+=value
        peak=max(peak,total)
        dd=max(dd,peak-total)
        pos+=value>0
        neg+=value<0
        if managed:
            until=settled
            if value<0:
                until=float("inf")
            elif value>=STAKE*.06:
                t=datetime.fromtimestamp(settled,NY)
                end=t.replace(hour=23,minute=0,second=0,microsecond=0)
                until=(end if end>t else end+timedelta(days=1)).timestamp()
    return pos,neg,pending,round(total,2),round(dd,2),paused


def report(exp,export):
    data=src.read(DB,"SELECT experiment,version,state,event,result,settled FROM study ORDER BY close")
    groups={}
    for run,v,state,payload,outcome,settled in data:
        if exp and run!=exp:
            continue
        rows=groups.setdefault((run,v),[])
        if state=="DONE":
            rows.append((json.loads(payload),outcome,settled))
    if not groups:
        print("No matching observations")
    for (run,v),rows in groups.items():
        print(run,v,"completed reviews/markets",len(rows))
        print("plan wins losses pending gross_USD max_drawdown skipped_by_controls")
        names=tuple(rows[0][0]["plans"]) if rows else PLANS
        base=names[0]
        for name in names:
            print(name,*summary(rows,name))
        print("managed_"+base,*summary(rows,base,True))
        print(base+" reasons",dict(Counter(d["plans"][base] for d,_,_ in rows)))
        print(f"Settled paired changes vs {base}: plan added_W added_L removed_W removed_L delta_USD")
        for name in names[1:]:
            counts=[0]*4
            delta=0
            for d,r,_ in rows:
                diff=int(d["plans"][name]=="PAPER_BUY")-int(d["plans"][base]=="PAPER_BUY")
                if diff and r:
                    value=pnl(d,r)
                    counts[(2 if diff<0 else 0)+int(value<0)]+=1
                    delta+=diff*value
            print(name,*counts,round(delta,2))
    if export:
        with open(export,"x",newline="") as f:
            writer=csv.writer(f)
            columns=list(dict.fromkeys(n for rows in groups.values() for d,_,_ in rows for n in d["plans"])) or PLANS
            writer.writerow(["experiment","version","ticker","side","ask","depth","result","pnl_if_buy",*columns])
            for (run,v),rows in groups.items():
                for d,r,_ in rows:
                    writer.writerow([run,v,d["ticker"],d.get("initial",{}).get("side"),d.get("ask"),
                                     d.get("depth"),r,pnl(d,r) if "PAPER_BUY" in d["plans"].values() else None,
                                     *[d["plans"].get(n,"") for n in columns]])


def doctor():
    path=src.cache_path()
    m=src.market(time.time())
    if not m:
        raise SystemExit("No unique local market. Check the shared feed.")
    src.quote(path,m)
    at=time.time()
    rows=src.prices(at,WINDOW+2)
    sig=src.signals(at-5,at)
    if not warning(sig,at-5,at,"UP")["covered"]:
        raise SystemExit("Signals incomplete. Check shared hub and retry.")
    print("Local feeds OK",m["ticker"],len(rows),"prices",len(sig),"signals")
    book=src.get(m["ticker"],book=True)
    if not ("orderbook_fp" in book or "orderbook" in book):
        raise SystemExit("Unexpected book format")
    print("Public book GET OK",src.best(book,"UP"),src.best(book,"DOWN"))
    if src.get(m["ticker"])["market"]["ticker"]!=m["ticker"]:
        raise SystemExit("Public market mismatch")


if __name__=="__main__":
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument("command",choices=["doctor","run","report"])
    parser.add_argument("--experiment")
    parser.add_argument("--csv")
    args=parser.parse_args()
    if args.command=="doctor":
        doctor()
    elif args.command=="run":
        run(args.experiment or "forward-02")
    else:
        report(args.experiment,args.csv)
