"""Tests of the delay report's arithmetic, on plain rows of a recorder."""

from __future__ import annotations

import unittest

from support import load

report = load("delay_report")

C0, C1, C2, M1 = (
    b"ctx-trigger-00000",
    b"ctx-run-one-00000",
    b"ctx-run-two-00000",
    b"ctx-manual-0000000",
)
T = 1_000_000.0


def run(context: bytes, t: float, **more: object):
    values: dict[str, object] = {
        "automation": "automation.lamps",
        "description": "state of binary_sensor.sample_pir",
        "trigger_id": C0,
    }
    values.update(more)
    return report.Run(context_id=context, t=T + t, **values)  # type: ignore[arg-type]


def call(context: bytes, t: float, *entities: str):
    return report.Call(t=T + t, context_id=context, entities=entities)


def change(entity: str, t: float, context: bytes | None = C1, changed: bool = True):
    return report.Change(t=T + t, entity_id=entity, context_id=context, changed=changed)


def trigger(entity: str, t: float, context: bytes = C0):
    return report.Trigger(t=T + t, entity_id=entity, context_id=context)


def build(runs, calls, changes, triggers=(), users=None, fallback=10.0, slowest=5):
    return report.build_report(
        list(runs),
        list(calls),
        list(changes),
        list(triggers),
        users or {},
        fallback,
        slowest,
    )


def row(result, target: str, source: str | None = None):
    found = [
        f for f in result.figures if f.target == target and source in (None, f.source)
    ]
    assert len(found) == 1, [(f.source, f.target) for f in result.figures]
    return found[0]


class NearestRankTest(unittest.TestCase):
    def test_the_value_at_the_rank_of_the_percentile(self) -> None:
        ten = [float(n) for n in range(10, 0, -1)]
        self.assertEqual(report.nearest_rank(ten, 50), 5.0)
        self.assertEqual(report.nearest_rank(ten, 90), 9.0)
        self.assertEqual(report.nearest_rank(ten, 100), 10.0)
        three = [3.0, 1.0, 2.0]
        self.assertEqual(report.nearest_rank(three, 50), 2.0)
        self.assertEqual(report.nearest_rank(three, 90), 3.0)

    def test_one_value_is_every_percentile(self) -> None:
        self.assertEqual(report.nearest_rank([7.5], 1), 7.5)
        self.assertEqual(report.nearest_rank([7.5], 90), 7.5)

    def test_milliseconds_round(self) -> None:
        self.assertEqual(report.milliseconds(1.1004), 1100)
        self.assertEqual(report.milliseconds(0.0006), 1)


class JoinByContextTest(unittest.TestCase):
    def setUp(self) -> None:
        # A run as the recorder held it: the PIR changed,
        # the group's call and its members' calls came at once, and the two switches
        # were called 600 ms later.
        self.result = build(
            [run(C1, 0.003)],
            [
                call(C1, 0.004, "light.sample_group"),
                call(C1, 0.005, "light.sample_ceiling", "light.sample_floor"),
                call(C1, 0.600, "switch.sample_plug"),
            ],
            [
                change("light.sample_group", 0.800),
                change("switch.sample_plug", 1.100),
                change("light.sample_floor", 1.150),
                # Another context's change before the run's own one is not the effect.
                change("switch.sample_plug", 0.700, context=b"other-context-0000"),
            ],
            [trigger("binary_sensor.sample_pir", 0.0)],
        )

    def test_the_source_is_the_entity_of_the_parent_context(self) -> None:
        self.assertEqual(
            {f.source for f in self.result.figures}, {"binary_sensor.sample_pir"}
        )

    def test_the_delay_counts_from_the_trigger_change(self) -> None:
        figures = row(self.result, "switch.sample_plug")
        self.assertEqual(
            (figures.runs, figures.p50, figures.p90, figures.longest),
            (1, 1100, 1100, 1100),
        )

    def test_it_splits_into_home_assistants_part_and_the_devices(self) -> None:
        figures = row(self.result, "switch.sample_plug")
        self.assertEqual((figures.ha_p90, figures.device_p90), (600, 500))

    def test_each_entity_of_a_fan_out_has_its_row(self) -> None:
        self.assertEqual(
            sorted(f.target for f in self.result.figures),
            [
                "light.sample_ceiling",
                "light.sample_floor",
                "light.sample_group",
                "switch.sample_plug",
            ],
        )

    def test_a_target_that_never_changes_counts_as_unchanged(self) -> None:
        figures = row(self.result, "light.sample_ceiling")
        self.assertEqual((figures.runs, figures.unchanged), (0, 1))
        self.assertEqual(self.result.unchanged, 1)
        self.assertEqual(self.result.samples, 3)

    def test_the_rows_come_slowest_first(self) -> None:
        self.assertEqual(
            [f.target for f in self.result.figures][:2],
            ["light.sample_floor", "switch.sample_plug"],
        )

    def test_the_slowest_runs_follow(self) -> None:
        self.assertEqual(self.result.slowest[0].target, "light.sample_floor")
        self.assertEqual(round(self.result.slowest[0].total, 3), 1.15)


