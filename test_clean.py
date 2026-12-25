import json,sqlite3,tempfile,unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch
import clean as app
import sources as s
from strategy import candidate, orange, warning, width, PLANS

K="KXBTC15M-26DEC251200-00"
M=dict(ticker=K,target=50000,opened=200,close=1100)


class Rules(unittest.TestCase):
    def test_routes(self):
        for t,threshold in [(145,5),(145.01,8),(200,8),(201,11),(210,11),(210.1,12),(450,12)]:
            self.assertEqual(candidate(50400,50000,t)["need"],threshold)
        self.assertIsNone(candidate(50100,50000,451))
        self.assertFalse(candidate(50049,50000,100)["qualifies"])
        self.assertTrue(candidate(49950,50000,100)["qualifies"])

    def test_widths(self):
        for distance,band in [(0,2000),(5980,2000),(8000,2560),(10000,3800),
                              (14072,7036),(14073,7037),(25000,10000)]:
            self.assertEqual(width(distance),band)

    def test_all_routes(self):
        from strategy import decide
        for route in ("NORMAL","EARLY","EARLY_CONFIRMATION","VERY_EARLY"):
            for sign in (-1,1):
                rows=[(i,50000+sign*140) for i in range(639,1001)]
                rows[0]=(639,50000)
                rows[1]=(640,50000+sign*70)
                o=orange(rows,1000,50000,route)
                d=dict(orange=o,warning=dict(covered=True,adverse=False))
                self.assertEqual(o["quality"],"OK")
                self.assertEqual(decide(d,"v5_dynamic"),"SKIP_ORANGE")
                self.assertEqual(decide(d,"v5_fixed"),"PAPER_BUY")
                self.assertEqual(decide(d,"no_orange"),"PAPER_BUY")
                d["orange"]=orange(rows[-271:],1000,50000,route)
                self.assertEqual(decide(d,"v5_dynamic"),"UNKNOWN_ORANGE")
                self.assertEqual(decide(d,"v5_fixed"),"UNKNOWN_ORANGE")

    def test_tape(self):
        rows=[(i,50150) for i in range(640,1001)]
        rows[0]=(640,49980)
        self.assertTrue(orange(rows,1000,50000,"EARLY")["touch_fixed"])
        rows[0]=(640,50025)
        o=orange(rows,1000,50000,"EARLY")
        self.assertTrue(o["touch_dynamic"])
        self.assertFalse(o["touch_fixed"])
        for r in (rows[2:],rows[:-2],rows[:10]+rows[12:]):
            self.assertEqual(orange(r,1000,50000,"EARLY")["quality"],"INCOMPLETE")

    def test_signal(self):
        rows=[(i/10,"NEUTRAL",0,0,0,0) for i in range(51)]
        rows[10]=(1,"DOWN_WARNING",-5,-10,0,0)
        self.assertTrue(warning(rows,0,5,"UP")["adverse"])
        self.assertFalse(warning(rows,0,5,"DOWN")["adverse"])
        self.assertFalse(warning(rows[8:],0,5,"UP")["covered"])

    def test_bid(self):
        self.assertEqual(s.best({"orderbook_fp":{"no_dollars":[["0.012","120"]]}},"UP"),(.988,120))
        self.assertEqual(s.best({"orderbook":{"yes":[[3,80]]}},"DOWN"),(.97,80))
        self.assertEqual(s.best({},"DOWN"),(None,0))

    def test_invalid_network_path(self):
        with self.assertRaises(ValueError):
            s.get("../portfolio")
        with patch.object(s,"get",return_value={"market":{"ticker":K,"status":"active","result":"yes"}}):
            self.assertIsNone(s.result(K))

    def test_pause_and_loss(self):
        def trade(t,ask):
            return (dict(start=t,initial={"side":"UP"},ask=ask,plans={"v5_dynamic":"PAPER_BUY"}),"yes",t+60)
        a=trade(1798203600,.90)
        b=trade(1798204500,.98)
        self.assertEqual(app.summary([a,b],"v5_dynamic",True)[-1],1)
        self.assertEqual(app.summary([(a[0],"no",a[2]),b],"v5_dynamic",True),(0,1,0,-100,100,1))
        self.assertEqual(app.summary([(a[0],None,None),b],"v5_dynamic",True)[2:],(1,0,0,1))


