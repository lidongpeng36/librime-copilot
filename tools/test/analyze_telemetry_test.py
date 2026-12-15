"""The analyser's derived columns.

`analyze_telemetry.py` is the component that turns the log into a decision,
and it had no tests until this file. Every case here is a line shape the live
log actually produces.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# analyze_telemetry.py is a script, not a package module: load it by path.
_SPEC = importlib.util.spec_from_file_location(
    "analyze_telemetry", Path(__file__).resolve().parents[1] / "analyze_telemetry.py")
analyze = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(analyze)


def load_one(event: dict) -> sqlite3.Row:
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript(analyze.SCHEMA)
    analyze._load_event_line(db, event)
    return db.execute("SELECT * FROM ev").fetchone()


class DeclineKind(unittest.TestCase):
    """margin 0.0 means the model AGREED with the head, not that a challenger
    lost by a hair. Lowering the margin fixes the second and does nothing for
    the first."""

    def test_agreement_is_labelled_agreed(self):
        row = load_one({
            "v": 3, "sel": "月度", "sel_idx": 1, "top": ["阅读", "月度"],
            "llm": {"incumbent": "阅读", "best": "阅读", "best_from": 0,
                    "margin": 0.0, "skip": "margin", "n_scored": 4, "dropped": []},
        })
        self.assertEqual(row["decline_kind"], "agreed")
        self.assertEqual(row["best_is_sel"], 0)

    def test_a_blocked_pick_the_user_then_chose_is_the_recoverable_case(self):
        row = load_one({
            "v": 3, "sel": "那里", "sel_idx": 1, "top": ["哪里", "那里"],
            "llm": {"incumbent": "哪里", "best": "那里", "best_from": 1,
                    "margin": 0.8799, "skip": "margin", "dropped": []},
        })
        self.assertEqual(row["decline_kind"], "blocked")
        self.assertEqual(row["best_is_sel"], 1)
        self.assertAlmostEqual(row["llm_margin"], 0.8799)

    def test_a_promotion_is_not_a_decline(self):
        row = load_one({
            "v": 3, "sel": "想", "sel_idx": 0, "top": ["想", "先"],
            "llm": {"text": "想", "incumbent": "先", "best": "想", "best_from": 2,
                    "from": 2, "margin": 2.13, "skip": "none", "dropped": []},
        })
        self.assertIsNone(row["decline_kind"])


class SpanGate(unittest.TestCase):
    def test_the_users_choice_among_the_dropped_is_flagged(self):
        row = load_one({
            "v": 3, "sel": "管理", "sel_idx": 2, "top": ["管理业", "grliye", "管理"],
            "llm": {"incumbent": "管理业", "best": "管理业", "margin": 0.0,
                    "skip": "margin", "dropped": ["管理", "惯例"]},
        })
        self.assertEqual(row["llm_dropped_n"], 2)
        self.assertEqual(row["sel_in_dropped"], 1)

    def test_an_empty_gate_flags_nothing(self):
        row = load_one({
            "v": 3, "sel": "故意", "sel_idx": 1, "top": ["顾忌", "故意"],
            "llm": {"incumbent": "顾忌", "best": "故意", "margin": 3.4,
                    "skip": "none", "text": "故意", "from": 1, "dropped": []},
        })
        self.assertEqual(row["llm_dropped_n"], 0)
        self.assertEqual(row["sel_in_dropped"], 0)


class EngageSkip(unittest.TestCase):
    def test_the_top_level_reason_lands_in_its_own_column(self):
        # NOT in `llm_skip`: that column holds Decide()'s verdict and the two
        # are different quantities.
        row = load_one({"v": 3, "sel": "页", "sel_idx": 1, "top": ["也", "页"],
                        "llm_skip": "noctx"})
        self.assertEqual(row["engage_skip"], "noctx")
        self.assertIsNone(row["llm_skip"])
        self.assertEqual(row["llm"], 0)


class Version2Compatibility(unittest.TestCase):
    """v2 lines outlive the code that wrote them; a v3 reader must report the
    new columns as unavailable, never as zero."""

    def test_a_v2_line_loads_with_the_new_columns_null(self):
        row = load_one({
            "v": 2, "sel": "那里", "sel_idx": 1, "top": ["哪里", "那里"],
            "llm": {"incumbent": "哪里", "margin": 0.8799, "skip": "margin",
                    "n_scored": 3, "us": 21508},
        })
        self.assertIsNone(row["llm_best"])
        self.assertIsNone(row["engage_skip"])
        # decline_kind cannot be derived without `best`, and must not guess.
        self.assertIsNone(row["decline_kind"])


def load_all(events: list[dict], stats: list[dict]) -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript(analyze.SCHEMA)
    for e in events:
        analyze._load_event_line(db, e)
    for s in stats:
        analyze._load_stats_line(db, s)
    return db


class AccuracyLine(unittest.TestCase):
    """The number the whole plugin is optimized for, which the report never
    stated. Misses are recorded in full, so it needs no sampling and no
    scaling -- successes - misses over segments, exactly."""

    def test_legacy_stats_cannot_supply_exact_accuracy(self):
        db = load_all(
            events=[
                {"v": 3, "sel": "那里", "sel_idx": 1, "top": ["哪里", "那里"]},
                {"v": 3, "sel": "管理", "sel_idx": 2, "top": ["管理业", "管理"]},
                # a promotion the user accepted: a success, and recorded
                {"v": 3, "sel": "想", "sel_idx": 0, "top": ["想", "先"],
                 "llm": {"text": "想", "from": 2, "skip": "none", "best": "想",
                         "incumbent": "先", "dropped": []}},
            ],
            stats=[{"v": 3, "type": "stats", "ts": "t", "segments": 10,
                    "llm_acted": 8, "skip_counts": {"cold": 2},
                    "us_p50": 7723.0, "us_p95": 21472.0}],
        )
        self.assertIsNone(analyze.accuracy_line(db))

    def test_no_stats_lines_means_no_number_rather_than_a_wrong_one(self):
        db = load_all(events=[{"v": 3, "sel": "那里", "sel_idx": 1, "top": []}],
                      stats=[])
        self.assertIsNone(analyze.accuracy_line(db))


class DeclineSplit(unittest.TestCase):
    def test_the_split_counts_both_kinds_and_the_recoverable_subset(self):
        db = load_all(
            events=[
                {"v": 3, "sel": "月度", "sel_idx": 1, "top": ["阅读", "月度"],
                 "llm": {"incumbent": "阅读", "best": "阅读", "margin": 0.0,
                         "skip": "margin", "n_scored": 4, "dropped": []}},
                {"v": 3, "sel": "那里", "sel_idx": 1, "top": ["哪里", "那里"],
                 "llm": {"incumbent": "哪里", "best": "那里", "margin": 0.88,
                         "skip": "margin", "dropped": []}},
                {"v": 3, "sel": "别的", "sel_idx": 3, "top": ["哪里", "那里"],
                 "llm": {"incumbent": "哪里", "best": "那里", "margin": 1.6,
                         "skip": "margin", "dropped": []}},
            ],
            stats=[],
        )
        split = analyze.decline_split(db)
        self.assertEqual(split["agreed"], 1)
        self.assertEqual(split["blocked"], 2)
        self.assertEqual(split["blocked_and_wanted"], 1)
        # The one the user wanted scored 0.88, so it comes back at a
        # threshold of 0.5 and not at 1.0. Getting this backwards is easy and
        # would make the report recommend a threshold that changes nothing.
        self.assertEqual(split["recovered_at"][0.5], 1)
        self.assertEqual(split["recovered_at"][1.0], 0)


class LoweringTheThresholdHasTwoSides(unittest.TestCase):
    """`recovered_at` counts only what a lower margin would WIN, and the cases
    it would LOSE are the ones ShouldRecord samples at 1-in-`sample_ok`
    (telemetry_event.h:235 keeps every promotion and every miss, and only one
    plain success in N). Counting the two sides off the same raw log therefore
    understates the harm `sample_ok`-fold, which is how a one-sided number gets
    read as a recommendation.

    Back-tested against the one threshold change with a known answer: over the
    pre-2026-08-28 log the naive count predicted 78% for the [1.0, 2.0) band,
    the weighted count predicted 38%, and the band measured 66% once margin
    actually moved to 1.0. Both bounds are wrong; only the naive one is wrong
    in the direction that argues for the change.
    """

    def _split(self, sample_ok=20):
        db = sqlite3.connect(":memory:")
        db.executescript(analyze.SCHEMA)
        for e in [
            # The model was right and the user reached past the head for it.
            # sel_idx != 0, so ShouldRecord kept it in full: weight 1.
            {"v": 3, "sel": "那里", "sel_idx": 1, "top": ["哪里", "那里"],
             "llm": {"incumbent": "哪里", "best": "那里", "margin": 0.6,
                     "skip": "margin", "n_scored": 4, "dropped": []}},
            # The model was wrong and the user took the head. sel_idx == 0 and
            # nothing was promoted, so this is the 1-in-N sampled case: one
            # observation stands for `sample_ok` of them.
            {"v": 3, "sel": "哪里", "sel_idx": 0, "top": ["哪里", "那里"],
             "llm": {"incumbent": "哪里", "best": "那里", "margin": 0.7,
                     "skip": "margin", "n_scored": 4, "dropped": []}},
            # The model was wrong and the user took neither. Kept in full.
            {"v": 3, "sel": "别的", "sel_idx": 3, "top": ["哪里", "那里"],
             "llm": {"incumbent": "哪里", "best": "那里", "margin": 0.8,
                     "skip": "margin", "n_scored": 4, "dropped": []}},
        ]:
            analyze._load_event_line(db, e)
        return analyze.decline_split(db, sample_ok=sample_ok)

    def test_the_harm_side_is_counted_at_all(self):
        at = self._split()["blocked_at"][0.5]
        self.assertEqual(at["obs_helped"], 1)
        self.assertEqual(at["obs_hurt_head"], 1)
        self.assertEqual(at["obs_hurt_other"], 1)

    def test_a_decline_the_user_resolved_on_the_head_is_weighted(self):
        at = self._split(sample_ok=20)["blocked_at"][0.5]
        # 1 * 20 for the sampled head-pick, plus 1 for the third candidate.
        self.assertEqual(at["w_hurt"], 20)
        self.assertEqual(at["w_other"], 1)
        self.assertEqual(at["w_helped"], 1)

    def test_the_weight_follows_sample_ok_rather_than_being_hard_coded(self):
        self.assertEqual(self._split(sample_ok=1)["blocked_at"][0.5]["w_hurt"], 1)
        self.assertEqual(self._split(sample_ok=50)["blocked_at"][0.5]["w_hurt"], 50)

    def test_both_bounds_are_reported_and_the_naive_one_is_the_optimistic_one(self):
        at = self._split()["blocked_at"][0.5]
        # naive: 1 of 3 raw observations. weighted: 1 of 22.
        self.assertAlmostEqual(at["naive_accept"], 1 / 3)
        self.assertAlmostEqual(at["weighted_accept"], 1 / 22)
        self.assertGreater(at["naive_accept"], at["weighted_accept"])

    def test_a_threshold_above_every_blocked_margin_promotes_nothing(self):
        at = self._split()["blocked_at"][1.0]
        self.assertEqual((at["obs_helped"], at["obs_hurt_head"], at["obs_hurt_other"]),
                         (0, 0, 0))
        self.assertIsNone(at["naive_accept"])
        self.assertIsNone(at["weighted_accept"])

    def test_recovered_at_keeps_meaning_the_benefit_side_alone(self):
        split = self._split()
        self.assertEqual(split["recovered_at"][0.5], split["blocked_at"][0.5]["obs_helped"])


class LatencySplit(unittest.TestCase):
    """v7 splits `llm.us` into the wait for LlmScorer's model mutex and the work
    under it, and records whether the batch reached llama_decode at all. Before
    it, production running ~5x tools/bench_scorer.cc on the same batch geometry
    was unattributable -- the timer wrapped both halves, and the decode/no-decode
    split had to be inferred from candidate CHARACTER counts."""

    def _db(self, events):
        db = sqlite3.connect(":memory:")
        db.executescript(analyze.SCHEMA)
        for e in events:
            analyze._load_event_line(db, e)
        return db

    @staticmethod
    def _scored(us, lock_us=None, work_us=None, n_decoded=None):
        llm = {"incumbent": "哪", "best": "哪", "text": "哪", "from": 1,
               "margin": 3.0, "skip": "none", "n_scored": 4, "dropped": [], "us": us}
        for k, v in (("lock_us", lock_us), ("work_us", work_us), ("n_decoded", n_decoded)):
            if v is not None:
                llm[k] = v
        return {"v": 7, "sel": "哪", "sel_idx": 0, "top": ["哪"], "llm_skip": "none",
                "llm": llm}

    def test_a_decodeless_batch_is_its_own_bucket(self):
        db = self._db([self._scored(180, 0, 175, 0) for _ in range(3)]
                      + [self._scored(11400, 100, 11200, 4) for _ in range(2)])
        rows = {r[0]: r for r in analyze.latency_split(db)}
        self.assertEqual(rows["no decode"][1], 3)
        self.assertEqual(rows["1-4 tokens"][1], 2)
        self.assertEqual(rows["no decode"][2], 180)
        self.assertEqual(rows["1-4 tokens"][2], 11400)

    def test_zero_decoded_tokens_is_a_measurement_not_a_missing_one(self):
        # The whole cheap mode reports n_decoded == 0. Treating it as absent
        # would hide exactly the half this field was added to name.
        row = load_one(self._scored(180, 0, 175, 0))
        self.assertEqual(row["llm_n_decoded"], 0)
        self.assertEqual(row["llm_lock_us"], 0)

    def test_a_v6_line_carries_none_of_the_three(self):
        row = load_one({"v": 6, "sel": "哪", "sel_idx": 0, "top": ["哪"],
                        "llm_skip": "none",
                        "llm": {"incumbent": "哪", "best": "哪", "text": "哪",
                                "from": 1, "margin": 3.0, "skip": "none",
                                "n_scored": 4, "dropped": [], "us": 11400}})
        self.assertIsNone(row["llm_lock_us"])
        self.assertIsNone(row["llm_work_us"])
        self.assertIsNone(row["llm_n_decoded"])

    def test_a_line_without_the_split_is_left_out_of_the_table(self):
        db = self._db([self._scored(11400)])          # v7 shape, nothing measured
        self.assertEqual(analyze.latency_split(db), [])

    def test_the_section_says_so_rather_than_printing_an_empty_table(self):
        db = self._db([self._scored(11400)])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            analyze._print_latency_split(db)
        self.assertIn("no v7 line yet", buf.getvalue())

    def test_a_lock_dominated_call_points_at_the_warm_trigger(self):
        db = self._db([self._scored(11400, 9100, 2200, 4) for _ in range(analyze.MIN_N)])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            analyze._print_latency_split(db)
        out = buf.getvalue()
        self.assertIn("WarmRerankContext", out)
        self.assertNotIn("has to be explained by something inside the lock", out)

    def test_an_uncontended_lock_points_away_from_scheduling(self):
        db = self._db([self._scored(11400, 40, 11300, 4) for _ in range(analyze.MIN_N)])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            analyze._print_latency_split(db)
        out = buf.getvalue()
        self.assertIn("inside the lock", out)
        self.assertNotIn("WarmRerankContext", out)

    def test_a_handful_of_scorings_gets_no_share(self):
        db = self._db([self._scored(11400, 9100, 2200, 4)])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            analyze._print_latency_split(db)
        self.assertIn("shares withheld", buf.getvalue())


class WarmSplit(unittest.TestCase):
    """v8. Both backends re-decode the whole context on every warm, and whether
    that is worth fixing depends on how often the new context merely extends the
    old one -- which nothing could see before these counters."""

    def _db(self, warm_counts_list):
        db = sqlite3.connect(":memory:")
        db.executescript(analyze.SCHEMA)
        for i, wc in enumerate(warm_counts_list):
            analyze._load_stats_line(db, {
                "v": 8, "type": "stats", "ts": f"2026-09-04T10:0{i}:00+0800",
                "segments": 10, "llm_acted": 10, "warm_counts": wc,
                "warm_extend_chars_p50": 3.0})
        return db

    def test_the_three_classes_are_summed_across_windows(self):
        db = self._db([{"extend": 2, "rebuild": 1}, {"extend": 3, "dedup": 4}])
        self.assertEqual(dict(analyze.warm_split(db)),
                         {"extend": 5, "rebuild": 1, "dedup": 4})

    def test_a_v7_line_contributes_no_rows(self):
        # "not measured" is not "zero": a recorder that predates the counters
        # must not read as a machine whose warms never extended.
        db = sqlite3.connect(":memory:")
        db.executescript(analyze.SCHEMA)
        analyze._load_stats_line(db, {"v": 7, "type": "stats", "ts": "t",
                                      "segments": 10, "llm_acted": 10})
        self.assertEqual(analyze.warm_split(db), [])

    def test_a_malformed_warm_counts_rejects_the_line(self):
        db = sqlite3.connect(":memory:")
        db.executescript(analyze.SCHEMA)
        with self.assertRaises(ValueError):
            analyze._load_stats_line(db, {"v": 8, "type": "stats", "ts": "t",
                                          "segments": 1, "llm_acted": 1,
                                          "warm_counts": {"extend": "many"}})

    def test_no_v8_line_says_so_rather_than_printing_zeroes(self):
        db = sqlite3.connect(":memory:")
        db.executescript(analyze.SCHEMA)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            analyze._print_warm_split(db)
        self.assertIn("no v8 line yet", buf.getvalue())

    def test_a_handful_of_warms_gets_counts_but_no_rates(self):
        db = self._db([{"extend": 2, "rebuild": 1}])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            analyze._print_warm_split(db)
        self.assertIn("withheld as evidence", buf.getvalue())

    def test_a_low_extend_share_points_at_the_design_records_warning(self):
        # The design says not to build an incremental prefill on a small
        # `extend` share, and the report should say so rather than leaving the
        # reader to remember it.
        db = self._db([{"extend": 3, "rebuild": 60}])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            analyze._print_warm_split(db)
        self.assertIn("Below a fifth", buf.getvalue())

    def test_a_high_extend_share_does_not_carry_that_warning(self):
        db = self._db([{"extend": 40, "rebuild": 10}])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            analyze._print_warm_split(db)
        self.assertNotIn("Below a fifth", buf.getvalue())


class ImpliedSampleOk(unittest.TestCase):
    """`sample_ok` is a schema key the log does not carry, so the report has to
    be told it -- and a wrong value silently scales one side of the table
    above. The stats lines make it checkable: they count EVERY segment, so
    `(segments - fully_recorded) / sampled` recovers the factor that was
    actually in force."""

    def _db(self, events, segments):
        db = sqlite3.connect(":memory:")
        db.executescript(analyze.SCHEMA)
        for e in events:
            analyze._load_event_line(db, e)
        analyze._load_stats_line(db, {"v": 6, "type": "stats", "ts": "2026-09-01T10:00:00+0800",
                                      "segments": segments, "llm_acted": segments})
        return db

    def test_the_factor_is_recovered_from_the_stats_denominator(self):
        # 2 misses (kept in full) + 3 sampled hits, over 62 real segments:
        # (62 - 2) / 3 = 20.
        events = [{"v": 6, "sel": "那", "sel_idx": 1, "top": ["哪", "那"]},
                  {"v": 6, "sel": "那", "sel_idx": 2, "top": ["哪", "个", "那"]}]
        events += [{"v": 6, "sel": "哪", "sel_idx": 0, "top": ["哪"]}] * 3
        self.assertAlmostEqual(analyze.implied_sample_ok(self._db(events, 62)), 20.0)

    def test_a_promotion_the_user_took_at_the_head_is_not_a_sampled_hit(self):
        # sel_idx == 0 but promoted, so ShouldRecord kept it in full.
        events = [{"v": 6, "sel": "那", "sel_idx": 0, "top": ["那"],
                   "llm_skip": "none",
                   "llm": {"incumbent": "哪", "text": "那", "best": "那", "from": 1,
                           "margin": 3.0, "skip": "none", "n_scored": 4, "dropped": []}}]
        events += [{"v": 6, "sel": "哪", "sel_idx": 0, "top": ["哪"]}] * 2
        # (21 - 1) / 2 = 10, not (21 - 0) / 3.
        self.assertAlmostEqual(analyze.implied_sample_ok(self._db(events, 21)), 10.0)

    def test_no_sampled_hits_means_no_estimate_rather_than_a_division(self):
        events = [{"v": 6, "sel": "那", "sel_idx": 1, "top": ["哪", "那"]}]
        self.assertIsNone(analyze.implied_sample_ok(self._db(events, 5)))

    def test_no_stats_lines_means_no_estimate(self):
        db = sqlite3.connect(":memory:")
        db.executescript(analyze.SCHEMA)
        analyze._load_event_line(db, {"v": 6, "sel": "哪", "sel_idx": 0, "top": ["哪"]})
        self.assertIsNone(analyze.implied_sample_ok(db))




def complete_current_fixture(e, machine, index):
    """Supply v9 metadata for historical version/report fixtures only.

    Dedicated quality tests below deliberately pass malformed v9 rows raw.
    """
    e = dict(e)
    if e.get("type") == "stats" and not isinstance(e.get("segments"), int):
        return e
    if e.get("v", 1) < 9:
        return e
    session = f"fixture-{machine}"
    e.setdefault("machine", machine)
    e.setdefault("schema", "test")
    e.setdefault("session_id", session)
    e.setdefault("window_id", f"{session}:w:1")
    e.setdefault("record_id", e["window_id"] if e.get("type") == "stats" else f"{session}:e:{index}")
    e.setdefault("build_id", "test-build")
    e.setdefault("config_id", "test-config")
    if e.get("type") == "stats":
        e.setdefault("config", {"sample_ok": 20})
        e.setdefault("selections", e["segments"])
        e.setdefault("first_selected", max(0, e["segments"] - 1))
        e.setdefault("nonfirst_selected", min(1, e["segments"]))
        e.setdefault("bailouts", 0)
        e.setdefault("missing_candidates", 0)
        e.setdefault("events_dropped", 0)
        e.setdefault("untraced", e["segments"] - e["llm_acted"] - sum((e.get("skip_counts") or {}).values()))
        e.setdefault("context_gate_counts", {})
    else:
        e.setdefault("sel_idx", 0)
        e.setdefault("sel", "")
        e.setdefault("top", [])
        e.setdefault("sample_every", 1)
    return e


def load_files(files: dict) -> sqlite3.Connection:
    """Run the real `load()` over temp files named as the machines are named.

    Not `load_one`: version accounting has to happen where the file name is
    known, because a stats line carries no `machine` of its own.
    """
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for name, lines in files.items():
            p = Path(tmp) / name
            p.write_text("".join(json.dumps(complete_current_fixture(line, Path(name).stem, i)) + "\n" for i, line in enumerate(lines)), encoding="utf-8")
            paths.append(str(p))
        db, _ = analyze.load(paths)
    return db


class RecorderVersions(unittest.TestCase):
    """A machine whose dylib predates the current schema keeps recording, and
    every v3 column it writes is silently absent. Nothing else in the report
    says so -- the engagement rate merely looks wrong, which is an inference,
    not a statement."""

    def test_a_machine_writing_the_previous_schema_is_named_stale(self):
        current = analyze.SCHEMA_VERSION
        db = load_files({
            "New.jsonl": [{"v": current, "ts": "2026-08-21T10:00:00+0800", "machine": "New",
                           "sel": "想", "sel_idx": 0, "top": ["想"]}],
            "Old.jsonl": [{"v": current - 1, "ts": "2026-08-21T10:00:00+0800", "machine": "Old",
                           "sel": "想", "sel_idx": 0, "top": ["想"]}],
        })
        report = {r[0]: r for r in analyze.recorder_report(db)}
        self.assertEqual(report["Old"][1], current - 1)
        self.assertTrue(report["Old"][3])
        self.assertEqual(report["New"][1], current)
        self.assertFalse(report["New"][3])

    def test_a_machine_that_upgraded_is_judged_on_its_latest_line(self):
        current = analyze.SCHEMA_VERSION
        db = load_files({
            "Mac-Mini.jsonl": [
                {"v": current - 1, "ts": "2026-08-20T10:00:00+0800", "machine": "Mac-Mini",
                 "sel": "想", "sel_idx": 0, "top": ["想"]},
                {"v": current, "ts": "2026-08-21T10:00:00+0800", "machine": "Mac-Mini",
                 "sel": "想", "sel_idx": 0, "top": ["想"]},
            ],
        })
        machine, latest_v, lines, stale, behind = analyze.recorder_report(db)[0]
        self.assertEqual((machine, latest_v, lines, behind), ("Mac-Mini", current, 2, 1))
        self.assertFalse(stale)

    def test_a_stats_line_is_attributed_to_the_file_it_came_from(self):
        current = analyze.SCHEMA_VERSION
        db = load_files({
            "Mac-Mini.jsonl": [{"v": current - 1, "type": "stats", "ts": "2026-08-20T15:29:03+0800",
                                "segments": 6, "llm_acted": 5}],
        })
        self.assertEqual(analyze.recorder_report(db), [("Mac-Mini", current - 1, 1, True, 1)])

    def test_an_unparseable_line_is_not_counted_as_a_recorded_line(self):
        db = load_files({
            "Mac-Mini.jsonl": [{"v": analyze.SCHEMA_VERSION, "type": "stats",
                                "ts": "2026-08-21T10:00:00+0800", "segments": "not a number"}],
        })
        self.assertEqual(analyze.recorder_report(db), [])


class FetchTruncation(unittest.TestCase):
    """v5's `trunc_counts` / `depth_p50` -- the unbiased half of the
    truncation question. The same two facts are on every Event, but the event
    stream is sampled (ShouldRecord keeps misses and promotions and only 1 in
    `sample_ok` plain successes), so a share computed from it is biased toward
    the hard cases -- the ones carrying least context."""

    def test_trunc_counts_are_flattened_into_their_own_table(self):
        db = load_all(events=[], stats=[
            {"v": 5, "type": "stats", "ts": "t1", "segments": 100, "llm_acted": 80,
             "trunc_counts": {"screen": 60, "full": 30, "unknown": 10},
             "depth_p50": 3.0, "depth_p95": 6.0},
            {"v": 5, "type": "stats", "ts": "t2", "segments": 50, "llm_acted": 40,
             "trunc_counts": {"screen": 40, "full": 10},
             "depth_p50": 2.0, "depth_p95": 5.0},
        ])
        rows = dict(db.execute(
            "SELECT kind, SUM(count) FROM trunc GROUP BY kind").fetchall())
        self.assertEqual(rows, {"screen": 100, "full": 40, "unknown": 10})

    def test_the_depth_travels_on_the_stats_row(self):
        db = load_all(events=[], stats=[
            {"v": 5, "type": "stats", "ts": "t", "segments": 10, "llm_acted": 8,
             "trunc_counts": {"screen": 10}, "depth_p50": 3.0, "depth_p95": 6.0},
        ])
        row = db.execute("SELECT depth_p50, depth_p95 FROM stats").fetchone()
        self.assertEqual((row["depth_p50"], row["depth_p95"]), (3.0, 6.0))

    def test_a_v4_line_loads_unchanged_and_reports_no_depth(self):
        # Files outlive the code that wrote them: a machine on an older dylib
        # keeps writing v4, and its lines must still count toward `segments`.
        db = load_all(events=[], stats=[
            {"v": 4, "type": "stats", "ts": "t", "segments": 10, "llm_acted": 8,
             "skip_counts": {"cold": 2}, "us_p50": 4.0, "us_p95": 11.0},
        ])
        row = db.execute("SELECT segments, depth_p50 FROM stats").fetchone()
        self.assertEqual(row["segments"], 10)
        self.assertIsNone(row["depth_p50"])
        self.assertEqual(db.execute("SELECT COUNT(*) FROM trunc").fetchone()[0], 0)

    def test_a_malformed_trunc_counts_is_rejected_whole(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.executescript(analyze.SCHEMA)
        with self.assertRaises(ValueError):
            analyze._load_stats_line(db, {
                "v": 5, "type": "stats", "ts": "t", "segments": 10, "llm_acted": 8,
                "trunc_counts": {"screen": 10, "full": "lots"}})
        # Nothing half-written: the `stats` row must not survive a
        # trunc_counts entry that failed validation, exactly as skip_counts
        # already guarantees -- the caller catches the exception and has no
        # transaction to roll back.
        self.assertEqual(db.execute("SELECT COUNT(*) FROM stats").fetchone()[0], 0)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM trunc").fetchone()[0], 0)


    def test_the_section_prints_against_a_plain_tuple_connection(self):
        """`load()` leaves the default row_factory; load_all() above sets
        sqlite3.Row. A report that indexes rows by name passes every test here
        and crashes on the first real file, which is how this test came to
        exist -- caught by running the tool, not by running the suite."""
        db = sqlite3.connect(":memory:")  # deliberately NO row_factory
        db.executescript(analyze.SCHEMA)
        analyze._load_stats_line(db, {
            "v": 5, "type": "stats", "ts": "t", "segments": 100, "llm_acted": 80,
            "trunc_counts": {"screen": 60, "full": 40},
            "depth_p50": 3.0, "depth_p95": 6.0})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            analyze._print_fetch_truncation(db)
        out = buf.getvalue()
        self.assertIn("screen", out)
        self.assertIn("3.0", out)

    def _guidance(self, trunc_counts):
        db = sqlite3.connect(":memory:")
        db.executescript(analyze.SCHEMA)
        analyze._load_stats_line(db, {
            "v": 5, "type": "stats", "ts": "t", "segments": 100, "llm_acted": 80,
            "trunc_counts": trunc_counts})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            analyze._print_fetch_truncation(db)
        return buf.getvalue()

    # The guidance was INVERTED when this section was written: it told the
    # reader that a config-dominated profile meant reaching deeper would not
    # pay, when config is the one bucket where it demonstrably does -- the
    # source had more text and prefix_chars cut it, and 8 -> 64 characters is
    # the +2.47 result. Caught on 2026-08-27 against real data that landed in
    # exactly this bucket. One test per branch, because an untested branch is
    # how it survived review in the first place.
    def test_config_dominant_points_at_raising_the_cap(self):
        out = self._guidance({"config": 60, "screen": 30, "full": 10})
        self.assertIn("prefix_chars", out)
        self.assertIn("8 -> 64", out)
        self.assertNotIn("buys nothing", out)

    def test_config_dominant_does_not_still_call_the_lever_unwired(self):
        """The guidance said `context_chars` "is not yet a term in copilot.cc's
        prefix_chars max, so the fetch stops at 8 whatever it says". That was
        true until 2026-08-28 and is the sentence a reader acts on; leaving it
        after SurroundingPrefixChars folded the term in would send them to
        re-do work already done, and hide that pre-2026-08-28 counts describe a
        fetch the current build no longer makes."""
        out = self._guidance({"config": 60, "screen": 30, "full": 10})
        self.assertNotIn("not yet a term", out)
        self.assertIn("2026-08-28", out)

    def test_screen_dominant_says_the_cap_is_not_the_lever(self):
        out = self._guidance({"screen": 60, "config": 30, "full": 10})
        self.assertIn("buys nothing", out)
        # And must not send the reader to chrome as though it were measured.
        self.assertIn("says nothing about chrome", out)

    def test_full_dominant_says_neither_cap_binds(self):
        out = self._guidance({"full": 60, "config": 30, "screen": 10})
        self.assertIn("ends on its own", out)

    def test_no_depth_says_so_rather_than_printing_a_zero(self):
        db = sqlite3.connect(":memory:")
        db.executescript(analyze.SCHEMA)
        analyze._load_stats_line(db, {
            "v": 5, "type": "stats", "ts": "t", "segments": 10, "llm_acted": 8,
            "trunc_counts": {"full": 10}})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            analyze._print_fetch_truncation(db)
        self.assertIn("not reported", buf.getvalue())


class SchemaVersionDrift(unittest.TestCase):
    """The analyser's idea of `current` has to be the plugin's. A hand-kept
    copy that drifts would report every machine as stale, or none."""

    def test_the_analysers_version_matches_telemetry_event_h(self):
        header = (Path(__file__).resolve().parents[2] / "src" / "telemetry_event.h").read_text(
            encoding="utf-8")
        m = re.search(r"kSchemaVersion\s*=\s*(\d+)", header)
        self.assertIsNotNone(m, "kSchemaVersion not found in src/telemetry_event.h")
        self.assertEqual(analyze.SCHEMA_VERSION, int(m.group(1)))


class SmallSampleGuard(unittest.TestCase):
    """A percentage over a handful of segments is the number that gets written
    down as the baseline every later change is measured against."""

    def test_a_rate_over_too_few_samples_is_not_printed(self):
        self.assertEqual(analyze.pct(1, 3).strip(), "n/a")

    def test_a_rate_over_enough_samples_is_printed(self):
        self.assertEqual(analyze.pct(30, 40, min_total=40).strip(), "75.0%")

    def test_an_empty_denominator_is_not_a_division(self):
        self.assertEqual(analyze.pct(0, 0).strip(), "n/a")


class ReportNamesAStaleRecorder(unittest.TestCase):
    """The check is only worth having if it is loud. Task 9 of the plan had a
    human infer staleness from the engagement rate looking wrong."""

    def _report_over(self, files):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for name, lines in files.items():
                p = Path(tmp) / name
                p.write_text("".join(json.dumps(complete_current_fixture(x, p.stem, i)) + "\n" for i, x in enumerate(lines)), encoding="utf-8")
                paths.append(str(p))
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                argv = sys.argv
                sys.argv = ["analyze_telemetry.py", *paths]
                try:
                    analyze.main()
                finally:
                    sys.argv = argv
        return out.getvalue()

    def test_a_machine_on_the_old_schema_is_named_in_the_report(self):
        text = self._report_over({
            "Old.jsonl": [
                {"v": 2, "ts": "2026-08-21T10:00:00+0800", "machine": "Old",
                 "sel": "想", "sel_idx": 1, "top": ["先", "想"]},
                {"v": 2, "type": "stats", "ts": "2026-08-21T10:01:00+0800",
                 "segments": 6, "llm_acted": 5},
            ],
        })
        self.assertIn("Old", text)
        self.assertIn("STALE", text)

    def test_a_current_machine_is_not_flagged(self):
        text = self._report_over({
            "New.jsonl": [
                {"v": analyze.SCHEMA_VERSION, "ts": "2026-08-21T10:00:00+0800",
                 "machine": "New", "sel": "想", "sel_idx": 1, "top": ["先", "想"]},
                {"v": analyze.SCHEMA_VERSION, "type": "stats",
                 "ts": "2026-08-21T10:01:00+0800", "segments": 6, "llm_acted": 5},
            ],
        })
        self.assertNotIn("STALE", text)

    def test_an_accuracy_over_a_handful_of_segments_is_not_given_as_a_rate(self):
        text = self._report_over({
            "New.jsonl": [
                {"v": analyze.SCHEMA_VERSION, "ts": "2026-08-21T10:00:00+0800",
                 "machine": "New", "sel": "想", "sel_idx": 1, "top": ["先", "想"]},
                {"v": analyze.SCHEMA_VERSION, "type": "stats",
                 "ts": "2026-08-21T10:01:00+0800", "segments": 6, "llm_acted": 5},
            ],
        })
        line = next(x for x in text.splitlines() if "exact first-candidate acceptance" in x)
        self.assertIn("n/a", line)
        self.assertIn("5/6", line)


class MixedVersionMachine(unittest.TestCase):
    """A machine that was upgraded mid-file holds lines of both schemas, and
    the older ones have every new column NULL. How many is what says how much
    of the report is blank for reasons that are not about the typing."""

    def test_the_lines_predating_the_current_schema_are_counted(self):
        current = analyze.SCHEMA_VERSION
        db = load_files({
            "Mac-Mini.jsonl": [
                {"v": current - 1, "ts": "2026-08-20T10:00:00+0800", "machine": "Mac-Mini",
                 "sel": "想", "sel_idx": 0, "top": ["想"]},
                {"v": current - 1, "ts": "2026-08-20T11:00:00+0800", "machine": "Mac-Mini",
                 "sel": "想", "sel_idx": 0, "top": ["想"]},
                {"v": current, "ts": "2026-08-21T10:00:00+0800", "machine": "Mac-Mini",
                 "sel": "想", "sel_idx": 0, "top": ["想"]},
            ],
        })
        self.assertEqual(analyze.recorder_report(db), [("Mac-Mini", current, 3, False, 2)])

    def test_a_machine_wholly_on_the_current_schema_has_nothing_behind(self):
        current = analyze.SCHEMA_VERSION
        db = load_files({
            "New.jsonl": [{"v": current, "ts": "2026-08-21T10:00:00+0800", "machine": "New",
                           "sel": "想", "sel_idx": 0, "top": ["想"]}],
        })
        self.assertEqual(analyze.recorder_report(db), [("New", current, 1, False, 0)])


class DeclineWithNothingToCompare(unittest.TestCase):
    """`agreed` carries the advice "the model is the limit, go retrain". That
    is only true when the model had a choice. When the span gate left it one
    candidate, or took away the one the user then picked, it agreed with the
    only thing it was shown -- and the lever is same_span_only, not training."""

    def test_agreement_over_a_real_field_is_a_model_signal(self):
        row = load_one({
            "v": 3, "sel": "月度", "sel_idx": 1, "top": ["阅读", "月度"],
            "llm": {"incumbent": "阅读", "best": "阅读", "margin": 0.0,
                    "skip": "margin", "n_scored": 4, "dropped": []},
        })
        self.assertEqual(row["decline_kind"], "agreed")

    def test_a_single_scored_candidate_is_not_agreement(self):
        row = load_one({
            "v": 3, "sel": "候选", "sel_idx": 1, "top": ["候选词", "候选"],
            "llm": {"incumbent": "候选词", "best": "候选词", "margin": 0.0,
                    "skip": "margin", "n_scored": 1, "dropped": ["候选", "侯选"]},
        })
        self.assertEqual(row["decline_kind"], "gated")

    def test_the_users_choice_removed_before_scoring_is_not_agreement(self):
        row = load_one({
            "v": 3, "sel": "候选", "sel_idx": 1, "top": ["候选词", "候选"],
            "llm": {"incumbent": "候选词", "best": "候选词", "margin": 0.0,
                    "skip": "margin", "n_scored": 4, "dropped": ["候选"]},
        })
        self.assertEqual(row["decline_kind"], "gated")

    def test_a_v2_line_cannot_be_split_and_stays_unclassified(self):
        row = load_one({
            "v": 2, "sel": "月度", "sel_idx": 1, "top": ["阅读", "月度"],
            "llm": {"incumbent": "阅读", "margin": 0.0, "skip": "margin"},
        })
        self.assertIsNone(row["decline_kind"])

    def test_the_split_reports_the_gated_bucket_separately(self):
        db = sqlite3.connect(":memory:")
        db.executescript(analyze.SCHEMA)
        for e in [
            {"v": 3, "sel": "月度", "sel_idx": 1, "top": ["阅读", "月度"],
             "llm": {"incumbent": "阅读", "best": "阅读", "margin": 0.0,
                     "skip": "margin", "n_scored": 4, "dropped": []}},
            {"v": 3, "sel": "候选", "sel_idx": 1, "top": ["候选词", "候选"],
             "llm": {"incumbent": "候选词", "best": "候选词", "margin": 0.0,
                     "skip": "margin", "n_scored": 1, "dropped": ["候选"]}},
        ]:
            analyze._load_event_line(db, e)
        split = analyze.decline_split(db)
        self.assertEqual((split["agreed"], split["gated"], split["blocked"]), (1, 1, 0))


class DisplacedHead(unittest.TestCase):
    """A filter that INSERTS above re-ranking's pick leaves that pick intact
    further down; one that rewrites it removes it from the list entirely. Both
    read as `top[0] != rr.text`, and only the second makes `sel` incomparable."""

    def test_a_pick_pushed_down_is_displaced_not_rewritten(self):
        row = load_one({
            "v": 3, "sel": "的", "sel_idx": 0, "top": ["的", "代", "到"],
            "rr": {"key": "算法", "text": "代", "from": 21},
        })
        self.assertEqual(row["head_altered"], 1)
        self.assertEqual(row["head_displaced"], 1)
        self.assertEqual(row["rr_pos_in_top"], 1)

    def test_a_pick_absent_from_the_list_was_rewritten_or_removed(self):
        row = load_one({
            "v": 3, "sel": "牠", "sel_idx": 0, "top": ["牠", "祂"],
            "rr": {"key": "算法", "text": "他", "from": 3},
        })
        self.assertEqual(row["head_altered"], 1)
        self.assertEqual(row["head_displaced"], 0)
        self.assertIsNone(row["rr_pos_in_top"])

    def test_an_untouched_head_is_neither(self):
        row = load_one({
            "v": 3, "sel": "代", "sel_idx": 0, "top": ["代", "的"],
            "rr": {"key": "算法", "text": "代", "from": 21},
        })
        self.assertEqual(row["head_altered"], 0)
        self.assertEqual(row["head_displaced"], 0)
        self.assertEqual(row["rr_pos_in_top"], 0)


class DisplacingHeads(unittest.TestCase):
    """What did the displacing. One text dominating means a pin, and the
    number worth having is what that pin costs: the times re-ranking was
    right and the user had to reach past the pinned head."""

    def test_heads_are_grouped_and_the_pick_still_chosen_is_counted(self):
        db = sqlite3.connect(":memory:")
        db.executescript(analyze.SCHEMA)
        for e in [
            # displaced by 的; the user reached past it for re-ranking's pick
            {"v": 3, "sel": "代", "sel_idx": 1, "top": ["的", "代"],
             "rr": {"key": "x", "text": "代", "from": 21}},
            # displaced by 的; the user took the pinned head instead
            {"v": 3, "sel": "的", "sel_idx": 0, "top": ["的", "到"],
             "rr": {"key": "x", "text": "到", "from": 9}},
            # rewritten, not displaced -- must not appear here
            {"v": 3, "sel": "牠", "sel_idx": 0, "top": ["牠"],
             "rr": {"key": "x", "text": "他", "from": 3}},
        ]:
            analyze._load_event_line(db, e)
        self.assertEqual(analyze.displaced_heads(db), [("的", 2, 1)])


class PathSplitVerdicts(unittest.TestCase):
    """The OVERALL panel used one verdict column for two re-ranking paths.

    `verdict` is filled from `rr` alone (see SCHEMA's own note, "db path
    only"), and every event the db loop did not touch fell into its
    `misrank` bucket -- which the panel then printed as "no re-ranking,
    user took a later candidate". On the live log that bucket held 91
    events: 54 of them HAD been re-ranked, by the LLM path, 21 of those
    were promotions, and 66 of the 91 had `sel_idx == 0`, i.e. the user
    took the head. Both halves of the label were false for most of it,
    and the headline read "promotion accepted 0" over a path running an
    85.7% accept rate.

    `rerank_filter.cc` runs the db loop OR the LLM path per segment,
    never both, so the two paths plus "neither" partition the events and
    each deserves its own denominator.
    """

    def _report_over(self, events):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "M.jsonl"
            lines = list(events) + [
                {"v": analyze.SCHEMA_VERSION, "type": "stats",
                 "ts": "2026-08-21T10:01:00+0800", "segments": 40, "llm_acted": 30},
            ]
            p.write_text("".join(json.dumps(complete_current_fixture(x, p.stem, i)) + "\n" for i, x in enumerate(lines)), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                argv = sys.argv
                sys.argv = ["analyze_telemetry.py", str(p)]
                try:
                    analyze.main()
                finally:
                    sys.argv = argv
        return out.getvalue()

    @staticmethod
    def _llm_event(sel, top, text, from_, margin=3.0, code="ab"):
        return {"v": analyze.SCHEMA_VERSION, "ts": "2026-08-21T10:00:00+0800",
                "machine": "M", "input": code, "ctx": "测试", "sel": sel,
                "sel_idx": top.index(sel), "top": top,
                "llm": {"text": text, "incumbent": top[1], "from": from_,
                        "margin": margin, "skip": "none", "dropped": []}}

    @staticmethod
    def _db_event(sel, top, text, from_):
        return {"v": analyze.SCHEMA_VERSION, "ts": "2026-08-21T10:00:00+0800",
                "machine": "M", "input": "ab", "ctx": "测试", "sel": sel,
                "sel_idx": top.index(sel), "top": top,
                "rr": {"text": text, "from": from_, "key": "测", "n": 9,
                       "rank": 2, "level": 1}}

    def _section(self, text):
        """The per-path block, up to the first CLAIM heading."""
        return text.split("CLAIM 1")[0]

    def test_an_llm_promotion_is_not_reported_as_no_re_ranking(self):
        text = self._section(self._report_over([
            self._llm_event("好的", ["好的", "好地"], "好的", 1),
        ]))
        self.assertNotIn("no re-ranking, user took a later candidate", text)
        self.assertIn("LLM", text)

    def test_each_path_gets_its_own_promotion_counts(self):
        text = self._section(self._report_over([
            # LLM: two promotions, one accepted one rejected.
            self._llm_event("好的", ["好的", "好地"], "好的", 1),
            # A different code: same code, same second, resolved to the
            # displaced head is exactly a delete-and-retype, which
            # mark_retypes now also turns the first into a rejection.
            self._llm_event("好地", ["好的", "好地"], "好的", 1, code="cd"),
            # LLM consulted, promoted nothing.
            {"v": analyze.SCHEMA_VERSION, "ts": "2026-08-21T10:00:00+0800",
             "machine": "M", "sel": "先", "sel_idx": 0, "top": ["先", "想"],
             "llm": {"incumbent": "先", "best": "先", "best_from": 0,
                     "margin": 0.0, "skip": "margin", "dropped": []}},
            # db: one promotion the user accepted.
            self._db_event("时间", ["时间", "事件"], "时间", 2),
        ]))
        db_block = text.split("db n-gram")[1].split("LLM")[0]
        llm_block = text.split("LLM path")[1]
        self.assertRegex(db_block, r"promotion accepted\s+1\b")
        self.assertRegex(llm_block, r"promotion accepted\s+1\b")
        self.assertRegex(llm_block, r"promotion REJECTED\s+1\b")
        self.assertRegex(llm_block, r"promoted nothing\s+1\b")

    def test_only_events_neither_path_touched_land_in_neither(self):
        text = self._section(self._report_over([
            self._llm_event("好的", ["好的", "好地"], "好的", 1),
            self._db_event("时间", ["时间", "事件"], "时间", 2),
            {"v": analyze.SCHEMA_VERSION, "ts": "2026-08-21T10:00:00+0800",
             "machine": "M", "sel": "想", "sel_idx": 1, "top": ["先", "想"]},
        ]))
        self.assertRegex(text, r"neither path re-ranked\s+1\b")

    def test_a_displaced_llm_promotion_is_excluded_from_the_llm_rates(self):
        """`的` pinned to the head displaces the LLM's pick exactly as it does
        the db's, and the same argument excludes it: the user was shown a head
        re-ranking did not produce."""
        text = self._section(self._report_over([
            # top[0] is not what the LLM promoted -- a downstream pin took it.
            {"v": analyze.SCHEMA_VERSION, "ts": "2026-08-21T10:00:00+0800",
             "machine": "M", "sel": "的", "sel_idx": 0, "top": ["的", "到"],
             "llm": {"text": "到", "incumbent": "地", "from": 1,
                     "margin": 3.0, "skip": "none", "dropped": []}},
        ]))
        llm_block = text.split("LLM path")[1]
        self.assertRegex(llm_block, r"head altered downstream\s+1\b")
        self.assertRegex(llm_block, r"promotion accepted\s+0\b")
        self.assertRegex(llm_block, r"promotion REJECTED\s+0\b")


class FetchDepthOnTheStatsLine(unittest.TestCase):
    """v6's `fetch_chars`, and the pooling it exists to prevent.

    `trunc_counts["config"]` is a count of fetches the configured cap cut
    short. That cap changed on 2026-08-28, when `context_chars` became a term
    in SurroundingPrefixChars -- before it the sources stopped at 8 whatever
    the schema said. So the same key counts two different measurements, and a
    log spans the change. Summing them answers "is the cap binding?" over a cap
    that moved, which is the merge every other comment in this file warns
    about.
    """

    def test_the_depth_is_loaded_onto_the_stats_row(self):
        db = load_all(events=[], stats=[
            {"v": 6, "type": "stats", "ts": "t", "segments": 10, "llm_acted": 8,
             "trunc_counts": {"config": 10}, "fetch_chars": 32},
        ])
        self.assertEqual(db.execute("SELECT fetch_chars FROM stats").fetchone()[0], 32)

    def test_a_v5_line_loads_unchanged_with_no_depth(self):
        db = load_all(events=[], stats=[
            {"v": 5, "type": "stats", "ts": "t", "segments": 10, "llm_acted": 8,
             "trunc_counts": {"config": 10}},
        ])
        row = db.execute("SELECT segments, fetch_chars FROM stats").fetchone()
        self.assertEqual(row["segments"], 10)
        self.assertIsNone(row["fetch_chars"])

    def test_a_non_numeric_depth_is_rejected_whole(self):
        db = sqlite3.connect(":memory:")
        db.executescript(analyze.SCHEMA)
        with self.assertRaises(ValueError):
            analyze._load_stats_line(db, {
                "v": 6, "type": "stats", "ts": "t", "segments": 10,
                "llm_acted": 8, "fetch_chars": "deep"})
        self.assertEqual(db.execute("SELECT COUNT(*) FROM stats").fetchone()[0], 0)

    def _report(self, stats):
        db = sqlite3.connect(":memory:")  # plain tuples, as load() leaves it
        db.executescript(analyze.SCHEMA)
        for s in stats:
            analyze._load_stats_line(db, s)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            analyze._print_fetch_truncation(db)
        return buf.getvalue()

    def test_one_recorded_depth_is_named_beside_the_counts(self):
        out = self._report([
            {"v": 6, "type": "stats", "ts": "t", "segments": 100, "llm_acted": 80,
             "trunc_counts": {"config": 70, "full": 30}, "fetch_chars": 32},
        ])
        self.assertIn("32", out)

    def test_windows_recorded_at_different_depths_are_not_pooled_silently(self):
        out = self._report([
            {"v": 6, "type": "stats", "ts": "t1", "segments": 100, "llm_acted": 80,
             "trunc_counts": {"config": 90, "full": 10}, "fetch_chars": 8},
            {"v": 6, "type": "stats", "ts": "t2", "segments": 100, "llm_acted": 80,
             "trunc_counts": {"config": 10, "full": 90}, "fetch_chars": 32},
        ])
        self.assertIn("!!", out)
        self.assertIn("8", out)
        self.assertIn("32", out)

    def test_an_unrecorded_depth_is_not_reported_as_eight(self):
        """Absent means the line predates the wiring, when the depth was
        max(surrounding_context_chars, max_context_chars) -- 8 under the
        shipped schema, but the line does not carry that machine's schema and
        the reader must not assume it."""
        out = self._report([
            {"v": 5, "type": "stats", "ts": "t", "segments": 100, "llm_acted": 80,
             "trunc_counts": {"config": 70, "full": 30}},
        ])
        self.assertIn("unrecorded", out)

    def test_a_recorded_and_an_unrecorded_window_together_still_warn(self):
        out = self._report([
            {"v": 5, "type": "stats", "ts": "t1", "segments": 100, "llm_acted": 80,
             "trunc_counts": {"config": 90, "full": 10}},
            {"v": 6, "type": "stats", "ts": "t2", "segments": 100, "llm_acted": 80,
             "trunc_counts": {"config": 10, "full": 90}, "fetch_chars": 32},
        ])
        self.assertIn("!!", out)

class QualityV9(unittest.TestCase):
    def stats(self, **overrides):
        e = {"v": 9, "type": "stats", "ts": "2026-09-20T12:00:00+0800",
             "segments": 12, "llm_acted": 5, "skip_counts": {"noctx": 6},
             "selections": 8, "first_selected": 6, "nonfirst_selected": 2,
             "bailouts": 3, "missing_candidates": 1, "untraced": 1,
             "events_dropped": 1, "context_gate_counts": {"non_han": 4, "empty": 2}}
        e = complete_current_fixture(e, "M", 0)
        e.update(overrides)
        return e

    def event(self, **overrides):
        e = complete_current_fixture({"v": 9, "ts": "2026-09-20T11:59:59+0800",
             "sel_idx": 0, "sel": "甲", "top": ["甲", "乙"], "sample_every": 37,
             "llm_skip": "noctx", "context_gate": "non_han"}, "M", 1)
        e.update(overrides)
        return e

    def load_raw(self, rows, copies=1, **filters):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "M.jsonl"
            p.write_text("".join(json.dumps(e) + "\n" for e in rows), encoding="utf-8")
            return analyze.load([str(p)] * copies, **filters)

    def test_exact_rate_ignores_legacy_windows_unflushed_events_and_bailouts(self):
        db, skipped = self.load_raw([self.stats(), self.event(),
            {"v": 8, "type": "stats", "segments": 1000, "llm_acted": 0},
            {"v": 8, "sel_idx": 1, "sel": "乙", "top": ["甲", "乙"]}])
        self.assertEqual(skipped, 0)
        self.assertEqual(analyze.accuracy_line(db), (6, 8, .75))

    def test_duplicate_copies_deduplicate_parent_and_child_tables(self):
        db, skipped = self.load_raw([self.stats(), self.event()], copies=2)
        self.assertEqual(skipped, 0)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM ev").fetchone()[0], 1)
        self.assertEqual(db.execute("SELECT SUM(segments) FROM stats").fetchone()[0], 12)
        self.assertEqual(db.execute("SELECT SUM(count) FROM skip").fetchone()[0], 6)
        self.assertEqual(db.execute("SELECT SUM(count) FROM context_gate").fetchone()[0], 6)
        self.assertEqual(db.execute("SELECT SUM(n) FROM quality WHERE kind='duplicate_id'").fetchone()[0], 2)

    def test_valid_json_without_newline_is_not_a_committed_v9_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "M.jsonl"
            path.write_text(json.dumps(self.stats()), encoding="utf-8")
            db, skipped = analyze.load([str(path)])
        self.assertEqual(skipped, 1)
        self.assertIsNone(analyze.accuracy_line(db))

    def test_conflicting_identity_fails_closed(self):
        with self.assertRaisesRegex(RuntimeError, 'conflicting payloads'):
            self.load_raw([self.stats(), self.stats(first_selected=5, nonfirst_selected=3)])

    def test_legacy_same_second_rows_are_not_silently_deleted(self):
        e = {"v": 8, "type": "stats", "ts": "t", "segments": 1, "llm_acted": 0}
        db, skipped = self.load_raw([e, e])
        self.assertEqual(skipped, 0)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM stats").fetchone()[0], 2)
        self.assertEqual(db.execute("SELECT SUM(n) FROM quality").fetchone()[0], 1)

    def test_bad_counters_and_missing_metadata_are_rejected(self):
        for bad in [self.stats(first_selected=7), self.stats(bailouts=-1),
                    self.stats(untraced=2), self.stats(selections=True),
                    self.stats(record_id=""), self.stats(context_gate_counts={"non_han": 99}),
                    self.event(sel="wrong"), self.event(sel_idx=1, sel="乙", sample_every=20)]:
            with self.subTest(bad=bad):
                db, skipped = self.load_raw([bad])
                self.assertEqual(skipped, 1)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM provenance").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM ev").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM stats").fetchone()[0], 0)

    def test_line_transaction_rolls_back_children_on_invalid_bind_value(self):
        db, skipped = self.load_raw([self.stats(warm_extend_chars_p50=[]), self.stats()])
        self.assertEqual(skipped, 1)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM stats").fetchone()[0], 1)
        self.assertEqual(db.execute("SELECT SUM(count) FROM skip").fetchone()[0], 6)

    def test_filters_apply_to_events_and_stats(self):
        for filters in [{"machine": "Other"}, {"since": "2026-09-21"},
                        {"until": "2026-09-20"}, {"config_id": "different"}]:
            db, skipped = self.load_raw([self.stats(), self.event()], **filters)
            self.assertEqual(skipped, 0)
            self.assertIsNone(analyze.accuracy_line(db))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ev").fetchone()[0], 0)
        db, skipped = self.load_raw([self.stats()], since="2026-09-20", until="2026-09-21")
        self.assertEqual(analyze.accuracy_line(db), (6, 8, .75))

    def test_recorded_sampling_overrides_legacy_flag(self):
        llm = {"skip": "margin", "best": "乙", "incumbent": "甲", "margin": .7,
               "n_scored": 2, "dropped": []}
        db, skipped = self.load_raw([self.event(llm=llm, llm_skip="none", context_gate="clear")])
        self.assertEqual(skipped, 0)
        self.assertEqual(analyze.decline_split(db, sample_ok=2)["blocked_at"][.5]["w_hurt"], 37)

    def test_other_candidate_is_neutral_in_paired_promotions(self):
        events = []
        for i, selected in enumerate(["甲", "乙", "丙"]):
            events.append(self.event(record_id=f"fixture-M:e:{i}", sel=selected, sel_idx=i,
                top=["甲", "乙", "丙"], sample_every=1,
                llm={"text": "甲", "incumbent": "乙", "skip": "none", "margin": 1.5}))
        db, skipped = self.load_raw(events)
        self.assertEqual(skipped, 0)
        self.assertEqual(analyze.promotion_pairs(db), [('1.5-2', 3, 1, 1, 1)])

    def test_paired_promotions_resolve_the_band_the_threshold_sits_in(self):
        # One '<2' band hid where promotions stop paying: the deployed margin
        # is 1.0 and the question is what 1.5 or 2.0 would shed. Each edge is
        # inclusive below, so a margin exactly on a threshold belongs to the
        # band that threshold would KEEP.
        events = []
        for i, margin in enumerate([1.0, 1.49, 1.5, 2.0, 2.5, 3.0, 5.0]):
            events.append(self.event(record_id=f"fixture-M:e:{i}", sel="甲", sel_idx=0,
                top=["甲", "乙"], sample_every=1,
                llm={"text": "甲", "incumbent": "乙", "skip": "none", "margin": margin}))
        db, skipped = self.load_raw(events)
        self.assertEqual(skipped, 0)
        self.assertEqual([(band, n) for band, n, *_ in analyze.promotion_pairs(db)],
                         [('<1.5', 2), ('1.5-2', 1), ('2-2.5', 1), ('2.5-3', 1),
                          ('3-5', 1), ('5+', 1)])

    def test_v10_prior_fields_are_loaded_and_absent_is_null(self):
        with_prior = self.event(record_id="fixture-M:e:1", sel="先", sel_idx=0, sample_every=1,
            top=["先", "现"], llm_skip="none",
            llm={"skip": "margin", "incumbent": "先", "best": "先", "margin": 0.0,
                 "n_scored": 2, "dropped": [], "prior_delta": -2.0, "prior_changed": True})
        without = self.event(record_id="fixture-M:e:2", sel="先", sel_idx=1,
            top=["现", "先"], sample_every=1, llm_skip="none",
            llm={"skip": "none", "text": "现", "incumbent": "先", "margin": 2.0})
        db, skipped = self.load_raw([with_prior, without])
        self.assertEqual(skipped, 0)
        rows = db.execute(
            "SELECT llm_prior_delta, llm_prior_changed FROM ev ORDER BY sel_idx").fetchall()
        self.assertEqual(rows, [(-2.0, 1), (None, None)])

    def test_a_prior_changed_event_marked_sampled_is_rejected(self):
        bad = self.event(sel="先", sel_idx=0, sample_every=20, top=["先", "现"], llm_skip="none",
            llm={"skip": "margin", "incumbent": "先", "prior_delta": -2.0, "prior_changed": True})
        db, skipped = self.load_raw([bad])
        self.assertEqual(skipped, 1)

    def test_a_prior_changed_decline_counts_as_fully_recorded_in_sql(self):
        # sel_idx == 0, nothing promoted: without OR-ing in llm_prior_changed,
        # FULLY_RECORDED_SQL (and implied_sample_ok, which is built on it)
        # would misclassify this genuinely-census row as sampled.
        e = self.event(sel="先", sel_idx=0, sample_every=1, top=["先", "现"], llm_skip="none",
            llm={"skip": "margin", "incumbent": "先", "prior_delta": -2.0, "prior_changed": True})
        db, skipped = self.load_raw([e])
        self.assertEqual(skipped, 0)
        row = db.execute(f"SELECT {analyze.FULLY_RECORDED_SQL} FROM ev").fetchone()
        self.assertEqual(row[0], 1)

    def _promo(self, i, ts, sel, sel_idx, top, text, incumbent, **kw):
        return self.event(record_id=f"fixture-M:e:{i}", ts=ts, input="xm", sel=sel,
            sel_idx=sel_idx, top=top, sample_every=1, llm_skip="none",
            llm={"text": text, "incumbent": incumbent, "skip": "none", "margin": 1.5}, **kw)

    def test_a_promotion_deleted_and_retyped_to_the_displaced_head_is_harm(self):
        # 现 promoted and committed; 6 s later the same code resolves to 先.
        first = self._promo(1, "2026-09-20T12:00:00+0800", "现", 0, ["现", "先"], "现", "先")
        retype = self._promo(2, "2026-09-20T12:00:06+0800", "先", 1, ["现", "先"], "现", "先")
        db, _ = self.load_raw([first, retype])
        self.assertEqual(analyze.mark_retypes(db), 1)
        # Before: first counted as helped. After: both are hurt.
        self.assertEqual(analyze.promotion_pairs(db), [('1.5-2', 2, 0, 2, 0)])

    def test_a_retype_outside_the_window_or_to_a_third_candidate_is_not_harm(self):
        first = self._promo(1, "2026-09-20T12:00:00+0800", "现", 0, ["现", "先", "线"], "现", "先")
        late = self._promo(2, "2026-09-20T12:05:00+0800", "先", 1, ["现", "先", "线"], "现", "先")
        db, _ = self.load_raw([first, late])
        self.assertEqual(analyze.mark_retypes(db), 0)
        first = self._promo(3, "2026-09-20T13:00:00+0800", "现", 0, ["现", "先", "线"], "现", "先")
        third = self._promo(4, "2026-09-20T13:00:05+0800", "线", 2, ["现", "先", "线"], "现", "先")
        db, _ = self.load_raw([first, third])
        self.assertEqual(analyze.mark_retypes(db), 0)

    def test_a_row_with_unparseable_ts_is_skipped_not_raised(self):
        first = self._promo(1, "2026-09-20T12:00:00+0800", "现", 0, ["现", "先"], "现", "先")
        retype = self._promo(2, "2026-09-20T12:00:06+0800", "先", 1, ["现", "先"], "现", "先")
        bad = self._promo(3, "2026-09-20T12:10:00+0800", "现", 0, ["现", "先"], "现", "先")
        db, _ = self.load_raw([first, retype, bad])
        # Corrupt the third (unrelated) row's ts directly -- a shape mark_retypes
        # must never crash on, and must not let poison the valid pair above.
        db.execute("UPDATE ev SET ts = 'not-a-time' WHERE ts = ?",
                   ("2026-09-20T12:10:00+0800",))
        self.assertEqual(analyze.mark_retypes(db), 1)

    def test_a_promoted_row_with_the_same_null_input_as_a_later_row_is_never_marked(self):
        # Neither event overrides `input`, and the base fixture sets no
        # default for it -- this is how a legacy row with no code at all
        # loads: input IS NULL for both. Plain `None == None` equality would
        # treat that as "same code" and wrongly mark the first as retyped.
        first = self.event(record_id="fixture-M:e:1", ts="2026-09-20T12:00:00+0800",
            sel="现", sel_idx=0, top=["现", "先"], sample_every=1, llm_skip="none",
            llm={"text": "现", "incumbent": "先", "skip": "none", "margin": 1.5})
        retype = self.event(record_id="fixture-M:e:2", ts="2026-09-20T12:00:06+0800",
            sel="先", sel_idx=1, top=["现", "先"], sample_every=1, llm_skip="none",
            llm={"text": "现", "incumbent": "先", "skip": "none", "margin": 1.5})
        db, _ = self.load_raw([first, retype])
        rows = db.execute("SELECT input FROM ev").fetchall()
        self.assertEqual(rows, [(None,), (None,)])
        self.assertEqual(analyze.mark_retypes(db), 0)


    def test_a_retyped_promotion_is_a_rejection_in_every_later_rate(self):
        # llm_verdict is sel_idx-only at load time; the path split's headline
        # and the by-margin rate_table both read it, so the retype correction
        # must reach it too, not only promotion_pairs.
        first = self._promo(1, "2026-09-20T12:00:00+0800", "现", 0, ["现", "先"], "现", "先")
        retype = self._promo(2, "2026-09-20T12:00:06+0800", "先", 1, ["现", "先"], "现", "先")
        db, _ = self.load_raw([first, retype])
        self.assertEqual(db.execute("SELECT llm_verdict FROM ev ORDER BY ts").fetchall(),
                         [("accepted",), ("rejected",)])
        analyze.mark_retypes(db)
        self.assertEqual(db.execute("SELECT llm_verdict FROM ev ORDER BY ts").fetchall(),
                         [("rejected",), ("rejected",)])


class WordHeadPriorV10(unittest.TestCase):
    """The analyser's reading of v10's word-head prior fields."""

    # QualityV9's fixture builders, borrowed rather than inherited so its
    # tests do not run twice.
    stats = QualityV9.stats
    event = QualityV9.event
    load_raw = QualityV9.load_raw
    _promo = QualityV9._promo

    def blocked(self, i, ts, sel, sel_idx, noprior="现", **kw):
        # The prior blocked 现: nothing promoted, the head 先 kept.
        return self.event(record_id=f"fixture-M:e:{100 + i}", ts=ts, input="x", sel=sel,
            sel_idx=sel_idx, top=["先", "现", "线"], sample_every=1, llm_skip="none",
            llm={"skip": "margin", "incumbent": "先", "best": "先", "margin": 0.0,
                 "n_scored": 3, "dropped": [], "prior_delta": -2.5, "prior_changed": True,
                 "best_noprior": noprior}, **kw)

    def created(self, i, ts, sel, sel_idx):
        # The prior CREATED a promotion of 先 over the head 现.
        return self.event(record_id=f"fixture-M:e:{100 + i}", ts=ts, input="x", sel=sel,
            sel_idx=sel_idx, top=["先", "现"], sample_every=1, llm_skip="none",
            llm={"skip": "none", "text": "先", "incumbent": "现", "best": "先", "margin": 1.2,
                 "n_scored": 2, "dropped": [], "prior_delta": 2.0, "prior_changed": True,
                 "best_noprior": ""})

    def test_best_noprior_is_loaded_and_absent_is_null(self):
        db, skipped = self.load_raw([self.blocked(1, "2026-09-20T12:00:00+0800", "先", 0),
                                     self._promo(2, "2026-09-20T13:00:00+0800", "现", 0,
                                                 ["现", "先"], "现", "先")])
        self.assertEqual(skipped, 0)
        self.assertEqual(db.execute("SELECT llm_best_noprior FROM ev ORDER BY ts").fetchall(),
                         [("现",), (None,)])

    def test_a_prior_blocked_decline_is_not_filed_as_model_agreement(self):
        db, _ = self.load_raw([self.blocked(1, "2026-09-20T12:00:00+0800", "先", 0)])
        self.assertEqual(db.execute("SELECT decline_kind FROM ev").fetchone()[0], "prior")
        split = analyze.decline_split(db)
        self.assertEqual((split["agreed"], split["blocked"], split["prior"]), (0, 0, 1))

    def test_the_section_splits_blocked_and_created_outcomes(self):
        rows = [
            self.blocked(1, "2026-09-20T12:00:00+0800", "先", 0),   # kept head: prior right
            self.blocked(2, "2026-09-20T12:10:00+0800", "现", 1),   # took blocked: prior wrong
            self.blocked(3, "2026-09-20T12:20:00+0800", "线", 2),   # other
            self.created(4, "2026-09-20T12:30:00+0800", "先", 0),   # accepted
            self.created(5, "2026-09-20T12:40:00+0800", "现", 1),   # rejected
        ]
        db, skipped = self.load_raw(rows)
        self.assertEqual(skipped, 0)
        analyze.mark_retypes(db)
        r = analyze.wordhead_prior_split(db)
        self.assertEqual((r["blocked_right"], r["blocked_wrong"], r["blocked_other"]), (1, 1, 1))
        self.assertEqual((r["created_accepted"], r["created_rejected"]), (1, 1))

    def test_a_kept_head_retyped_to_the_blocked_challenger_is_the_prior_wrong(self):
        # Committed 先 (the prior's choice), 5 s later the same code resolves
        # to 现 -- the promotion the prior blocked. Counting sel alone calls
        # it "prior right".
        kept = self.blocked(1, "2026-09-20T12:00:00+0800", "先", 0)
        retype = self.blocked(2, "2026-09-20T12:00:05+0800", "现", 1)
        db, _ = self.load_raw([kept, retype])
        analyze.mark_retypes(db)
        self.assertEqual(analyze.prior_retypes(db), 1)
        r = analyze.wordhead_prior_split(db)
        self.assertEqual((r["blocked_right"], r["blocked_wrong"]), (0, 2))

    def test_a_blocked_row_with_null_input_or_a_late_retype_is_not_marked(self):
        kept = self.blocked(1, "2026-09-20T12:00:00+0800", "先", 0)
        late = self.blocked(2, "2026-09-20T12:05:00+0800", "现", 1)
        db, _ = self.load_raw([kept, late])
        analyze.mark_retypes(db)
        self.assertEqual(analyze.prior_retypes(db), 0)
        db, _ = self.load_raw([kept, self.blocked(3, "2026-09-20T12:00:05+0800", "现", 1)])
        db.execute("UPDATE ev SET input = NULL")
        analyze.mark_retypes(db)
        self.assertEqual(analyze.prior_retypes(db), 0)

    def test_a_prior_retype_leaves_promotion_pairs_alone(self):
        kept = self.blocked(1, "2026-09-20T12:00:00+0800", "先", 0)
        retype = self.blocked(2, "2026-09-20T12:00:05+0800", "现", 1)
        db, _ = self.load_raw([kept, retype])
        self.assertEqual(analyze.mark_retypes(db), 0)  # the count is promotions only
        self.assertEqual(analyze.promotion_pairs(db), [])
        self.assertEqual(db.execute("SELECT SUM(COALESCE(retyped, 0)) FROM ev").fetchone()[0], 0)


class WordHeadPriorV11(unittest.TestCase):
    """v11: the prior may not create a promotion; `prior_vetoed` says when it
    would have."""

    stats = QualityV9.stats
    event = QualityV9.event
    load_raw = QualityV9.load_raw

    def vetoed(self, i, ts, sel, sel_idx):
        # Without the prior nothing is promoted; with it 课 would have been.
        return self.event(record_id=f"fixture-M:e:{200 + i}", ts=ts, input="ke", sel=sel,
            sel_idx=sel_idx, top=["可", "课", "科"], sample_every=1, llm_skip="none",
            llm={"skip": "margin", "incumbent": "可", "best": "课", "margin": 1.65,
                 "n_scored": 3, "dropped": [], "prior_delta": 1.15, "prior_changed": False,
                 "prior_vetoed": True, "best_noprior": ""})

    def test_a_veto_is_loaded_and_filed_as_the_priors_decline(self):
        db, skipped = self.load_raw([self.vetoed(1, "2026-12-16T12:00:00+0800", "可", 0)])
        self.assertEqual(skipped, 0)
        row = db.execute("SELECT llm_prior_vetoed, decline_kind FROM ev").fetchone()
        self.assertEqual(tuple(row), (1, "prior"))

    def test_the_section_scores_the_veto(self):
        rows = [
            self.vetoed(1, "2026-12-16T12:00:00+0800", "可", 0),   # kept head: veto right
            self.vetoed(2, "2026-12-16T12:10:00+0800", "课", 1),   # took vetoed pick: wrong
            self.vetoed(3, "2026-12-16T12:20:00+0800", "科", 2),   # other
        ]
        db, _ = self.load_raw(rows)
        analyze.mark_retypes(db)
        r = analyze.wordhead_prior_split(db)
        self.assertEqual((r["vetoed_right"], r["vetoed_wrong"], r["vetoed_other"]), (1, 1, 1))
        # Not double-counted as blocked: the no-prior call promoted nothing.
        self.assertEqual(r["blocked_right"] + r["blocked_wrong"] + r["blocked_other"], 0)

    def test_a_kept_head_retyped_to_the_vetoed_pick_is_the_veto_wrong(self):
        kept = self.vetoed(1, "2026-12-16T12:00:00+0800", "可", 0)
        retype = self.vetoed(2, "2026-12-16T12:00:05+0800", "课", 1)
        db, _ = self.load_raw([kept, retype])
        analyze.mark_retypes(db)
        r = analyze.wordhead_prior_split(db)
        self.assertEqual((r["vetoed_right"], r["vetoed_wrong"]), (0, 2))

    def test_a_veto_counts_as_fully_recorded(self):
        db, _ = self.load_raw([self.vetoed(1, "2026-12-16T12:00:00+0800", "可", 0)])
        self.assertEqual(
            db.execute(f"SELECT COUNT(*) FROM ev WHERE {analyze.FULLY_RECORDED_SQL}").fetchone()[0],
            1)


class UserDictContamination(unittest.TestCase):
    """A committed promotion teaches the user dictionary: the next time the same
    code comes up, the promoted text can be Rime's own head. When the user then
    reaches past it, that miss is a cost of the promotion no paired table sees."""

    event = QualityV9.event
    load_raw = QualityV9.load_raw
    stats = QualityV9.stats

    def promo(self, i, ts, sel, sel_idx):
        return self.event(record_id=f"fixture-M:e:{300 + i}", ts=ts, input="vi", sel=sel,
            sel_idx=sel_idx, top=["知", "只"], sample_every=1, llm_skip="none",
            llm={"skip": "none", "text": "知", "incumbent": "只", "best": "知",
                 "margin": 3.46, "n_scored": 2, "dropped": []})

    def later(self, i, ts, top, sel, sel_idx, **kw):
        return self.event(record_id=f"fixture-M:e:{300 + i}", ts=ts, input="vi", sel=sel,
            sel_idx=sel_idx, top=top, sample_every=1, llm_skip="noctx", **kw)

    def contamination(self, rows):
        db, _ = self.load_raw(rows)
        analyze.mark_retypes(db)
        return analyze.userdict_contamination(db)

    def test_a_learned_head_the_user_reaches_past_is_counted(self):
        # The live case: 知 committed, retyped to 只 18 s later -- and 知 then
        # stays Rime's own head.
        r = self.contamination([
            self.promo(1, "2026-12-15T17:52:00+0800", "知", 0),
            self.later(2, "2026-12-15T17:52:18+0800", ["知", "只"], "只", 1),
            self.later(3, "2026-12-15T18:30:00+0800", ["知", "只"], "只", 1),
        ])
        self.assertEqual((r["committed"], r["committed_retyped"]), (1, 1))
        self.assertEqual((r["followed"], r["misses_retyped"], r["misses_kept"]), (1, 2, 0))
        self.assertEqual(r["pairs"][("vi", "知", "只")], 2)

    def test_a_miss_after_a_kept_promotion_is_not_the_promotions_cost(self):
        # The user wanted 知 then; they would have picked it by hand and the
        # dictionary would have learned it anyway.
        r = self.contamination([
            self.promo(1, "2026-12-15T10:00:00+0800", "知", 0),
            self.later(2, "2026-12-15T12:00:00+0800", ["知", "只"], "只", 1),
        ])
        self.assertEqual((r["misses_retyped"], r["misses_kept"], r["followed"]), (0, 1, 0))

    def test_an_unchanged_head_is_not_contamination(self):
        r = self.contamination([
            self.promo(1, "2026-12-15T17:52:00+0800", "知", 0),
            self.later(2, "2026-12-15T18:00:00+0800", ["只", "知"], "知", 1),
        ])
        self.assertEqual(r["misses_retyped"] + r["misses_kept"], 0)

    def test_a_promotion_the_user_did_not_commit_teaches_nothing(self):
        r = self.contamination([
            self.promo(1, "2026-12-15T17:52:00+0800", "只", 1),
            self.later(2, "2026-12-15T18:00:00+0800", ["知", "只"], "只", 1),
        ])
        self.assertEqual((r["committed"], r["misses_retyped"] + r["misses_kept"]), (0, 0))

    def test_a_miss_after_the_window_or_a_second_promotion_is_not_counted(self):
        r = self.contamination([
            self.promo(1, "2026-12-01T10:00:00+0800", "知", 0),
            self.later(2, "2026-12-09T10:00:00+0800", ["知", "只"], "只", 1),  # 8 days on
            self.promo(3, "2026-12-10T10:00:00+0800", "只", 1),  # promoted again: not learned
        ])
        self.assertEqual(r["misses_retyped"] + r["misses_kept"], 0)

    def test_the_head_being_restored_ends_the_attribution(self):
        r = self.contamination([
            self.promo(1, "2026-12-15T10:00:00+0800", "知", 0),
            self.later(2, "2026-12-15T10:05:00+0800", ["只", "知"], "只", 0),  # back to 只
            self.later(3, "2026-12-15T10:10:00+0800", ["知", "只"], "只", 1),
        ])
        self.assertEqual(r["misses_retyped"] + r["misses_kept"], 0)


class ConfusionRegressionCases(unittest.TestCase):
    def test_all_paths_and_reverse_pairs_are_kept_without_counting_sampled_hits(self):
        db = load_all([
            {"v": 8, "input": "ba", "top": ["吧", "把"], "sel": "把", "sel_idx": 1,
             "llm_skip": "noctx"},
            {"v": 8, "input": "ba", "top": ["吧", "把"], "sel": "把", "sel_idx": 1,
             "llm": {"skip": "none", "text": "吧", "incumbent": "把"}},
            {"v": 8, "input": "ba", "top": ["把", "吧"], "sel": "吧", "sel_idx": 1},
            {"v": 8, "input": "ba", "top": ["吧", "把"], "sel": "吧", "sel_idx": 0},
        ], [])
        self.assertEqual(tuple(analyze.confusion_pairs(db)[0]), ("ba", "吧", "把", 2, 2, 1, 1))
        self.assertEqual(len(analyze.confusion_pairs(db)), 2)
        self.assertEqual(len(analyze.confusion_pairs(db, 1)), 1)


if __name__ == "__main__":
    unittest.main()
