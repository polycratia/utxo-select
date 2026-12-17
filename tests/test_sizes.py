"""Virtual size and fee estimation on its own.

An estimate that comes out low is the failure that matters: a transaction
paying for fewer virtual bytes than it occupies bids under the rate it meant to
and can sit in the mempool for a day. The figures here are written out rather
than derived from the code that produces them, and every rounding boundary is
checked from both sides - a weight that is not a whole number of virtual bytes,
a fee that is not a whole number of base units, the marker and flag that only a
transaction with a witness input carries, and the 253rd input, where the count
in the overhead stops fitting in a single byte.

One group below is pinned to the shapes a wallet reads off a block explorer
rather than to anything in this package: the sizes a 1-in-1-out spend of each
script type occupies, the 1-in-2-out payment with change, and a spend mixing a
legacy input with a witness one. An estimate may sit one virtual byte above a
published figure, because a signature is counted at its maximum length and the
whole is rounded up, and it may never sit below it.
"""

import pytest

from utxo_select import (
    WITNESS_SCALE_FACTOR,
    ScriptType,
    estimate_fee,
    estimate_vsize,
    estimate_weight,
)
from utxo_select.sizes import (
    INPUT_OVERHEAD_VSIZE,
    OUTPUT_OVERHEAD_VSIZE,
    _count_varint_size,
    estimate_shaped_weight,
    input_weight,
    output_weight,
    weight_to_vsize,
)

# version 4 + input count 1 + output count 1 + locktime 4, none of it witness.
TX_OVERHEAD_WEIGHT = 40
TX_OVERHEAD_VSIZE = 10

MARKER_AND_FLAG_WEIGHT = 2
EMPTY_WITNESS_WEIGHT = 1

NOT_PLAIN_INTS = (True, 1.0, "1", None)

INPUT_WEIGHTS = {
    ScriptType.P2PKH: 592,
    ScriptType.P2WPKH: 272,
    ScriptType.P2TR: 230,
}
OUTPUT_WEIGHTS = {
    ScriptType.P2PKH: 136,
    ScriptType.P2WPKH: 124,
    ScriptType.P2TR: 172,
}
INPUT_VSIZES = {
    ScriptType.P2PKH: 148,
    ScriptType.P2WPKH: 68,
    ScriptType.P2TR: 58,
}
OUTPUT_VSIZES = {
    ScriptType.P2PKH: 34,
    ScriptType.P2WPKH: 31,
    ScriptType.P2TR: 43,
}

# A legacy input and a witness one paying two witness outputs: 261 bytes of
# non-witness data, 2 for the marker and flag, 1 for the empty witness stack
# the legacy input carries beside them, and 108 for the witness one - 1155
# weight units, and 289 virtual bytes once.
MIXED_PUBLISHED_VSIZE = 289

# (inputs, outputs, virtual size) of shapes as they are published, each the
# weight of the shape divided by four and rounded up.
PUBLISHED_SHAPES = (
    ("1-in 1-out p2pkh", [ScriptType.P2PKH], [ScriptType.P2PKH], 192),
    ("1-in 1-out p2wpkh", [ScriptType.P2WPKH], [ScriptType.P2WPKH], 110),
    ("1-in 1-out p2tr key path", [ScriptType.P2TR], [ScriptType.P2TR], 111),
    (
        "1-in 2-out p2wpkh",
        [ScriptType.P2WPKH],
        [ScriptType.P2WPKH, ScriptType.P2WPKH],
        141,
    ),
    (
        "legacy and witness in one spend",
        [ScriptType.P2PKH, ScriptType.P2WPKH],
        [ScriptType.P2WPKH, ScriptType.P2WPKH],
        MIXED_PUBLISHED_VSIZE,
    ),
)


def test_a_transaction_with_nothing_in_it_costs_its_overhead():
    assert estimate_weight([], []) == TX_OVERHEAD_WEIGHT
    assert estimate_shaped_weight([], []) == TX_OVERHEAD_WEIGHT
    assert estimate_vsize([], []) == TX_OVERHEAD_VSIZE


