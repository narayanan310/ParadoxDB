import unittest

try:
    from hypothesis import given, settings, strategies as st
except ImportError:
    st = None

from test_core import get_z3, oracle_check


@unittest.skipUnless(st, "Install Hypothesis to run generated cases")
class HypothesisAgreement(unittest.TestCase):
    if st:
        @settings(max_examples=150, deadline=None, derandomize=True)
        @given(st.lists(st.integers(1, 5), max_size=6), st.integers(0, 15))
        def test_certification_matches_direct_inventory_oracle(self, units, threshold):
            self.assertTrue(oracle_check(units, threshold, "z3" if get_z3() else "finite"))
    else:
        def test_certification_matches_direct_inventory_oracle(self):
            pass
