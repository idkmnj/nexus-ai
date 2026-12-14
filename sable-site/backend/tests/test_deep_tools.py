import math
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from modules import deep_tools as dt
from modules import powertools


class DeepToolsTest(unittest.TestCase):
    def test_regression_exact_line(self):
        r = dt.stats_regression({"x": [1, 2, 3, 4], "y": [3, 5, 7, 9]})
        self.assertAlmostEqual(r["slope"], 2.0)
        self.assertAlmostEqual(r["intercept"], 1.0)
        self.assertAlmostEqual(r["pearson_r"], 1.0)
        self.assertTrue(r["verified"])

    def test_molar_mass(self):
        r = dt.molar_mass({"formula": "Ca(OH)2"})
        self.assertAlmostEqual(r["molar_mass_g_per_mol"], 74.092, places=2)
        self.assertEqual(r["composition"], {"Ca": 1, "O": 2, "H": 2})
        r2 = dt.molar_mass({"formula": "C6H12O6"})
        self.assertAlmostEqual(r2["molar_mass_g_per_mol"], 180.156, places=2)
        for bad in ["Ca(OH2", "Xx2", "H2O)", "", "2H"]:
            with self.assertRaises(ValueError):
                dt.molar_mass({"formula": bad})

    def test_npv_irr(self):
        r = dt.npv_irr({"cashflows": [-1000, 600, 600], "discount_rate_percent": 10})
        self.assertAlmostEqual(r["npv"], -1000 + 600 / 1.1 + 600 / 1.21, places=6)
        self.assertTrue(r["irr_verified"])
        self.assertAlmostEqual(r["irr_percent"], 13.066, places=2)
        r2 = dt.npv_irr({"cashflows": [100, 100]})
        self.assertIsNone(r2["irr_percent"])

    def test_projectile(self):
        r = dt.projectile({"speed_mps": 20, "angle_deg": 45})
        self.assertAlmostEqual(r["range_m"], 400 / 9.80665, places=4)
        self.assertTrue(r["verified"])

    def test_contrast(self):
        r = dt.contrast_wcag({"foreground": "#000000", "background": "#ffffff"})
        self.assertAlmostEqual(r["contrast_ratio"], 21.0, places=4)
        self.assertTrue(r["aaa_normal_text"])
        with self.assertRaises(ValueError):
            dt.contrast_wcag({"foreground": "black", "background": "#fff"})

    def test_timezone_baghdad_to_utc(self):
        r = dt.timezone_convert({"datetime": "2026-12-14T16:00:00",
                                 "from_tz": "Asia/Baghdad", "to_tz": "UTC"})
        self.assertIn("2026-12-14T13:00:00", r["converted"])
        with self.assertRaises(ValueError):
            dt.timezone_convert({"datetime": "2026-12-14T16:00:00",
                                 "from_tz": "Nowhere/X", "to_tz": "UTC"})

    def test_geo_bearing_baghdad_basra(self):
        r = dt.geo_bearing({"lat1": 33.3152, "lon1": 44.3661,
                            "lat2": 30.5085, "lon2": 47.7804})
        self.assertTrue(420 < r["distance_km"] < 460)
        self.assertEqual(r["compass"], "SE")

    def test_password_entropy_no_echo(self):
        r = dt.password_entropy({"password": "correct horse battery staple 9!"})
        self.assertNotIn("correct", str(r))
        self.assertGreater(r["entropy_bits_estimate"], 80)
        weak = dt.password_entropy({"password": "123456"})
        self.assertEqual(weak["band"], "very weak")

    def test_readability_arabic(self):
        r = dt.readability({"text": "العراق بلد عظيم. بغداد عاصمته وتاريخها طويل."})
        self.assertEqual(r["sentences"], 2)
        self.assertGreater(r["arabic_letter_ratio"], 0.9)

    def test_registered_and_fast(self):
        for name in dt.DEEP_TOOLS:
            self.assertIn(name, powertools.TOOLS)
        t0 = time.perf_counter()
        for _ in range(1000):
            dt.molar_mass({"formula": "C6H12O6"})
            dt.stats_regression({"y": [1, 2, 3, 4, 5]})
        per_call_ms = (time.perf_counter() - t0) * 1000 / 2000
        self.assertLess(per_call_ms, 1.0, f"{per_call_ms:.3f} ms/call")

    def test_rejections(self):
        cases = [
            (dt.stats_regression, {"y": [1]}),
            (dt.stats_regression, {"x": [1, 1], "y": [2, 3]}),
            (dt.npv_irr, {"cashflows": [100]}),
            (dt.projectile, {"speed_mps": -1, "angle_deg": 45}),
            (dt.geo_bearing, {"lat1": 999, "lon1": 0, "lat2": 0, "lon2": 0}),
            (dt.readability, {"text": ""}),
        ]
        for fn, args in cases:
            with self.assertRaises(ValueError):
                fn(args)


if __name__ == "__main__":
    unittest.main()