class FallbackTest(unittest.TestCase):
    def test_a_change_with_no_context_counts_within_the_limit(self) -> None:
        result = build(
            [run(C1, 0.0)],
            [call(C1, 0.1, "switch.a")],
            [change("switch.a", 3.1, context=b"fresh-context-0000")],
            [trigger("binary_sensor.sample_pir", 0.0)],
        )
        self.assertEqual(row(result, "switch.a").p90, 3100)

    def test_a_change_after_the_limit_does_not_count(self) -> None:
        result = build(
            [run(C1, 0.0)],
            [call(C1, 0.1, "switch.a")],
            [change("switch.a", 11.2, context=b"fresh-context-0000")],
        )
        self.assertEqual(row(result, "switch.a").unchanged, 1)

    def test_a_longer_limit_takes_it(self) -> None:
        result = build(
            [run(C1, 0.0)],
            [call(C1, 0.1, "switch.a")],
            [change("switch.a", 11.2, context=b"fresh-context-0000")],
            fallback=20.0,
        )
        self.assertEqual(row(result, "switch.a").runs, 1)

    def test_a_row_of_attributes_alone_does_not_count(self) -> None:
        result = build(
            [run(C1, 0.0)],
            [call(C1, 0.1, "switch.a")],
            [change("switch.a", 0.5, context=b"fresh-context-0000", changed=False)],
        )
        self.assertEqual(row(result, "switch.a").unchanged, 1)

    def test_a_change_before_the_call_does_not_count(self) -> None:
        result = build(
            [run(C1, 0.0)],
            [call(C1, 1.0, "switch.a")],
            [change("switch.a", 0.5, context=C1)],
        )
        self.assertEqual(row(result, "switch.a").unchanged, 1)

    def test_a_row_with_the_context_counts_whatever_its_kind(self) -> None:
        result = build(
            [run(C1, 0.0)],
            [call(C1, 0.1, "light.a")],
            [change("light.a", 20.0, context=C1, changed=False)],
        )
        self.assertEqual(row(result, "light.a").runs, 1)


class SourceTest(unittest.TestCase):
    def test_the_entity_that_the_description_names_wins(self) -> None:
        result = build(
            [run(C1, 0.2, description="state of binary_sensor.sample_zone")],
            [call(C1, 0.3, "switch.a")],
            [change("switch.a", 0.5)],
            [
                trigger("binary_sensor.sample_pir", 0.0),
                trigger("binary_sensor.sample_zone", 0.1),
            ],
        )
        self.assertEqual(row(result, "switch.a").source, "binary_sensor.sample_zone")
        self.assertEqual(row(result, "switch.a").p90, 400)

    def test_with_no_name_the_first_change_wins(self) -> None:
        result = build(
            [run(C1, 0.2, description="time pattern")],
            [call(C1, 0.3, "switch.a")],
            [change("switch.a", 0.5)],
            [
                trigger("binary_sensor.b", 0.1),
                trigger("binary_sensor.a", 0.0),
            ],
        )
        self.assertEqual(row(result, "switch.a").source, "binary_sensor.a")

    def test_a_run_with_no_state_change_takes_its_description(self) -> None:
        result = build(
            [run(C1, 5.0, description="time pattern", trigger_id=None)],
            [call(C1, 5.1, "switch.a")],
            [change("switch.a", 5.4)],
        )
        figures = row(result, "switch.a")
        self.assertEqual(figures.source, "time pattern")
        # The delay counts from the run's own start.
        self.assertEqual(
            (figures.ha_p90, figures.device_p90, figures.p90), (100, 300, 400)
        )

    def test_a_run_with_no_description_has_an_unknown_trigger(self) -> None:
        result = build(
            [run(C1, 5.0, description=None, trigger_id=None)],
            [call(C1, 5.1, "switch.a")],
            [change("switch.a", 5.4)],
        )
        self.assertEqual(row(result, "switch.a").source, "unknown trigger")


