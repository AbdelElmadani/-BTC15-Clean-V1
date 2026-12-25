"""Compare Clean to the existing paper ledger on completed common markets."""
import json
from collections import defaultdict,Counter
from pathlib import Path
import clean
from sources import read

PAPER=Path.home()/"btc15-smart-bot/data/btc15_bot.sqlite3"


def compare(study,paper):
    actual={k:(result,stake,pnl,side) for k,result,stake,pnl,side in read(paper,
        """SELECT s.market_ticker,s.result,t.stake,t.pnl,t.side
        FROM sessions s LEFT JOIN trades t ON s.market_ticker=t.market_ticker
        WHERE s.ended_at IS NOT NULL""")}
    stats=defaultdict(Counter)
    for exp,v,payload,r in read(study,"SELECT experiment,version,event,result FROM study WHERE state='DONE'"):
        d=json.loads(payload)
        k=d["ticker"]
        for plan in ("clean_v2","clean_v4c"):
            c=stats[exp,v,plan]
            decision=d["plans"][plan]
            if k not in actual or decision in ("SKIP_STARTUP","INTERRUPTED","SKIP_CHANGED_RUN","NO_REVIEW") or decision.startswith("UNKNOWN_"):
                c["incomplete"]+=1
                continue
            outcome,stake,paper_pnl,side=actual[k]
            bought=decision=="PAPER_BUY"
            other=outcome in ("WIN","LOSS","PUSH","BREAK_EVEN")
            if (bought and not r) or (other and (stake!=100 or paper_pnl is None)) or (not other and outcome!="NO_TRADE"):
                c["incomplete"]+=1
                continue
            c["matched"]+=1
            if bought and other:
                label="same_side" if side==d["initial"]["side"] else "opposite"
            else:
                label="clean_only" if bought else "old_only" if other else "neither"
            c[label]+=1
            gross=clean.pnl(d,r) if bought else 0
            c["clean_cents"]+=round(gross*100)
            c["paper_cents"]+=round(paper_pnl*100) if other else 0
            if gross<0:
                c["clean_losses"]+=1
            if outcome=="LOSS":
                c["old_losses"]+=1
            if (gross<0 or outcome=="LOSS") and label!="same_side":
                print(k,plan,label,decision,gross,paper_pnl)
    for key,c in sorted(stats.items()):
        delta=(c.pop("clean_cents",0)-c.pop("paper_cents",0))/100
        print(*key,dict(c),"clean_minus_old_USD",delta)
    return stats


if __name__=="__main__":
    compare(clean.DB,PAPER)
