import pytest

from pocketmagpie.order import Position, Turns, landing_groups, ranked, ranked_points


def spots(found):
    return [(spot.column, spot.row) for spot in found]


def test_rows_go_across_then_down():
    assert spots(ranked(Turns("rows"), 3, 2)) == [
        (0, 0),
        (1, 0),
        (2, 0),
        (0, 1),
        (1, 1),
        (2, 1),
    ]


def test_columns_go_down_then_across():
    assert spots(ranked(Turns("columns"), 2, 2)) == [(0, 0), (0, 1), (1, 0), (1, 1)]


def test_spiral_starts_in_the_centre_and_goes_round_the_ring():
    found = spots(ranked(Turns("spiral"), 3, 3))
    assert found[0] == (1, 1)
    assert sorted(found[1:]) == sorted(set(found[1:]))
    assert (1, 1) not in found[1:]


def test_from_starts_at_the_position_nearest_its_point():
    found = spots(ranked(Turns("from", x=0.9, y=0.1), 4, 4))
    assert found[0] == (3, 0)
    assert found[-1] == (0, 3)


def test_random_is_every_position_once_and_the_seed_chooses_the_order():
    one = ranked(Turns("random", seed=1), 5, 4)
    assert sorted(one) == sorted(ranked(Turns("rows"), 5, 4))
    assert one == ranked(Turns("random", seed=1), 5, 4)
    assert one != ranked(Turns("random", seed=2), 5, 4)


def test_a_list_puts_its_positions_first_and_the_rest_in_reading_order():
    found = ranked(Turns("list", sequence=[(3, 2), (1, 1)]), 3, 2)
    assert spots(found) == [(2, 1), (0, 0), (1, 0), (2, 0), (0, 1), (1, 1)]


def test_reverse_turns_the_order_around():
    assert (
        ranked(Turns("spiral", reverse=True), 3, 3)
        == (ranked(Turns("spiral"), 3, 3)[::-1])
    )


@pytest.mark.parametrize(
    ("sequence", "says"),
    [([(4, 1)], "outside"), ([(1, 1), (1, 1)], "twice")],
)
def test_a_list_position_outside_the_grid_or_named_twice_is_refused(sequence, says):
    with pytest.raises(ValueError, match=says):
        ranked(Turns("list", sequence=sequence), 3, 2)


def test_together_lands_positions_in_groups_of_that_many():
    groups = landing_groups(Turns("rows", together=2), 3, 1)
    assert [spots(group) for group in groups] == [[(0, 0), (1, 0)], [(2, 0)]]


def test_groups_are_made_only_of_the_wanted_positions_in_their_order():
    wanted = [Position(1, 1), Position(0, 0), Position(0, 1)]
    groups = landing_groups(Turns("rows", together=2), 2, 2, wanted)
    assert [spots(group) for group in groups] == [[(0, 0), (0, 1)], [(1, 1)]]


def test_points_spiral_round_their_ring_as_a_grid_does():
    centres = [
        ((column + 0.4 + 0.02 * row) / 3, (row + 0.6 - 0.03 * column) / 3)
        for row in range(3)
        for column in range(3)
    ]
    found = [
        divmod(number, 3)[::-1] for number in ranked_points(Turns("spiral"), centres)
    ]
    assert found == spots(ranked(Turns("spiral"), 3, 3))