class ManualActionTest(unittest.TestCase):
    def setUp(self) -> None:
        manual = report.Run(
            context_id=M1, t=T + 200.0, automation=report.MANUAL, user_id="u-ann"
        )
        self.result = build(
            [manual],
            [call(M1, 200.0, "script.sample_scene"), call(M1, 200.2, "light.b")],
            [change("light.b", 200.5, context=M1)],
            users={"u-ann": "Ann"},
        )

    def test_the_source_is_the_user(self) -> None:
        figures = row(self.result, "light.b")
        self.assertEqual((figures.source, figures.automation), ("user Ann", "manual"))

    def test_the_delay_counts_from_the_first_call(self) -> None:
        figures = row(self.result, "light.b")
        self.assertEqual(
            (figures.p90, figures.ha_p90, figures.device_p90), (500, 200, 300)
        )
        self.assertEqual(self.result.manual_runs, 1)

    def test_an_unknown_user_shows_the_user_id(self) -> None:
        manual = report.Run(
            context_id=M1, t=T + 1.0, automation=report.MANUAL, user_id="u-missing"
        )
        result = build(
            [manual], [call(M1, 1.0, "light.b")], [change("light.b", 1.5, M1)]
        )
        self.assertEqual(row(result, "light.b").source, "user u-missing")


class AggregateTest(unittest.TestCase):
    def test_runs_of_one_key_make_one_row(self) -> None:
        runs, calls, changes, triggers = [], [], [], []
        for index in range(10):
            context = f"ctx-run-{index:010d}".encode()
            parent = f"ctx-trg-{index:010d}".encode()
            start = index * 100.0
            runs.append(run(context, start + 0.001, trigger_id=parent))
            triggers.append(trigger("binary_sensor.sample_pir", start, parent))
            calls.append(call(context, start + 0.002, "switch.a"))
            # The delays are 1, 2, ... 10 seconds.
            changes.append(change("switch.a", start + (index + 1), context))
        result = build(runs, calls, changes, triggers)
        figures = row(result, "switch.a")
        self.assertEqual(
            (figures.runs, figures.p50, figures.p90, figures.longest),
            (10, 5000, 9000, 10000),
        )
        self.assertEqual(len(result.figures), 1)
        self.assertEqual(result.runs, 10)

    def test_the_slowest_list_is_cut_to_its_count(self) -> None:
        runs = [
            run(f"ctx-run-{n:010d}".encode(), n * 100.0, trigger_id=None)
            for n in range(4)
        ]
        calls = [call(r.context_id, r.t - T, "switch.a") for r in runs]
        changes = [
            change("switch.a", r.t - T + n + 1, r.context_id)
            for n, r in enumerate(runs)
        ]
        result = build(runs, calls, changes, slowest=2)
        self.assertEqual([round(s.total) for s in result.slowest], [4, 3])
        self.assertEqual(build(runs, calls, changes, slowest=0).slowest, [])

    def test_a_run_with_no_call_is_not_counted(self) -> None:
        result = build([run(C1, 0.0)], [], [])
        self.assertEqual((result.runs, result.figures), (0, []))

    def test_a_call_with_no_entity_names_no_target(self) -> None:
        result = build([run(C1, 0.0)], [call(C1, 0.1)], [])
        self.assertEqual((result.runs, result.figures), (0, []))

    def test_the_earliest_call_of_a_target_counts(self) -> None:
        result = build(
            [run(C1, 0.0)],
            [call(C1, 2.0, "switch.a"), call(C1, 0.5, "switch.a")],
            [change("switch.a", 3.0)],
        )
        self.assertEqual(row(result, "switch.a").ha_p90, 500)

    def test_the_two_runs_of_one_motion_make_two_samples(self) -> None:
        result = build(
            [run(C1, 0.003), run(C2, 0.008)],
            [call(C1, 0.004, "switch.a"), call(C2, 0.009, "switch.a")],
            [change("switch.a", 0.5, C1), change("switch.a", 1.0, C2)],
            [trigger("binary_sensor.sample_pir", 0.0)],
        )
        self.assertEqual(row(result, "switch.a").runs, 2)


if __name__ == "__main__":
    unittest.main()
