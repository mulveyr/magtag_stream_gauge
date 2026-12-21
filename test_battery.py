"""Host-side tests of battery functions and integration, no hardware."""
from host_helpers import load_schedule, load_functions
from gauge import CombinedUnsupported, RowLimitError
import types
import unittest

class ADC:
    def __init__(self, pin):
        self.pin = pin
        self.reads = 0
        self.closed = False
    @property
    def value(self):
        self.reads += 1
        return self.raw
    def __enter__(self):
        return self
    def __exit__(self, *args):
        self.closed = True

class BatteryTest(unittest.TestCase):
    def setUp(self):
        self.adc = ADC("BATTERY")
        self.adc.raw = round(3.55/6.6*65535)
        self.radio = types.SimpleNamespace(enabled=True, connected=True)
        self.drawn = []
        self.outputs = []
        self.namespace = dict(
            analogio=types.SimpleNamespace(AnalogIn=lambda pin:self.adc),
            board=types.SimpleNamespace(BATTERY="BATTERY"),
            wifi=types.SimpleNamespace(radio=self.radio),
            LOW_BATTERY_MV=3600,
            LOW_BATTERY_REFRESH_MINUTES=60,
            time=types.SimpleNamespace(sleep=lambda _:None,monotonic=lambda:0, time=lambda:1766059200),
            NAME="Allen Creek",SITE="04232050",
            add_text=lambda root,text,x,y,**kw:self.drawn.append((text,x,y,kw)),
            HTTP_TIMEOUT=25,WIFI_TIMEOUT=20,INTERVAL=900,RETRY=120,
            HOURS=(1,12,24,168),gc=types.SimpleNamespace(collect=lambda:None),
            socketpool=types.SimpleNamespace(SocketPool=lambda _:object()),
            adafruit_ntp=types.SimpleNamespace(NTP=lambda *a,**kw:types.SimpleNamespace(datetime=None)),
            rtc=types.SimpleNamespace(RTC=lambda:types.SimpleNamespace(datetime=None)),
            adafruit_requests=types.SimpleNamespace(Session=lambda *a:object()),
            ssl=types.SimpleNamespace(create_default_context=lambda:object()),
            setting=lambda key,default: "test" if key=="CIRCUITPY_WIFI_SSID" else default,
            fetch_both=lambda *a:[types.SimpleNamespace(count=1) for _ in range(2)],
            CombinedUnsupported=CombinedUnsupported, RowLimitError=RowLimitError,
            render=lambda *a:self.outputs.append(a),
            log_exception=lambda exc:None,
        )
        load_schedule(self.namespace)
        load_functions(self.namespace, "read_battery", "is_low_battery",
                       "fetch_window", "line", "draw_header", "update")
    def test_adc(self):
        value=self.namespace["read_battery"]()
        self.assertAlmostEqual(value,3.55,places=2)
        self.assertEqual(self.adc.reads,8)
        self.assertTrue(self.adc.closed)
        self.adc.raw=0
        self.assertIsNone(self.namespace["read_battery"]())
    def test_threshold_and_backoff(self):
        low=self.namespace["is_low_battery"]
        def interval(seconds, voltage):
            self.namespace["INTERVAL"] = seconds
            return self.namespace["choose_delay"](None, low(voltage))[0]
        self.assertTrue(low(3.6))
        self.assertFalse(low(3.601))
        self.assertFalse(low(None))
        self.assertEqual(interval(900,3.55),3600)
        self.assertEqual(interval(120,3.55),3600)
        self.assertEqual(interval(7200,3.55),7200)
        self.assertEqual(interval(900,3.8),900)
        self.namespace["LOW_BATTERY_REFRESH_MINUTES"]=0
        self.assertEqual(interval(900,3.55),900)
    def test_banner(self):
        bmp={}
        self.namespace["draw_header"]([],bmp,3.55)
        self.assertEqual(len(bmp),296*14)
        self.assertTrue(all(x==1 for x in bmp.values()))
        self.assertTrue(all(not d[3]["black"] for d in self.drawn))
        self.assertIn("RECHARGE BATTERY 3.55 V",self.drawn[1][0])
        self.assertLess(self.drawn[0][1]+len(self.drawn[0][0])*6,self.drawn[1][1])
        self.assertLessEqual(self.drawn[1][1]+len(self.drawn[1][0])*6,296)
        self.drawn.clear()
        bmp={}
        self.namespace["draw_header"]([],bmp,3.85)
        self.assertEqual(len(bmp),0)
        self.assertEqual(self.drawn[1][0],"Battery 3.85 V")
        self.assertTrue(all(d[3]["black"] for d in self.drawn))
    def test_unknown_voltage(self):
        self.namespace["draw_header"]([],{},None)
        self.assertEqual(self.drawn[1][0],"Battery --")
    def test_working_fetch_and_recovery(self):
        self.assertEqual(self.namespace["update"](2),3600)
        self.assertFalse(self.radio.enabled)
        self.assertEqual([g.count for g in self.outputs[-1][1]],[1,1])
        self.assertAlmostEqual(self.outputs[-1][4],3.55,places=2)
        self.adc.raw=round(3.85/6.6*65535)
        self.assertEqual(self.namespace["update"](2),900)
    def test_failed_fetch_low_battery(self):
        def fail(*args):
            raise RuntimeError("USGS HTTP 429")
        self.namespace["fetch_both"]=fail
        self.assertEqual(self.namespace["update"](0),3600)
        self.assertEqual(self.outputs[-1][2],["USGS HTTP 429"]*2)
        self.assertAlmostEqual(self.outputs[-1][4],3.55,places=2)
        self.assertFalse(self.radio.enabled)
    def test_failed_display(self):
        def fail(*args):
            raise RuntimeError("display failure")
        self.namespace["render"]=fail
        self.assertEqual(self.namespace["update"](1),3600)

if __name__=="__main__":
    unittest.main()
