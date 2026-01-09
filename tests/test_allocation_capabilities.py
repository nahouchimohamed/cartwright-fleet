import pytest

from cartwright.allocation import Capabilities, mismatch, satisfies
from cartwright.tasks import Requirements


def test_default_requirements_fit_a_default_robot():
    assert satisfies(Capabilities(), Requirements())


def test_defaults_describe_a_single_tote_amr():
    caps = Capabilities()
    assert (caps.totes, caps.max_payload_kg, caps.classes) == (1, 25.0, frozenset({"amr"}))


def test_of_accepts_any_iterable_of_classes():
    caps = Capabilities.of(totes=2, classes=["amr", "cold", "amr"])
    assert caps.classes == frozenset({"amr", "cold"})


@pytest.mark.parametrize(
    ("capabilities", "requirements", "reason"),
    [
        (Capabilities(totes=1), Requirements(totes=3), "needs 3 totes, robot has 1"),
        (
            Capabilities(max_payload_kg=25),
            Requirements(payload_kg=40.5),
            "payload 40.5 kg exceeds the robot's 25 kg",
        ),
        (Capabilities(), Requirements(classes=["cold"]), "robot lacks class 'cold'"),
        (
            Capabilities(),
            Requirements(classes=["cold", "hazmat"]),
            "robot lacks class 'cold', 'hazmat'",
        ),
    ],
)
def test_mismatch_names_the_first_problem(capabilities, requirements, reason):
    assert mismatch(capabilities, requirements) == reason
    assert not satisfies(capabilities, requirements)


@pytest.mark.parametrize(
    ("capabilities", "requirements"),
    [
        (Capabilities(totes=4), Requirements(totes=4)),
        (Capabilities(max_payload_kg=25), Requirements(payload_kg=25)),
        (Capabilities.of(classes=["amr", "cold"]), Requirements(classes=["cold"])),
        (
            Capabilities.of(totes=2, max_payload_kg=60, classes=["amr", "cold"]),
            Requirements(totes=2, payload_kg=55, classes=["amr", "cold"]),
        ),
    ],
)
def test_requirements_at_the_limit_are_satisfied(capabilities, requirements):
    assert mismatch(capabilities, requirements) is None
    assert satisfies(capabilities, requirements)


def test_totes_are_checked_before_payload_and_classes():
    reason = mismatch(Capabilities(), Requirements(totes=2, payload_kg=99, classes=["cold"]))
    assert reason == "needs 2 totes, robot has 1"