class Flow(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir=Path(tmp.name)
        self.path=self.dir/"quote"
        self.db=sqlite3.connect(self.dir/"study.sqlite3")
        self.addCleanup(self.db.close)
        app.init(self.db)
        mock=patch.multiple(s,CALM=self.dir/"c",SIGNALS=self.dir/"s")
        mock.start()
        self.addCleanup(mock.stop)
        for path in [s.CALM,s.SIGNALS]:
            db=sqlite3.connect(path)
            db.executescript("""
            CREATE TABLE market_targets(ticker,target,opened,closed);
            CREATE TABLE raw_prices(ts,price);
            CREATE TABLE decisions(published,ticker,target,status,version);
            CREATE TABLE signals(published,signal,cb_move,lead,cb_age_ms,brti_age_ms);
            """)
            db.execute("INSERT INTO market_targets VALUES(?,50000,200,1100)",(K,))
            db.executemany("INSERT INTO raw_prices VALUES(?,50100)",[(i,) for i in range(640,1006)])
            db.executemany("INSERT INTO decisions VALUES(?,?,50000,'RED','market-calm-15m-v4')",[(t,K) for t in (1000,1005)])
            db.executemany("INSERT INTO signals VALUES(?,'NEUTRAL',0,0,0,0)",[(i/10,) for i in range(10000,10051)])
            db.commit()
            db.close()
        self.clock=1000
        self.update(0)

    def update(self,delay):
        self.clock+=delay
        self.path.write_text(json.dumps(dict(version=1,ticker=K,target=50000,opened=200,closed=1100,
            status="active",requested=self.clock-.1,received=self.clock,yes_ask=.98,no_ask=.03)))

    def simulate(self,depth=200):
        with patch.object(app.time,"time",side_effect=lambda:self.clock),patch.object(app.time,"sleep",self.update),patch.object(
                s,"get",return_value={"orderbook_fp":{"no_dollars":[[".02",str(depth)]]}}) as get:
            for _ in range(2):
                app.tick(self.db,s.market(self.clock),self.path,"test",100)
            get.assert_called_once_with(K,book=True)
        return json.loads(self.db.execute("SELECT event FROM study").fetchone()[0])

    def test_round_and_report(self):
        d=self.simulate()
        self.assertEqual(d["plans"]["v5_dynamic"],"PAPER_BUY")
        self.assertEqual(d["plans"]["with_calm"],"SKIP_CALM")
        self.assertEqual(len(d["plans"]),len(PLANS))
        with patch.object(s,"result",return_value="yes") as result:
            app.settle(self.db,1110)
            app.settle(self.db,1310)
            result.assert_called_once()
        buf=StringIO()
        with patch.object(app,"DB",self.dir/"study.sqlite3"),redirect_stdout(buf):
            app.report(None,self.dir/"out.csv")
        self.assertIn("v5_dynamic 1 0 0 2.04",buf.getvalue())
        self.assertIn("with_calm 0 0 1 0 -2.04",buf.getvalue())

    def test_old_and_new_reports(self):
        import csv
        d=self.simulate()
        d.update(ticker="OLD",plans={"clean_v2":"PAPER_BUY","clean_v4c":"SKIP_ORANGE"})
        with self.db:
            self.db.execute("INSERT INTO study VALUES('OLD','forward-01','9ae2a6685482',900,'DONE',?,'no',901,0)",(json.dumps(d),))
        buf=StringIO()
        with patch.object(app,"DB",self.dir/"study.sqlite3"),redirect_stdout(buf):
            app.report(None,self.dir/"both.csv")
        self.assertIn("clean_v2 0 1 0 -100",buf.getvalue())
        with (self.dir/"both.csv").open() as f:
            old,new=list(csv.DictReader(f))
        self.assertEqual(old["v5_dynamic"],"")
        self.assertEqual(new["clean_v2"],"")
        self.assertEqual(new["v5_dynamic"],"PAPER_BUY")

    def test_depth(self):
        self.assertEqual(self.simulate(10)["failure"],"SKIP_NO_DEPTH")

    def test_warning_comparison(self):
        db=sqlite3.connect(s.SIGNALS)
        db.execute("UPDATE signals SET signal='DOWN_WARNING',cb_move=-6,lead=-12 WHERE published=1002")
        db.commit()
        db.close()
        d=self.simulate()
        self.assertEqual(d["plans"]["v5_dynamic"],"SKIP_WARNING")
        self.assertEqual(d["plans"]["without_warning"],"PAPER_BUY")

    def test_stale_quote(self):
        with patch.object(s.time,"time",return_value=1004), self.assertRaises(ValueError):
            s.quote(self.path,M)

    def test_interruption(self):
        app.claim(self.db,M,"test")
        app.save(self.db,M,"REVIEW")
        app.recover(self.db,1001)
        self.assertFalse(app.claim(self.db,M,"test"))
        self.assertIn("INTERRUPTED",self.db.execute("SELECT event FROM study").fetchone()[0])

    def test_paper_compare(self):
        from compare import compare
        self.simulate()
        with patch.object(s,"result",return_value="yes"):
            app.settle(self.db,1110)
        old=self.dir/"old"
        db=sqlite3.connect(old)
        db.executescript("""CREATE TABLE sessions(market_ticker,result,ended_at);
                         CREATE TABLE trades(market_ticker,stake,pnl,side);""")
        db.execute("INSERT INTO sessions VALUES(?,'NO_TRADE','closed')",(K,))
        db.commit()
        db.close()
        stats=compare(self.dir/"study.sqlite3",old)
        self.assertEqual(stats["test",app.VERSION,"v5_dynamic"]["clean_only"],1)
