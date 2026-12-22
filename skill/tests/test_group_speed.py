"""Exact-result regression tests for local screening speed improvements."""
import importlib.util
import random
import sys
import unittest
from pathlib import Path
import numpy as np

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))

def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

group = load('group_speed_matcher', 'run_group_ms_screening.py')
openms = load('group_speed_openms', 'extract_openms_feature_table.py')
linker = load('group_speed_linker', 'link_feature_table_to_mgf.py')

class GroupSpeedTests(unittest.TestCase):
    def test_fast_pairing_equals_unpruned_exact_dp_including_ties(self):
        rng = random.Random(20261007)
        for case in range(600):
            # Small mass grids deliberately include ties, duplicates, dense
            # conflicts and inactive peaks; >400 cells exercises the new path.
            observed = sorted(set(100 + rng.randrange(70) * .01 for _ in range(38)))
            reference = sorted(set(100 + rng.randrange(85) * .01 for _ in range(38)))
            tolerance = rng.choice([.001, .01, .03, .06, .2])
            self.assertEqual(group.fragment_pairs(observed, reference, tolerance), group._fragment_pairs_dp(observed, reference, tolerance), case)

    def test_sparse_and_empty_large_reference_results_equal_dp(self):
        observed = [50 + i * 7 for i in range(50)]
        for delta in (0., .02, .06000000005, .060001, 1.):
            reference = [50 + i * 7 + delta for i in range(300)]
            self.assertEqual(group.fragment_pairs(observed, reference, .06), group._fragment_pairs_dp(observed, reference, .06))
        self.assertEqual(group.fragment_pairs([], reference, .06), [])
        self.assertEqual(group.fragment_pairs(observed, [], .06), [])

    def test_one_reference_peak_cannot_match_two_observed_peaks(self):
        observed = [100., 100.01] + [500 + i for i in range(25)]
        reference = [100.005, 150.] + [1500 + i for i in range(25)]
        pairs = group.fragment_pairs(observed, reference, .06)
        self.assertEqual(pairs, group._fragment_pairs_dp(observed, reference, .06))
        self.assertEqual(len(pairs), 1)

    def test_unmatched_index_keeps_first_duplicate_reason_and_row_order(self):
        features = [{'feature_id': 'F1'}, {'feature_id': 'F2'}, {'feature_id': 'F3'}, {'feature_id': 'F2'}, {}]
        matches = [{'feature_id': 'F1'}, {'feature_id': 'F1'}]
        skipped = [{'feature_id': 'F2', 'reason': 'first'}, {'feature_id': 'F2', 'reason': 'later'}]
        self.assertEqual(group.unmatched_rows(features, matches, skipped), [{'feature_id': 'F2', 'reason': 'first'}, {'feature_id': 'F3', 'reason': 'no_reference_passed_group_rule'}, {'feature_id': 'F2', 'reason': 'first'}, {'feature_id': '', 'reason': 'no_reference_passed_group_rule'}])

    def test_eic_sorted_and_unsorted_match_original_mask_exactly(self):
        rng = np.random.default_rng(20261007)
        for sorted_mz in (True, False):
            mz = rng.uniform(50, 1000, 20000)
            if sorted_mz: mz.sort()
            intensity = rng.uniform(-100, 5000, len(mz))
            for target in rng.uniform(50, 1000, 100):
                tolerance = float(rng.uniform(.001, 5))
                mask = np.abs(mz - target) <= tolerance
                expected = float(intensity[mask].sum()) if np.any(mask) else 0.
                self.assertEqual(openms.eic_intensity_sum(mz, intensity, target, tolerance, sorted_mz), expected)

    def test_eic_float_boundaries_empty_and_nan_fallback(self):
        for target, tolerance in ((100., .06), (1e9, .01), (.1, .0001)):
            lo, hi = target - tolerance, target + tolerance
            mz = np.array([np.nextafter(lo, -np.inf), lo, np.nextafter(lo, np.inf), target, np.nextafter(hi, -np.inf), hi, np.nextafter(hi, np.inf)])
            intensity = np.arange(len(mz), dtype=float)
            expected = float(intensity[np.abs(mz - target) <= tolerance].sum())
            self.assertEqual(openms.eic_intensity_sum(mz, intensity, target, tolerance, True), expected)
        self.assertEqual(openms.eic_intensity_sum(np.array([]), np.array([]), 100, .06, True), 0.)
        self.assertEqual(openms.eic_intensity_sum(np.array([100., np.nan]), np.array([1., 2.]), 100, .06, False), 1.)

    def test_replicate_scan_index_equals_original_greedy_score(self):
        import math
        def original(left, right, tolerance):
            if not left or not right: return 0.
            left, right = sorted(left, key=lambda p: p[0]), sorted(right, key=lambda p: p[0])
            ln = math.sqrt(sum(max(i, 0.) for _, i in left))
            rn = math.sqrt(sum(max(i, 0.) for _, i in right))
            if ln <= 0 or rn <= 0: return 0.
            used, dot = set(), 0.
            for mz, intensity in left:
                best, delta_best = -1, tolerance + 1
                for index, (other_mz, _) in enumerate(right):
                    delta = abs(mz - other_mz)
                    if index not in used and delta <= tolerance and delta < delta_best:
                        best, delta_best = index, delta
                if best >= 0:
                    used.add(best)
                    dot += math.sqrt(max(intensity, 0.)) * math.sqrt(max(right[best][1], 0.))
            return dot / (ln * rn)
        rng = random.Random(20261007)
        for case in range(300):
            # Preserve original stable peak order for duplicate masses.
            left = [(100 + rng.randrange(20) * .01, rng.randrange(-2, 100)) for _ in range(40)]
            right = [(100 + rng.randrange(20) * .01, rng.randrange(-2, 100)) for _ in range(50)]
            left.sort(key=lambda p: p[0]); right.sort(key=lambda p: p[0])
            tolerance = rng.choice([.01, .05, .06])
            # Stable sort by mass, not by intensity.
            self.assertEqual(linker.spectrum_cosine(left, right, tolerance), original(left, right, tolerance), case)

    def test_csv_union_keeps_first_seen_column_order(self):
        import tempfile
        import csv
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / 'fields.csv'
            linker.write_csv(file, [{'b': '2', 'a': '1'}, {'c': '3', 'a': '4'}])
            with file.open(encoding='utf-8', newline='') as handle:
                rows = list(csv.reader(handle))
            self.assertEqual(rows, [['b', 'a', 'c'], ['2', '1', ''], ['', '4', '3']])

if __name__ == '__main__': unittest.main()
