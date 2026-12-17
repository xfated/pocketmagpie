import pytest

from contracts import checks
from pocketmagpie import mattes

NAMES = list(mattes.MATTES)
EXAMPLES = [
    (name, n) for name in NAMES for n in range(len(mattes.MATTES[name].examples))
]


@pytest.mark.parametrize("name", NAMES)
def test_a_matte_is_listed_and_described(name):
    checks.check_listed_and_described("transitions", "mattes", mattes.MATTES, name)


@pytest.mark.parametrize("name", NAMES)
def test_the_examples_of_a_matte_are_valid_and_the_same_after_saving(name):
    checks.check_examples_are_valid_and_stable(mattes.MATTES[name])


@pytest.mark.parametrize(("name", "number"), EXAMPLES)
def test_a_matte_opens_from_black_to_white(name, number, library):
    tool = mattes.MATTES[name]
    checks.check_matte_opens_from_black_to_white(tool, tool.examples[number], library)