@pytest.mark.parametrize("script_type", list(ScriptType))
def test_a_script_type_fixes_what_an_input_and_an_output_weigh(script_type):
    assert script_type.input_weight == INPUT_WEIGHTS[script_type]
    assert script_type.output_weight == OUTPUT_WEIGHTS[script_type]
    assert script_type.input_vsize == INPUT_VSIZES[script_type]
    assert script_type.output_vsize == OUTPUT_VSIZES[script_type]
    assert (
        script_type.input_vsize * WITNESS_SCALE_FACTOR
        >= script_type.input_weight
    )


def test_only_a_witness_program_is_segwit():
    assert ScriptType.P2PKH.is_segwit is False
    assert ScriptType.P2WPKH.is_segwit is True
    assert ScriptType.P2TR.is_segwit is True


@pytest.mark.parametrize(
    "weight, vsize",
    [(0, 0), (1, 1), (3, 1), (4, 1), (5, 2), (230, 58), (438, 110), (904, 226)],
)
def test_a_weight_becomes_a_virtual_size_rounded_up(weight, vsize):
    assert weight_to_vsize(weight) == vsize
    assert vsize * WITNESS_SCALE_FACTOR >= weight
    assert (vsize - 1) * WITNESS_SCALE_FACTOR < weight or weight == 0


@pytest.mark.parametrize(
    "inputs, outputs, published",
    [shape[1:] for shape in PUBLISHED_SHAPES],
    ids=[shape[0] for shape in PUBLISHED_SHAPES],
)
def test_an_estimate_sits_on_the_published_shape_or_one_byte_above_it(
    inputs, outputs, published
):
    vsize = estimate_vsize(inputs, outputs)

    assert vsize >= published
    assert vsize <= published + 1


@pytest.mark.parametrize("outputs, published", [(1, 192), (2, 226)])
def test_the_hint_model_pins_the_same_legacy_shapes(outputs, published):
    hinted = weight_to_vsize(
        estimate_shaped_weight([(None, 107)], [(None, 25)] * outputs)
    )
    typed = estimate_vsize([ScriptType.P2PKH], [ScriptType.P2PKH] * outputs)

    assert hinted == typed == published


def test_the_mixed_published_shape_pays_for_the_marker_and_flag_once():
    priced_apart = (
        TX_OVERHEAD_WEIGHT
        + ScriptType.P2PKH.input_weight
        + ScriptType.P2WPKH.input_weight
        + 2 * ScriptType.P2WPKH.output_weight
    )
    weight = estimate_weight(
        [ScriptType.P2PKH, ScriptType.P2WPKH],
        [ScriptType.P2WPKH, ScriptType.P2WPKH],
    )

    assert priced_apart == 1152
    assert weight == 1155
    assert weight - priced_apart == (
        MARKER_AND_FLAG_WEIGHT + EMPTY_WITNESS_WEIGHT
    )
    assert weight_to_vsize(weight) == MIXED_PUBLISHED_VSIZE


def test_the_witness_discount_reaches_the_virtual_size():
    assert estimate_weight([ScriptType.P2PKH], [ScriptType.P2PKH]) == 768
    assert estimate_vsize([ScriptType.P2PKH], [ScriptType.P2PKH]) == 192

    assert estimate_weight([ScriptType.P2WPKH], [ScriptType.P2WPKH]) == 438
    assert estimate_vsize([ScriptType.P2WPKH], [ScriptType.P2WPKH]) == 110

    assert estimate_weight([ScriptType.P2TR], [ScriptType.P2TR]) == 444
    assert estimate_vsize([ScriptType.P2TR], [ScriptType.P2TR]) == 111


def test_the_marker_and_flag_are_counted_once_for_the_transaction():
    one = estimate_weight([ScriptType.P2WPKH], [ScriptType.P2PKH])
    two = estimate_weight(
        [ScriptType.P2WPKH, ScriptType.P2WPKH], [ScriptType.P2PKH]
    )

    assert one == 450
    assert two == 722
    assert two - one == ScriptType.P2WPKH.input_weight


