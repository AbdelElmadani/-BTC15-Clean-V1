import json
import sqlite3
import unittest
from unittest.mock import patch, Mock
from urllib.parse import parse_qs
import alerts as a
import clean


class Alerts(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        clean.init(self.db)
        self.out = sqlite3.connect(":memory:")
        a.setup(self.out,100)
        self.d = dict(ticker="T",close=500,checked=120,initial=dict(side="DOWN"),
            final=dict(side="DOWN",route="NORMAL",seconds=85,distance=-80,score=8),
            orange=dict(quality="OK",nearest=32),calm=["GREEN"],ask=.98,
            plans={p:"PAPER_BUY" for p in a.PLANS})

    def add(self,r=None):
        self.db.execute("INSERT INTO study VALUES('T','forward','v',500,'DONE',?,?,600,0)",
                        (json.dumps(self.d),r))

    def messages(self,t=650):
        a.poll(self.db,self.out,t)
        return [s for s, in self.out.execute("SELECT body FROM queue WHERE body IS NOT NULL ORDER BY rowid")]

    def test_previous_version(self):
        self.d["plans"]={"clean_v2":"PAPER_BUY","clean_v4c":"PAPER_BUY"}
        self.add("yes")
        messages=self.messages(20000)
        self.assertIn("clean_v2", messages[-1])
        self.assertNotIn("v5_dynamic", messages[-1])

    def test_restart(self):
        self.add()
        self.assertEqual(len(self.messages()),2)
        a.setup(self.out,670)
        self.db.execute("UPDATE study SET result='no'")
        self.assertIn("WIN | PAPER +2.04",self.messages()[-1])
        self.assertEqual(len(self.messages()),3)

    def test_old(self):
        self.d["checked"]=99
        self.add("yes")
        self.assertEqual(len(self.messages()),1)

    def test_only_one_plan(self):
        self.d["plans"]={p:"SKIP_WARNING" for p in a.PLANS}
        self.d["plans"]["without_warning"]="PAPER_BUY"
        self.add("yes")
        self.assertIn("LOSS",self.messages()[-1])
        self.assertNotIn("v5_dynamic",self.messages()[-1])

    def test_skip(self):
        self.d["plans"]={p:"SKIP_WARNING" for p in a.PLANS}
        self.add()
        self.assertEqual(len(self.messages()),1)

    def test_daily(self):
        self.add("yes")
        self.assertIn("v5_fixed 0/1/0 -100.00",self.messages(20000)[-1])
        self.assertEqual(len(self.messages(20001)),4)

    def test_issue(self):
        self.d["plans"]={p:"UNKNOWN_SIGNALS" for p in a.PLANS}
        self.add()
        self.assertIn("data issue",self.messages()[-1])

    @patch("alerts.build_opener")
    def test_title_retry(self,opener):
        client=opener.return_value.open
        client.side_effect=TimeoutError
        self.assertEqual(a.deliver(self.out,("dummy","1")),60)
        client.side_effect=None
        client.return_value.__enter__.return_value.read.return_value=b'{"ok":true}'
        self.assertEqual(a.deliver(self.out,("dummy","1")),0)
        body=parse_qs(client.call_args.args[1].decode())
        self.assertEqual(body["text"][0].splitlines()[0],"clean b1")
        self.assertEqual(self.messages(),[])

    def test_paper_env(self):
        path=Mock()
        path.read_text.return_value="TELEGRAM_CHAT_ID='123'\nTELEGRAM_BOT_TOKEN=123:fake # test"
        self.assertEqual(a.config(path),("123:fake","123"))
        path.read_text.return_value+="\nTELEGRAM_ENABLED=false"
        with self.assertRaises(SystemExit):
            a.config(path)
