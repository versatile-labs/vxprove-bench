import unittest
import causal_eval as c

TOP = """File: x.test
Showing nodes accounting for 2s
      flat  flat%   sum%        cum   cum%
     0.10s  5.00%  5.00%      1.20s 60.00%  github.com/google/uuid.Parse
     0.50s 25.00% 30.00%      0.80s 40.00%  runtime.mallocgc
Duration: 1s, Total samples = 2s (200%)
"""


class T(unittest.TestCase):
    def test_duration(self):
        self.assertAlmostEqual(c.parse_duration("340ms"), 0.34)
        self.assertAlmostEqual(c.parse_duration("1.5s"), 1.5)

    def test_top_and_cum(self):
        _, rows = c.parse_top(TOP)
        self.assertEqual(c.cum_of(rows, r"\.Parse$"), 1.2)
        self.assertIsNone(c.cum_of(rows, r"\.Missing$"))

    def test_speedup_and_prediction(self):
        s = c.function_speedup(1.0, 0.5)
        self.assertAlmostEqual(s, 0.5)
        self.assertAlmostEqual(c.predict_linear(10.0, s), 10.0)
        self.assertEqual(c.predict_linear(10.0, -0.2), 0.0)
        self.assertIsNone(c.predict_linear(None, 0.5))

    def test_direct_speedup_is_clamped(self):
        self.assertEqual(c.direct_speedup(0.3), 0.3)
        self.assertEqual(c.direct_speedup(0.001), 0.02)
        self.assertEqual(c.direct_speedup(0.99), 0.95)

    def test_judge(self):
        self.assertEqual(c.judge(10, 8), "pass")
        self.assertEqual(c.judge(10, 5), "fail")
        self.assertEqual(c.judge(2, 5), "fail")
        self.assertEqual(c.judge(10, 0), "no-real-gain")
        self.assertEqual(c.judge(None, 5), "no-data")


if __name__ == "__main__":
    unittest.main()