def test_a_legacy_input_pays_for_its_empty_witness_stack():
    priced_apart = (
        TX_OVERHEAD_WEIGHT
        + ScriptType.P2PKH.input_weight
        + ScriptType.P2WPKH.input_weight
        + ScriptType.P2PKH.output_weight
    )
    mixed = estimate_weight(
        [ScriptType.P2PKH, ScriptType.P2WPKH], [ScriptType.P2PKH]
    )

    assert priced_apart == 1040
    assert mixed == 1043
    assert mixed - priced_apart == MARKER_AND_FLAG_WEIGHT + EMPTY_WITNESS_WEIGHT

    two_legacy = estimate_weight(
        [ScriptType.P2PKH, ScriptType.P2PKH, ScriptType.P2WPKH],
        [ScriptType.P2PKH],
    )
    assert two_legacy == 1636
    assert two_legacy - mixed == (
        ScriptType.P2PKH.input_weight + EMPTY_WITNESS_WEIGHT
    )


def test_a_witness_output_does_not_make_a_witness_transaction():
    assert estimate_weight([ScriptType.P2PKH], [ScriptType.P2WPKH]) == 756
    assert estimate_vsize([ScriptType.P2PKH], [ScriptType.P2WPKH]) == 189


@pytest.mark.parametrize("script_size", [1, 25, 72, 107, 148])
def test_a_size_hint_is_read_as_a_legacy_shape(script_size):
    assert input_weight(None, script_size) == (
        (INPUT_OVERHEAD_VSIZE + script_size) * WITNESS_SCALE_FACTOR
    )
    assert output_weight(None, script_size) == (
        (OUTPUT_OVERHEAD_VSIZE + script_size) * WITNESS_SCALE_FACTOR
    )


def test_the_legacy_defaults_and_the_legacy_type_agree():
    assert input_weight(None, 107) == ScriptType.P2PKH.input_weight
    assert output_weight(None, 25) == ScriptType.P2PKH.output_weight
    assert estimate_shaped_weight(
        [(None, 107)], [(None, 25), (None, 25)]
    ) == estimate_weight(
        [ScriptType.P2PKH], [ScriptType.P2PKH, ScriptType.P2PKH]
    )


@pytest.mark.parametrize("script_type", list(ScriptType))
def test_a_named_type_leaves_the_hint_beside_it_unread(script_type):
    assert input_weight(script_type, 1) == script_type.input_weight
    assert input_weight(script_type, 10_000) == script_type.input_weight
    assert output_weight(script_type, 1) == script_type.output_weight
    assert output_weight(script_type, 10_000) == script_type.output_weight


def test_a_hinted_input_is_still_legacy_in_a_witness_transaction():
    shaped = estimate_shaped_weight(
        [(None, 107), (ScriptType.P2WPKH, 0)], [(None, 25)]
    )

    assert shaped == 1043
    assert shaped == estimate_weight(
        [ScriptType.P2PKH, ScriptType.P2WPKH], [ScriptType.P2PKH]
    )


def test_an_input_priced_on_its_own_never_understates_the_whole():
    inputs = [ScriptType.P2TR] * 3
    priced_apart = (
        TX_OVERHEAD_VSIZE
        + 3 * ScriptType.P2TR.input_vsize
        + ScriptType.P2TR.output_vsize
    )

    assert priced_apart == 227
    assert estimate_vsize(inputs, [ScriptType.P2TR]) == 226

    legacy_apart = (
        TX_OVERHEAD_VSIZE
        + ScriptType.P2PKH.input_vsize
        + ScriptType.P2PKH.output_vsize
    )
    assert estimate_vsize([ScriptType.P2PKH], [ScriptType.P2PKH]) == legacy_apart


@pytest.mark.parametrize(
    "count, size",
    [(0, 1), (1, 1), (252, 1), (253, 3), (65_535, 3), (65_536, 5)],
)
def test_a_count_varint_grows_with_what_it_counts(count, size):
    assert _count_varint_size(count) == size


