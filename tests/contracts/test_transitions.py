import pytest

from contracts import checks
from pocketmagpie import transitions

NAMES = list(transitions.TRANSITIONS)
EXAMPLES = [
    (name, n)
    for name in NAMES
    for n in range(len(transitions.TRANSITIONS[name].examples))
]


@pytest.mark.parametrize("name", NAMES)
def test_a_transition_is_listed_and_described(name):
    checks.check_listed_and_described(
        "transitions", "transitions", transitions.TRANSITIONS, name
    )


@pytest.mark.parametrize("name", NAMES)
def test_the_examples_of_a_transition_are_valid_and_the_same_after_saving(
    name, library
):
    checks.check_examples_are_valid_and_stable(transitions.TRANSITIONS[name])


@pytest.mark.parametrize(("name", "number"), EXAMPLES)
def test_a_transition_goes_from_the_shot_before_to_the_next(name, number, library):
    tool = transitions.TRANSITIONS[name]
    checks.check_transition_goes_from_one_shot_to_the_next(
        tool, tool.examples[number], library
    )


@pytest.mark.parametrize(
    ("name", "number"),
    [pair for pair in EXAMPLES if not transitions.needs_overlap(pair[0])],
)
def test_a_transition_without_overlap_reads_no_spare_footage(name, number, library):
    tool = transitions.TRANSITIONS[name]
    checks.check_transition_without_overlap_reads_no_spare_footage(
        tool, tool.examples[number], library
    )
