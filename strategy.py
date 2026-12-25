"""Pure, paired paper decisions. All distances are USD per BTC."""
from math import isfinite, sqrt

WINDOW = {"NORMAL": 60, "EARLY": 120, "EARLY_CONFIRMATION": 120, "VERY_EARLY": 270}
STAKE = 100
PLANS = ("clean_v2", "clean_v4c", "no_orange", "with_calm", "with_brake",
         "with_edge", "with_reversal", "without_warning", "both_controls")


def candidate(price, target, seconds):
    if not all(isfinite(v) for v in (price, target, seconds)) or min(price,target)<=100:
        raise ValueError("invalid price")
    if not 0 < seconds <= 450 or price == target:
        return None
    route, need = (("NORMAL",5) if seconds<=145 else ("EARLY",8) if seconds<=200
                   else ("EARLY_CONFIRMATION",11) if seconds<=210 else ("VERY_EARLY",12))
    score = abs(price-target)/sqrt(seconds)
    return dict(side="UP" if price>target else "DOWN", spot=price, distance=price-target,
                seconds=seconds, route=route, score=score, need=need, qualifies=score>=need)


def width(route, cents):
    if not route.startswith("EARLY"):
        return 2000
    ramp = min(10000,max(0,cents-4000))
    return max(2000,min(6000,(cents*(100000+20*ramp)+500000)//1000000))


def orange(rows, now, target, route):
    start = now-WINDOW[route]
    points = [(t,p) for t,p in rows if start<=t<=now]
    if not points:
        return dict(quality="EMPTY")
    gaps = [b[0]-a[0] for a,b in zip(points,points[1:])]
    age, first, gap = now-points[-1][0], points[0][0]-start, max(gaps,default=0)
    ok = age<=1.5 and first<=1.5 and gap<=2.01 and all(g>0 for g in gaps)
    distances = [abs(round(p*100)-round(target*100)) for _,p in points]
    band = width(route,distances[-1])
    return dict(quality="OK" if ok else "INCOMPLETE",age=age,start_gap=first,max_gap=gap,
                samples=len(points),nearest=min(distances)/100,v4c_width=band/100,
                touch_v2=min(distances)<=2000,touch_v4c=min(distances)<=band)


def brake(c, ask, rows):
    # Diagnostic replicas of production defaults. Only EARLY uses reversal.
    route = c["route"]
    if route=="VERY_EARLY":
        return dict(edge=False,reversal=False)
    early = route.startswith("EARLY")
    edge = (round(c["score"]-(8 if early else 5),4)<=.10 and
            round((5 if early else 2)-(STAKE/ask-STAKE),2)<=.20)
    if not early:
        return dict(edge=edge,reversal=False)
    t,p = rows[-1]
    changes = []
    for seconds in (10,30,60):
        at,old = min(rows,key=lambda x: abs(x[0]-t+seconds))
        if abs(at-t+seconds)>3:
            return dict(edge=edge,reversal=None)
        changes.append(round((p-old)*(1 if c["side"]=="UP" else -1),2))
    x,y,z = changes
    return dict(edge=edge,reversal=x<=-2 and y<=-5 and z>=5,momentum=changes)


def warning(rows, start, end, side):
    times = [start]
    sign = 1 if side=="DOWN" else -1
    valid = 5<=end-start<=6.25
    adverse = False
    for ts,signal,move,lead,cb_age,btc_age in rows:
        if not (start<=ts<=end and signal in ("UP_WARNING","DOWN_WARNING","NEUTRAL")
                and all(isinstance(n,(float,int)) and isfinite(n) for n in (move,lead,cb_age,btc_age))
                and -100<=cb_age<=750 and -100<=btc_age<=1000):
            valid=False
            continue
        times.append(ts)
        if signal==("UP_WARNING" if sign==1 else "DOWN_WARNING") and sign*move>=5 and sign*lead>=10:
            adverse=True
    times.append(end)
    gap=max(b-a for a,b in zip(times,times[1:]))
    covered=valid and len(rows)>=8*(end-start) and gap<=.35
    return dict(covered=covered,adverse=adverse,count=len(rows),gap=gap)


def decide(d, plan):
    if plan not in PLANS:
        raise ValueError(plan)
    if d.get("failure"):
        return d["failure"]
    if not d["warning"]["covered"]:
        return "UNKNOWN_SIGNALS"
    if d["warning"]["adverse"] and plan!="without_warning":
        return "SKIP_WARNING"
    if plan in ("with_calm","both_controls") and d["calm"]!=["GREEN","GREEN"]:
        return "SKIP_CALM"
    for key,variant in (("edge","with_edge"),("reversal","with_reversal")):
        if plan in ("with_brake","both_controls",variant):
            if any(b[key] is not False for b in d["brakes"]):
                return "SKIP_"+key.upper()
    o=d["orange"]
    if plan!="no_orange":
        if o["quality"]!="OK":
            return "UNKNOWN_ORANGE"
        if o["touch_v4c" if plan=="clean_v4c" else "touch_v2"]:
            return "SKIP_ORANGE"
    return "PAPER_BUY"