@pytest.mark.parametrize("count", [0, 1, 2, 252])
def test_a_count_up_to_252_is_billed_as_a_single_byte(count):
    priced = (
        TX_OVERHEAD_WEIGHT
        + count * ScriptType.P2PKH.input_weight
        + ScriptType.P2PKH.output_weight
    )

    assert (
        estimate_weight([ScriptType.P2PKH] * count, [ScriptType.P2PKH])
        == priced
    )


def test_the_253rd_input_costs_one_input_and_two_vbytes_more():
    created = [ScriptType.P2PKH]
    at_the_limit = estimate_vsize([ScriptType.P2PKH] * 252, created)
    past_it = estimate_vsize([ScriptType.P2PKH] * 253, created)

    assert past_it - at_the_limit == ScriptType.P2PKH.input_vsize + 2


def test_the_253rd_output_costs_two_vbytes_more_as_well():
    spent = [ScriptType.P2PKH]
    at_the_limit = estimate_vsize(spent, [ScriptType.P2PKH] * 252)
    past_it = estimate_vsize(spent, [ScriptType.P2PKH] * 253)

    assert past_it - at_the_limit == ScriptType.P2PKH.output_vsize + 2


def test_the_parts_may_arrive_as_iterators():
    assert (
        estimate_weight(
            iter([ScriptType.P2PKH]),
            (script_type for script_type in [ScriptType.P2PKH]),
        )
        == 768
    )
    assert (
        estimate_shaped_weight(
            iter([(None, 107)]),
            (shape for shape in [(None, 25)]),
        )
        == 768
    )


@pytest.mark.parametrize(
    "inputs, outputs",
    [
        ([None], [ScriptType.P2PKH]),
        ([ScriptType.P2PKH], [None]),
        (["p2pkh"], []),
        ([], ["p2pkh"]),
        ([148], []),
        ([], [34]),
    ],
)
def test_a_part_that_does_not_name_a_script_type_is_refused(inputs, outputs):
    with pytest.raises(TypeError):
        estimate_weight(inputs, outputs)
    with pytest.raises(TypeError):
        estimate_vsize(inputs, outputs)


@pytest.mark.parametrize(
    "vsize, fee_rate, fee",
    [
        (0, 12_000, 0),
        (192, 0, 0),
        (0, 0, 0),
        (1, 1, 1),
        (1, 999, 1),
        (192, 250, 48),
        (193, 250, 49),
        (192, 1_000, 192),
        (110, 12_000, 1_320),
        (141, 12_000, 1_692),
        (148, 12_000, 1_776),
        (226, 12_000, 2_712),
    ],
)
def test_a_fee_is_rounded_up_to_the_base_unit(vsize, fee_rate, fee):
    assert estimate_fee(vsize, fee_rate) == fee


@pytest.mark.parametrize("vsize", [1, 10, 110, 192, 226, 1_001])
@pytest.mark.parametrize("fee_rate", [1, 250, 1_000, 2_999, 12_000])
def test_a_fee_never_bids_under_the_rate_it_was_quoted(vsize, fee_rate):
    fee = estimate_fee(vsize, fee_rate)

    assert fee * 1_000 >= vsize * fee_rate
    assert (fee - 1) * 1_000 < vsize * fee_rate


@pytest.mark.parametrize("amount", [-1, -1_000])
def test_a_fee_refuses_a_size_or_a_rate_out_of_range(amount):
    with pytest.raises(ValueError):
        estimate_fee(amount, 1_000)
    with pytest.raises(ValueError):
        estimate_fee(192, amount)


@pytest.mark.parametrize("amount", NOT_PLAIN_INTS)
def test_a_fee_refuses_an_amount_that_is_not_a_plain_int(amount):
    with pytest.raises(TypeError):
        estimate_fee(amount, 1_000)
    with pytest.raises(TypeError):
        estimate_fee(192, amount)
