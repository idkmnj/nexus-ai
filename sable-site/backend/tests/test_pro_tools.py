import base64
import json
import math
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from modules import pro_tools as pt
from modules import powertools
from modules.deep_tools import DEEP_TOOLS
from modules.domain_tools import DOMAIN_TOOLS
from modules.field_tools import FIELD_TOOLS
from modules.learning_tools import LEARNING_TOOLS


def _jwt(header, payload, sig="sigpart"):
    enc = lambda o: base64.urlsafe_b64encode(
        json.dumps(o).encode()).decode().rstrip("=")
    return f"{enc(header)}.{enc(payload)}.{sig}"


class ProToolsTest(unittest.TestCase):
    def test_subnet_v4_v6_and_contains(self):
        r = pt.subnet_calc({"cidr": "192.168.1.10/24",
                            "contains": "192.168.1.200"})
        self.assertEqual(r["network"], "192.168.1.0")
        self.assertEqual(r["broadcast"], "192.168.1.255")
        self.assertEqual(r["usable_hosts"], "254")
        self.assertTrue(r["contains"]["in_network"])
        self.assertTrue(r["is_private"] and r["verified"])
        r31 = pt.subnet_calc({"cidr": "10.0.0.0/31"})
        self.assertEqual(r31["usable_hosts"], "2")  # RFC 3021
        r6 = pt.subnet_calc({"cidr": "2001:db8::1/32"})
        self.assertEqual(r6["version"], 6)
        self.assertEqual(r6["total_addresses"], str(2 ** 96))
        for bad in ["192.168.1.1", "999.0.0.0/24", "10.0.0.0/33", ""]:
            with self.assertRaises(ValueError):
                pt.subnet_calc({"cidr": bad})

    def test_cron_next_weekday_leap_and_or_rule(self):
        r = pt.cron_next({"expression": "30 9 * * MON-FRI",
                          "start": "2026-12-14T16:00:00", "count": 3})
        self.assertEqual(r["next_runs"][0], "2026-12-15T09:30:00")
        self.assertTrue(r["verified"])
        leap = pt.cron_next({"expression": "0 0 29 2 *",
                             "start": "2027-01-01T00:00:00", "count": 1})
        self.assertEqual(leap["next_runs"], ["2028-02-29T00:00:00"])
        # Both dom and dow restricted -> Vixie OR: Mondays AND the 1st.
        orr = pt.cron_next({"expression": "0 0 1 * MON",
                            "start": "2026-12-14T00:00:00", "count": 3})
        self.assertEqual(orr["next_runs"], ["2026-12-21T00:00:00",
                                            "2026-12-28T00:00:00",
                                            "2027-01-01T00:00:00"])
        step = pt.cron_next({"expression": "*/15 * * * *",
                             "start": "2026-12-14T10:07:00", "count": 2})
        self.assertEqual(step["next_runs"],
                         ["2026-12-14T10:15:00", "2026-12-14T10:30:00"])
        for bad in ["* * * *", "61 * * * *", "0 0 32 1 *", "0 0 * FOO *"]:
            with self.assertRaises(ValueError):
                pt.cron_next({"expression": bad,
                              "start": "2026-12-14T00:00:00"})

    def test_jwt_inspect_never_verifies_or_echoes(self):
        tok = _jwt({"alg": "HS256", "typ": "JWT"},
                   {"sub": "1", "exp": 2000000000, "api_key": "shh-secret"})
        r = pt.jwt_inspect({"token": tok, "now_epoch": 1700000000})
        self.assertFalse(r["verified_signature"])
        self.assertEqual(r["claims"]["api_key"], "[REDACTED]")
        self.assertNotIn("shh-secret", str(r))
        self.assertNotIn("sigpart", str(r))
        self.assertEqual(r["time_status"], "within_time_window")
        expired = pt.jwt_inspect({"token": tok, "now_epoch": 2000000001})
        self.assertEqual(expired["time_status"], "expired")
        none_alg = pt.jwt_inspect({"token": _jwt({"alg": "none"}, {})})
        self.assertTrue(any("none" in w for w in none_alg["warnings"]))
        for bad in ["abc", "a.b", "!!.!!.!!"]:
            with self.assertRaises(ValueError):
                pt.jwt_inspect({"token": bad})

    def test_identifier_checksums_known_values(self):
        cases = [("auto", "978-3-16-148410-0", "isbn13"),
                 ("auto", "4006381333931", "ean13"),
                 ("auto", "036000291452", "upca"),
                 ("isbn10", "0-306-40615-2", "isbn10"),
                 ("issn", "2049-3630", "issn"),
                 ("iban", "DE89 3704 0044 0532 0130 00", "iban"),
                 ("luhn", "4242424242424242", "luhn")]
        for kind, value, detected in cases:
            r = pt.identifier_checksum({"kind": kind, "value": value})
            self.assertEqual(r["kind"], detected, value)
            self.assertTrue(r["valid"], value)
            self.assertTrue(r["verified"], value)
        bad = pt.identifier_checksum({"kind": "isbn13",
                                      "value": "9783161484101"})
        self.assertFalse(bad["valid"])
        self.assertEqual(bad["expected_check"], "0")
        iban = pt.identifier_checksum(
            {"kind": "iban", "value": "DE00 3704 0044 0532 0130 00"})
        self.assertFalse(iban["valid"])
        self.assertEqual(iban["expected_check"], "89")
        self.assertNotIn("37040044", iban["value_masked"])
        luhn = pt.identifier_checksum({"kind": "luhn",
                                       "value": "4242424242424242"})
        self.assertNotIn("424242424242", str(luhn))

    def test_business_days_fri_sat_and_holidays(self):
        # 2026-12-14 is a Monday; Iraq weekend Fri/Sat.
        r = pt.business_days({"operation": "add", "start": "2026-12-14",
                              "days": 5, "weekend": "fri_sat"})
        self.assertEqual(r["result"], "2026-12-21")
        self.assertTrue(r["verified"])
        c = pt.business_days({"operation": "count", "start": "2026-12-14",
                              "end": "2026-12-21", "weekend": "sat_sun"})
        self.assertEqual(c["business_days"], 5)
        back = pt.business_days({"operation": "count", "start": "2026-12-21",
                                 "end": "2026-12-14", "weekend": "sat_sun"})
        self.assertEqual(back["business_days"], -5)
        hol = pt.business_days({"operation": "add", "start": "2026-12-14",
                                "days": 1, "weekend": "fri_sat",
                                "holidays": ["2026-12-15"]})
        self.assertEqual(hol["result"], "2026-12-16")

    def test_date_age_diff_leap_birthday(self):
        r = pt.date_age_diff({"start": "2000-02-29", "end": "2026-12-14"})
        self.assertEqual((r["years"], r["months"], r["days"]), (26, 9, 15))
        self.assertEqual(r["next_anniversary"], "2027-02-28")
        self.assertTrue(r["verified"])
        with self.assertRaises(ValueError):
            pt.date_age_diff({"start": "2026-01-02", "end": "2026-01-01"})

    def test_percent_tools_exact(self):
        self.assertEqual(pt.percent_tools(
            {"operation": "change", "old": 80, "new": 100}
        )["percent_change"], "25")
        rev = pt.percent_tools({"operation": "reverse", "final": 80,
                                "percent": 20, "direction": "decrease"})
        self.assertEqual(rev["original"], "100")
        self.assertTrue(rev["verified"])
        pts = pt.percent_tools({"operation": "points", "old_percent": 10,
                                "new_percent": 12})
        self.assertEqual(pts["percentage_points"], "2")
        self.assertEqual(pts["relative_percent_change"], "20")
        with self.assertRaises(ValueError):
            pt.percent_tools({"operation": "reverse", "final": 0,
                              "percent": 100, "direction": "decrease"})

    def test_matrix_exact_ops(self):
        self.assertEqual(pt.matrix_tools(
            {"operation": "determinant",
             "a": [[1, 2, 3], [4, 5, 6], [7, 8, 10]]})["determinant"], "-3")
        sol = pt.matrix_tools({"operation": "solve",
                               "a": [[2, 1], [1, 3]], "b": [5, 10]})
        self.assertEqual(sol["solution"], ["1", "3"])
        inv = pt.matrix_tools({"operation": "inverse", "a": [[2, 1], [1, 1]]})
        self.assertEqual(inv["result"], [["1", "-1"], ["-1", "2"]])
        mul = pt.matrix_tools({"operation": "multiply",
                               "a": [["1/2", 2]], "b": [[4], [1]]})
        self.assertEqual(mul["result"], [["4"]])
        frac = pt.matrix_tools({"operation": "solve",
                                "a": [[3, 0], [0, 3]], "b": [1, 2]})
        self.assertEqual(frac["solution"], ["1/3", "2/3"])
        with self.assertRaises(ValueError):  # singular
            pt.matrix_tools({"operation": "inverse", "a": [[1, 2], [2, 4]]})
        with self.assertRaises(ValueError):  # ragged
            pt.matrix_tools({"operation": "transpose", "a": [[1], [1, 2]]})

    def test_vector_tools(self):
        r = pt.vector_tools({"a": [1, 0, 0], "b": [0, 1, 0]})
        self.assertEqual(r["cross_product"], ["0", "0", "1"])
        self.assertAlmostEqual(r["angle_degrees"], 90.0)
        self.assertTrue(r["perpendicular"] and r["verified"])
        par = pt.vector_tools({"a": [2, 4], "b": [1, 2]})
        self.assertTrue(par["parallel"])
        self.assertEqual(par["projection_of_a_onto_b"], ["2", "4"])
        with self.assertRaises(ValueError):
            pt.vector_tools({"a": [0, 0], "b": [1, 2]})

    def test_probability_distributions(self):
        b = pt.probability_distributions(
            {"distribution": "binomial", "n": 10, "p": 0.5, "k": 5})
        self.assertAlmostEqual(b["pmf_p_eq_k"], 252 / 1024, places=12)
        self.assertAlmostEqual(b["mean"], 5.0)
        n = pt.probability_distributions(
            {"distribution": "normal", "mean": 0, "sd": 1, "x": 1.96})
        self.assertAlmostEqual(n["cdf_p_le_x"], 0.975, places=3)
        p = pt.probability_distributions(
            {"distribution": "poisson", "lambda": 3, "k": 2})
        self.assertAlmostEqual(p["pmf_p_eq_k"],
                               math.exp(-3) * 9 / 2, places=12)
        for r in (b, n, p):
            self.assertTrue(r["verified"])

    def test_download_bitrate_units(self):
        r = pt.download_bitrate({"operation": "time", "size_value": 700,
                                 "size_unit": "MB", "speed_value": 10,
                                 "speed_unit": "Mbps"})
        self.assertAlmostEqual(r["seconds"], 560.0)
        # MB/s is 8x Mbps: same numbers, 8x faster.
        fast = pt.download_bitrate({"operation": "time", "size_value": 700,
                                    "size_unit": "MB", "speed_value": 10,
                                    "speed_unit": "MB/s"})
        self.assertAlmostEqual(fast["seconds"], 70.0)
        br = pt.download_bitrate({"operation": "bitrate", "size_value": 100,
                                  "size_unit": "MB",
                                  "duration_seconds": 80})
        self.assertAlmostEqual(br["bitrate_mbps"], 10.0)
        self.assertTrue(all(x["verified"] for x in (r, fast, br)))

    def test_subtitle_shift_clamp_drop_error(self):
        srt = ("1\n00:00:01,000 --> 00:00:02,500\nمرحبا\n\n"
               "2\n00:00:03,000 --> 00:00:04,000\nworld\n")
        r = pt.subtitle_shift_srt({"text": srt, "shift_ms": -1500})
        self.assertEqual(r["clamped"], 1)
        self.assertIn("00:00:00,000 --> 00:00:01,000", r["srt"])
        self.assertIn("مرحبا", r["srt"])
        self.assertTrue(r["verified"])
        dropped = pt.subtitle_shift_srt(
            {"text": srt, "shift_ms": -1500, "on_negative": "drop"})
        self.assertEqual((dropped["dropped"], dropped["cues_out"]), (1, 1))
        with self.assertRaises(ValueError):
            pt.subtitle_shift_srt({"text": srt, "shift_ms": -1500,
                                   "on_negative": "error"})
        with self.assertRaises(ValueError):
            pt.subtitle_shift_srt({"text": "not srt", "shift_ms": 0})

    def test_csv_json_convert(self):
        r = pt.csv_json_convert(
            {"direction": "csv_to_json",
             "text": "name,code,age\nAli,00123,30\nSara,00456,25\n",
             "infer_types": True})
        records = json.loads(r["json"])
        self.assertEqual(records[0], {"name": "Ali", "code": "00123",
                                      "age": 30})  # leading zeros kept
        back = pt.csv_json_convert({"direction": "json_to_csv",
                                    "text": r["json"]})
        self.assertIn("Ali,00123,30", back["csv"])
        self.assertTrue(r["verified"] and back["verified"])
        semi = pt.csv_json_convert({"direction": "csv_to_json",
                                    "text": "a;b\n1;2\n"})
        self.assertEqual(semi["delimiter"], ";")
        with self.assertRaises(ValueError):  # ragged
            pt.csv_json_convert({"direction": "csv_to_json",
                                 "text": "a,b\n1\n"})

    def test_web_escape_codec(self):
        r = pt.web_escape_codec({"mode": "html_escape",
                                 "text": '<a href="x">&</a>'})
        self.assertEqual(r["result"],
                         "&lt;a href=&quot;x&quot;&gt;&amp;&lt;/a&gt;")
        self.assertTrue(r["verified"])
        u = pt.web_escape_codec({"mode": "url_encode", "text": "بغداد city"})
        self.assertTrue(u["result"].endswith("%20city"))
        d = pt.web_escape_codec({"mode": "url_decode", "text": u["result"]})
        self.assertEqual(d["result"], "بغداد city")

    def test_timecode_convert(self):
        r = pt.timecode_convert({"fps": 25, "frames": 90061})
        self.assertEqual(r["timecode"], "01:00:02:11")
        back = pt.timecode_convert({"fps": 25, "timecode": r["timecode"]})
        self.assertEqual(back["frames"], 90061)
        ntsc = pt.timecode_convert({"fps": "23.976",
                                    "timecode": "01:00:00:00"})
        self.assertEqual(ntsc["nominal_fps"], 24)
        self.assertAlmostEqual(ntsc["seconds"], 3603.6, places=1)
        with self.assertRaises(ValueError):  # frame field >= nominal fps
            pt.timecode_convert({"fps": 25, "timecode": "00:00:00:25"})

    def test_resistor_color_code_both_languages(self):
        r = pt.resistor_color_code(
            {"operation": "decode",
             "bands": ["yellow", "violet", "red", "gold"]})
        self.assertEqual(r["resistance_ohms"], "4700")
        self.assertEqual(r["formatted"], "4.7 kΩ")
        ar = pt.resistor_color_code(
            {"operation": "decode",
             "bands": ["أصفر", "بنفسجي", "أحمر", "ذهبي"]})
        self.assertEqual(ar["resistance_ohms"], "4700")
        enc = pt.resistor_color_code(
            {"operation": "encode", "resistance_ohms": 4730,
             "band_count": 5, "tolerance_percent": 1})
        self.assertTrue(enc["exact"] and enc["verified"])
        near = pt.resistor_color_code(
            {"operation": "encode", "resistance_ohms": 4750,
             "band_count": 4, "tolerance_percent": 5})
        self.assertFalse(near["exact"])
        self.assertGreater(float(near["error_percent"]), 0)

    def test_solid_geometry(self):
        s = pt.solid_geometry({"shape": "sphere", "radius": 1})
        self.assertAlmostEqual(s["volume"], 4.18879, places=4)
        c = pt.solid_geometry({"shape": "cylinder", "radius": 2, "height": 5})
        self.assertAlmostEqual(c["volume"], math.pi * 20)
        p = pt.solid_geometry({"shape": "prism_triangular", "base": 6,
                               "triangle_height": 4, "length": 10})
        self.assertEqual(p["volume"], 120.0)
        self.assertTrue(all(x["verified"] for x in (s, c, p)))

    def test_rejections(self):
        bad = [
            (pt.subnet_calc, {"cidr": "10.0.0.0/8", "extra": 1}),
            (pt.cron_next, {"expression": "* * * * *"}),  # no start
            (pt.business_days, {"operation": "add", "start": "2026-01-01",
                                "days": True}),
            (pt.percent_tools, {"operation": "change", "old": 0, "new": 1}),
            (pt.matrix_tools, {"operation": "determinant",
                               "a": [[1, 2]]}),
            (pt.vector_tools, {"a": [1], "b": [1]}),
            (pt.probability_distributions,
             {"distribution": "binomial", "n": 5, "p": 1.5, "k": 1}),
            (pt.download_bitrate, {"operation": "time", "size_value": 1,
                                   "speed_value": 0}),
            (pt.csv_json_convert, {"direction": "csv_to_json",
                                   "text": "x" * 200001}),
            (pt.web_escape_codec, {"mode": "rot13", "text": "x"}),
            (pt.timecode_convert, {"fps": 25}),
            (pt.resistor_color_code, {"operation": "decode",
                                      "bands": ["pink", "red", "red"]}),
            (pt.solid_geometry, {"shape": "sphere", "radius": -1}),
            (pt.identifier_checksum, {"kind": "luhn", "value": "123"}),
        ]
        for fn, args in bad:
            with self.assertRaises(ValueError, msg=f"{fn.__name__} {args}"):
                fn(args)

    def test_registry_catalog_and_no_overlap(self):
        previous = set(DOMAIN_TOOLS) | set(DEEP_TOOLS) | set(FIELD_TOOLS) \
            | set(LEARNING_TOOLS)
        self.assertFalse(set(pt.PRO_TOOLS) & previous)
        self.assertTrue(set(pt.PRO_TOOLS) <= set(powertools.TOOLS))
        self.assertEqual(len(pt.PRO_TOOLS), 17)
        for guide in pt.PRO_SKILL_GUIDES.values():
            for tool in guide["tools"]:
                self.assertIn(tool, pt.PRO_TOOLS)
        src = Path(pt.__file__).read_text(encoding="utf-8")
        for forbidden in ("subprocess", "socket", "urllib.request",
                          "eval(", "exec(", "open("):
            self.assertNotIn(forbidden, src)

    def test_registered_run_and_speed(self):
        r = powertools.run("u_test", {"name": "subnet_calc",
                                      "args": {"cidr": "10.0.0.0/8"}})
        self.assertEqual(r["result"]["usable_hosts"], "16777214")
        t0 = time.perf_counter()
        for _ in range(1000):
            pt.matrix_tools({"operation": "solve",
                             "a": [[2, 1], [1, 3]], "b": [5, 10]})
            pt.cron_next({"expression": "30 9 * * MON-FRI",
                          "start": "2026-12-14T16:00:00", "count": 3})
        ms = (time.perf_counter() - t0) * 1000 / 2000
        print(f"\npro_tools: {len(pt.PRO_TOOLS)} tools, registry "
              f"{len(powertools.TOOLS)}, {ms:.3f} ms/call")
        self.assertLess(ms, 5)


if __name__ == "__main__":
    unittest.main()
