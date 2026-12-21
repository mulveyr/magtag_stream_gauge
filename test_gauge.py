"""Host tests — run with TZ=UTC python3 -m unittest discover -s . -v."""
import os
from datetime import datetime
import time
import unittest
import types
from host_helpers import load_schedule, load_functions

os.environ["TZ"]="UTC"
if hasattr(time,"tzset"):
    time.tzset()
from gauge import (parse_csv, parse_combined, csv_fields,
                   fetch_both, CombinedUnsupported, RowLimitError,
                   fetch_latest_both, available_window_end, Graph)
import gauge

def parse_utc(value):
    return int(datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z").timestamp())


START = parse_utc("2026-12-10T00:00:00Z")
END = START+7*86400

HEADER="parameter_code,time_series_id,time,value,approval_status,qualifier\r\n"
ROWS=[
 "00065,b,2026-12-10 00:00:00+00:00,2.0,Provisional,",
 "00060,a,2026-12-10 00:00:00+00:00,10,Approved,",
 '00060,a,2026-12-10 00:15:00+00:00,90,Approved,"spike, test"',
 "00060,a,2026-12-10 00:30:00+00:00,12,Approved,",
 "00060,c,2026-12-10 00:45:00+00:00,999,Approved,",
 "00065,b,2026-12-11 00:00:00+00:00,2.8,Approved,",
 "00065,b,2026-12-10 01:00:00+00:00,2.1,Approved,",
 "00060,a,2026-12-17 00:00:00+00:00,15,Provisional,",
 "00065,b,2026-12-17 00:00:00+00:00,NaN,Approved,",
 "00065,b,2026-12-17 00:15:00+00:00,99,Approved,",
]

def stream(rows=ROWS,chunk=17,header=HEADER):
    data=(header+"\r\n".join(rows)+"\r\n").encode()
    return (data[i:i+chunk] for i in range(0,len(data),chunk))

class Response:
    """Stream sample rows through the same context manager API as requests."""
    def __init__(self,status=200,rows=ROWS):
        self.status_code=status
        self.rows=rows
        self.closed=False
        self.chunk=None
    def __enter__(self): return self
    def __exit__(self,*args): self.closed=True
    def iter_content(self,chunk_size=1):
        self.chunk=chunk_size
        return stream(self.rows,chunk_size)

class Session:
    def __init__(self,status=200):
        self.response=Response(status)
        self.calls=[]
    def get(self,url,**kw):
        self.calls.append((url,kw))
        return self.response

class GaugeTest(unittest.TestCase):
    def test_empty_http_200(self):
        for chunks in ([], [b""], [b"\r\n"]):
            a,b=parse_combined(chunks,START,END)
            self.assertEqual([a.count,b.count],[0,0])
            self.assertEqual([a.latest,b.latest],[None,None])
            self.assertIsNone(parse_csv(chunks,START,END).latest)
        session=Session()
        session.response.iter_content=lambda **kw: iter(())
        a,b=fetch_both(session,"04232050",START,END,"",25)
        self.assertEqual([a.count,b.count],[0,0])
        self.assertTrue(session.response.closed)
        self.assertEqual(len(session.calls),1)
    def test_latest_endpoint(self):
        session=Session()
        graphs=fetch_latest_both(session,"04232050",END,"secret",25)
        url,kw=session.calls[0]
        self.assertIn("/collections/latest-continuous/items?",url)
        self.assertNotIn("datetime=",url)
        self.assertEqual(kw["headers"]["X-Api-Key"],"secret")
        self.assertEqual(graphs[0].latest_time,END)
        self.assertEqual(graphs[0].columns,1)
        self.assertEqual(available_window_end(graphs,END,3600),END)
    def test_available_anchor(self):
        a,b=Graph(0,END,1),Graph(0,END,1)
        a.add(END-73*60,12.4)
        b.add(END-90*60,2.55)
        self.assertEqual(available_window_end([a,b],END,3600),END-73*60)
        self.assertIsNone(available_window_end([None,None],END,3600))
    def test_combined_equivalence(self):
        graphs=parse_combined(stream(),START,END)
        for p,g in zip(("00060","00065"),graphs):
            independent=parse_csv(stream([r for r in ROWS if r.startswith(p)]),START,END)
            self.assertEqual(vars(g),vars(independent))
        self.assertEqual(graphs[0].maximum,90)
        self.assertEqual(graphs[0].latest,15)
        self.assertEqual(graphs[1].maximum,2.8)
        self.assertTrue(graphs[0].provisional)
        self.assertFalse(graphs[1].provisional)
    def test_split_and_quotes(self):
        self.assertEqual(csv_fields('a,b,,c'),["a","b","","c"])
        self.assertEqual(csv_fields('a,"b,c","a""b",'),["a","b,c",'a"b',""])
    def test_missing_series(self):
        a,b=parse_combined(stream([r for r in ROWS if r.startswith("00060")]),START,END)
        self.assertEqual(a.latest,15)
        self.assertEqual(b.count,0)
    def test_header_and_limit(self):
        with self.assertRaises(CombinedUnsupported):
            parse_combined(stream([],header="time,value\r\n"),START,END)
        limit=gauge.LIMIT
        try:
            gauge.LIMIT=2
            with self.assertRaises(RowLimitError):
                parse_combined(stream(),START,END)
        finally:
            gauge.LIMIT=limit
    def test_fetch_both_single_request(self):
        session=Session()
        graphs=fetch_both(session,"04232050",START,END,"secret",25)
        self.assertEqual(len(graphs),2)
        self.assertEqual(len(session.calls),1)
        url,kw=session.calls[0]
        self.assertIn("parameter_code=00060,00065",url)
        self.assertIn("properties=time,value,time_series_id,approval_status,parameter_code",url)
        self.assertNotIn("secret",url)
        self.assertEqual(kw["headers"]["X-Api-Key"],"secret")
        self.assertEqual(session.response.chunk,4096)
        self.assertTrue(session.response.closed)
    def test_http_errors_distinguished(self):
        for status in (400,422):
            s=Session(status)
            with self.assertRaises(CombinedUnsupported):
                fetch_both(s,"04232050",START,END,"",25)
            self.assertTrue(s.response.closed)
        s=Session(429)
        with self.assertRaises(RuntimeError) as error:
            fetch_both(s,"04232050",START,END,"",25)
        self.assertNotIsInstance(error.exception,CombinedUnsupported)

class UpdateTest(unittest.TestCase):
    def setUp(self):
        self.calls=[]
        self.rendered=[]
        self.ns=dict(
            time=types.SimpleNamespace(monotonic=lambda:0,time=lambda:END),
            setting=lambda key,default:"test" if key=="CIRCUITPY_WIFI_SSID" else default,
            wifi=types.SimpleNamespace(radio=types.SimpleNamespace(enabled=True,connected=True)),
            socketpool=types.SimpleNamespace(SocketPool=lambda _:None),
            adafruit_ntp=types.SimpleNamespace(NTP=lambda *a,**k:types.SimpleNamespace(datetime=None)),
            rtc=types.SimpleNamespace(RTC=lambda:types.SimpleNamespace(datetime=None)),
            adafruit_requests=types.SimpleNamespace(Session=lambda *a:None),
            ssl=types.SimpleNamespace(create_default_context=lambda:None),
            SITE="04232050",HOURS=(1,12,24,168),HTTP_TIMEOUT=25,WIFI_TIMEOUT=20,
            CombinedUnsupported=CombinedUnsupported,RowLimitError=RowLimitError,
            fetch_both=self.both, fetch=self.single,
            fetch_latest_both=self.latest, available_window_end=available_window_end,
            log_exception=lambda _:None,
            gc=types.SimpleNamespace(collect=lambda:None),
            read_battery=lambda:3.55,is_low_battery=lambda _:True,
            INTERVAL=900,RETRY=120,render=lambda *a:self.rendered.append(a),

        )
        load_schedule(self.ns)
        self.ns["NIGHT_START"] = self.ns["NIGHT_END"]  # Isolate daytime retry policy.
        load_functions(self.ns, "update", "fetch_window")
    def latest(self,*a):
        self.calls.append("latest")
        return [Graph(0,END,1),Graph(0,END,1)]
    def both(self,*a):
        self.calls.append("combined")
        return [types.SimpleNamespace(count=1),types.SimpleNamespace(count=2)]
    def single(self,*a):
        self.calls.append(a[2]);return types.SimpleNamespace(count=3)
    def test_empty_window_returns_to_normal_sleep(self):
        self.ns["fetch_both"]=lambda *a:parse_combined([],START,END)
        self.ns["read_battery"]=lambda:4.2
        self.ns["is_low_battery"]=lambda _:False
        self.assertEqual(self.ns["update"](0),900)
        self.assertEqual(self.rendered[0][2],["",""])
        self.assertEqual([g.count for g in self.rendered[0][1]],[0,0])
        self.assertFalse(self.ns["wifi"].radio.enabled)
    def test_shifted_window(self):
        calls=[]
        def fetch(*a):
            _,_,start,end,*_=a
            calls.append((start,end))
            g=[Graph(start,end),Graph(start,end)]
            if end<END:
                for graph,value in zip(g,(12.4,2.55)):
                    graph.add(end-3600,value)
                    graph.add(end,value)
            return g
        def latest(*a):
            end=END-73*60
            g=[Graph(0,END,1),Graph(0,END,1)]
            for graph,value in zip(g,(12.4,2.55)):
                graph.add(end,value)
            return g
        self.ns["fetch_both"]=fetch
        self.ns["fetch_latest_both"]=latest
        self.ns["read_battery"]=lambda:4.2
        self.ns["is_low_battery"]=lambda _:False
        self.assertEqual(self.ns["update"](0),900)
        self.assertEqual(calls,[(END-3600,END),(END-73*60-3600,END-73*60)])
        result=self.rendered[0]
        self.assertEqual([g.latest for g in result[1]],[12.4,2.55])
        self.assertEqual(result[3],END)
        self.assertTrue(result[-1])
    def test_partial_window_does_not_shift(self):
        def fetch(*a):
            g=[Graph(END-3600,END),Graph(END-3600,END)]
            g[0].add(END,12.4)
            return g
        self.ns["fetch_both"]=fetch
        self.ns["update"](0)
        self.assertNotIn("latest",self.calls)
        self.assertFalse(self.rendered[0][-1])
    def test_fallback_error_returns_to_sleep(self):
        self.ns["fetch_both"]=lambda *a:parse_combined([],START,END)
        def fail(*a):
            raise RuntimeError("USGS latest HTTP 429")
        self.ns["fetch_latest_both"]=fail
        self.ns["read_battery"]=lambda:4.2
        self.ns["is_low_battery"]=lambda _:False
        self.assertEqual(self.ns["update"](0),120)
        self.assertEqual(self.rendered[0][2],["USGS latest HTTP 429"]*2)
        self.assertFalse(self.ns["wifi"].radio.enabled)
    def test_traceback_failure_is_nonfatal(self):
        import contextlib,io,traceback
        from unittest.mock import patch
        ns={}
        load_functions(ns, "log_exception")
        with patch.object(traceback,"print_exception",side_effect=AttributeError("missing")):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                ns["log_exception"](ValueError("test"))
            self.assertIn("Traceback unavailable:",out.getvalue())
    def test_normal_combined(self):
        self.assertEqual(self.ns["update"](3),3600)
        self.assertEqual(self.calls,["combined"])
        self.assertEqual(self.rendered[0][2],["",""])
        self.assertFalse(self.ns["wifi"].radio.enabled)
    def test_fallback(self):
        def fail(*a):
            self.calls.append("combined")
            raise CombinedUnsupported("unsupported")
        self.ns["fetch_both"]=fail
        self.assertEqual(self.ns["update"](3),3600)
        self.assertEqual(self.calls,["combined","00060","00065"])
    def test_rate_limit_no_duplicate(self):
        def fail(*a):
            self.calls.append("combined")
            raise RuntimeError("USGS HTTP 429")
        self.ns["fetch_both"]=fail
        self.ns["update"](3)
        self.assertEqual(self.calls,["combined"])
        self.assertEqual(self.rendered[0][2],["USGS HTTP 429"]*2)

class DisplayTest(unittest.TestCase):
    def test_footer(self):
        texts=[]
        ns=dict(time=time, displayio=types.SimpleNamespace(Group=list,Bitmap=lambda *a:{},
                         Palette=lambda n:[None]*n,TileGrid=lambda *a,**k:None),
                draw_header=lambda *a:None,line=lambda *a:None,graph_plot=lambda *a:None,
                add_text=lambda group,text,x,y,**kw:texts.append((text,y)),
                refresh_group=lambda *a:None,GAP=4320,RANGE_NAMES=("1h","12h","1d","1w"))
        load_schedule(ns)
        ns["TIMEZONE"] = "US/Eastern"
        load_functions(ns, "render", "observation_age")
        now=parse_utc("2026-12-17T18:43:00Z")
        a,b=Graph(now-9000,now),Graph(now-9000,now)
        for g in (a,b):g.add(now-73*60,12.4,True)
        ns["render"](0,[a,b],["",""],now,4.2,True)
        footer=next(text for text,y in texts if y==103)
        self.assertEqual(footer,"Avail 1h 12-17 12:30 PM EST 73m ago P")
        self.assertLessEqual(len(footer),48)
        texts.clear()
        ns["render"](0,[a,b],["",""],now,4.2,False)
        self.assertEqual(next(text for text,y in texts if y==103),"Obs 12-17 12:30 PM EST OLD P")

if __name__=="__main__":
    unittest.main()
