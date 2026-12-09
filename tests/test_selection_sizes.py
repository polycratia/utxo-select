"""How a selection is priced: by script type through weight, or by a hint.

The numbers here are written out rather than derived, because the point of the
weight path is what a per-input size cannot see: the witness discount, the
marker and flag billed once for the transaction, and the fraction of a byte
that rounding every input on its own would add.

That last difference is also where branch-and-bound is at its most delicate:
its search prices each candidate on its own, so a subset can look exact and
still fall one base unit short of the transaction it would form. The cases at
the end of this module sit on that boundary and on the tolerance the change
type fixes around it.
"""

import pytest

from utxo_select import (
    ChangePolicy,
    FailureReason,
    ScriptType,
    Selection,
    SelectionFailure,
    SelectionRequest,
    Target,
    Utxo,
    estimate_fee,
    select_branch_and_bound,
    select_largest_first,
)

FEE_RATE = 12_000

# version 4 + input count 1 + output count 1 + locktime 4, no witness.
TX_OVERHEAD_VSIZE = 10

# A cheaper rate, where one virtual byte costs exactly one base unit and the
# figures below can be read as sizes.
CHEAP_RATE = 1_000

# One P2WPKH input paying one P2WPKH target, with and without P2WPKH change.
WITNESS_CHANGELESS_VSIZE = 110
WITNESS_CHANGE_VSIZE = 141

# 31 vbytes for a P2WPKH change output now plus 68 to spend it later, against
# the 34 and 148 of the legacy shapes a size hint describes.
WITNESS_COST_OF_CHANGE = 99

# What the search adds up for an exact match: 41 vbytes of overhead and target
# before any input, plus 68 for the input itself. One short of the 110 the
# transaction actually occupies, because the marker and flag are billed once
# for the whole of it and not to any single part.
SEARCHED_EXACT_VALUE = 100_000 + 41 + 68

# 253 legacy inputs and one legacy target: 12 vbytes of overhead, two more than
# usual because the input count no longer fits in a single byte, plus 148 for
# every input and 34 for the target.
CONSOLIDATION_INPUTS = 253
CONSOLIDATION_VSIZE = 12 + CONSOLIDATION_INPUTS * 148 + 34


def hinted_wallet(value=200_000):
    return [Utxo(txid="a" * 64, vout=0, value=value, confirmations=6)]


def typed_wallet(script_type, value=200_000):
    return [
        Utxo(
            txid="a" * 64,
            vout=0,
            value=value,
            confirmations=6,
            script_type=script_type,
        )
    ]


def request(
    *,
    target_type=None,
    change_type=None,
    fee_rate=FEE_RATE,
    value=100_000,
    dust_threshold=546,
):
    return SelectionRequest(
        targets=(Target(value=value, script_type=target_type),),
        fee_rate=fee_rate,
        dust_threshold=dust_threshold,
        change_policy=ChangePolicy.ALLOW_CHANGE,
        change_script_type=change_type,
    )


def witness_request():
    return request(
        target_type=ScriptType.P2WPKH,
        change_type=ScriptType.P2WPKH,
        fee_rate=CHEAP_RATE,
        dust_threshold=0,
    )


def test_a_size_hint_and_an_explicit_legacy_type_are_billed_alike():
    hinted = select_largest_first(hinted_wallet(), request())
    typed = select_largest_first(
        typed_wallet(ScriptType.P2PKH),
        request(target_type=ScriptType.P2PKH, change_type=ScriptType.P2PKH),
    )

    assert isinstance(hinted, Selection)
    assert isinstance(typed, Selection)
    assert hinted.vsize == 226
    assert hinted.fee == 2_712
    assert typed.vsize == hinted.vsize
    assert typed.fee == hinted.fee
    assert typed.change == hinted.change


def test_the_witness_discount_reaches_the_fee():
    result = select_largest_first(
        typed_wallet(ScriptType.P2WPKH),
        request(target_type=ScriptType.P2WPKH, change_type=ScriptType.P2WPKH),
    )

    assert isinstance(result, Selection)
    assert result.vsize == 141
    assert result.fee == 1_692
    assert result.change == 200_000 - 100_000 - 1_692


def test_the_marker_and_flag_are_billed_once_for_the_transaction():
    wallet = [
        Utxo(
            txid="a" * 64,
            vout=0,
            value=70_000,
            confirmations=6,
            script_type=ScriptType.P2WPKH,
        ),
        Utxo(
            txid="b" * 64,
            vout=0,
            value=60_000,
            confirmations=6,
            script_type=ScriptType.P2PKH,
        ),
    ]

    result = select_largest_first(
        wallet,
        request(
            target_type=ScriptType.P2PKH,
            change_type=ScriptType.P2PKH,
            fee_rate=1_000,
        ),
    )

    priced_apart = (
        TX_OVERHEAD_VSIZE
        + ScriptType.P2WPKH.input_vsize
        + ScriptType.P2PKH.input_vsize
        + 2 * ScriptType.P2PKH.output_vsize
    )

    assert isinstance(result, Selection)
    assert len(result.inputs) == 2
    assert priced_apart == 294
    assert result.vsize == 295
    assert result.fee == 295


def test_rounding_once_does_not_charge_for_a_fraction_of_a_byte():
    wallet = [
        Utxo(
            txid=tag * 64,
            vout=0,
            value=40_000,
            confirmations=6,
            script_type=ScriptType.P2TR,
        )
        for tag in "abc"
    ]

    result = select_largest_first(
        wallet,
        request(
            target_type=ScriptType.P2TR,
            change_type=ScriptType.P2TR,
            fee_rate=1_000,
        ),
    )

    priced_apart = (
        TX_OVERHEAD_VSIZE
        + 3 * ScriptType.P2TR.input_vsize
        + 2 * ScriptType.P2TR.output_vsize
    )

    assert isinstance(result, Selection)
    assert len(result.inputs) == 3
    assert priced_apart == 270
    assert result.vsize == 269


def test_a_hinted_input_and_a_typed_target_share_one_transaction():
    result = select_largest_first(
        hinted_wallet(), request(target_type=ScriptType.P2WPKH, fee_rate=1_000)
    )

    assert isinstance(result, Selection)
    assert result.vsize == 223
    assert result.fee == 223


def test_a_consolidation_past_252_inputs_pays_for_the_longer_count():
    wallet = [
        Utxo(txid=f"{index:064x}", vout=0, value=1_000, confirmations=6)
        for index in range(CONSOLIDATION_INPUTS)
    ]
    asked = request(
        fee_rate=CHEAP_RATE,
        value=CONSOLIDATION_INPUTS * 1_000 - CONSOLIDATION_VSIZE,
        dust_threshold=0,
    )

    result = select_largest_first(wallet, asked)

    assert isinstance(result, Selection)
    assert len(result.inputs) == CONSOLIDATION_INPUTS
    assert not result.has_change
    assert result.vsize == CONSOLIDATION_VSIZE
    assert result.fee == CONSOLIDATION_VSIZE


def test_branch_and_bound_prices_a_changeless_match_by_weight():
    result = select_branch_and_bound(
        typed_wallet(ScriptType.P2WPKH, value=101_500),
        request(target_type=ScriptType.P2WPKH, change_type=ScriptType.P2WPKH),
    )

    assert isinstance(result, Selection)
    assert not result.has_change
    assert result.vsize == 110
    assert result.fee == 1_500
    assert result.fee >= estimate_fee(result.vsize, FEE_RATE)


@pytest.mark.parametrize("overshoot", [1, WITNESS_COST_OF_CHANGE])
def test_the_change_type_fixes_the_overshoot_a_match_may_have(overshoot):
    result = select_branch_and_bound(
        typed_wallet(ScriptType.P2WPKH, value=SEARCHED_EXACT_VALUE + overshoot),
        witness_request(),
    )

    assert isinstance(result, Selection)
    assert not result.has_change
    assert result.vsize == WITNESS_CHANGELESS_VSIZE
    assert result.fee == SEARCHED_EXACT_VALUE - 100_000 + overshoot
    assert result.fee >= estimate_fee(result.vsize, CHEAP_RATE)


def test_one_unit_past_that_tolerance_returns_witness_change_instead():
    value = SEARCHED_EXACT_VALUE + WITNESS_COST_OF_CHANGE + 1

    result = select_branch_and_bound(
        typed_wallet(ScriptType.P2WPKH, value=value), witness_request()
    )

    assert isinstance(result, Selection)
    assert result.has_change
    assert result.vsize == WITNESS_CHANGE_VSIZE
    assert result.fee == WITNESS_CHANGE_VSIZE
    assert result.change == value - 100_000 - WITNESS_CHANGE_VSIZE


def test_a_match_that_cannot_pay_for_the_marker_and_flag_is_not_one():
    wallet = typed_wallet(ScriptType.P2WPKH, value=SEARCHED_EXACT_VALUE)
    asked = witness_request()

    searched = select_branch_and_bound(wallet, asked)

    assert searched == select_largest_first(wallet, asked)
    assert isinstance(searched, SelectionFailure)
    assert searched.reason is FailureReason.INSUFFICIENT_AFTER_FEES
    assert searched.fee == WITNESS_CHANGELESS_VSIZE
    assert searched.available == SEARCHED_EXACT_VALUE
    assert searched.required == 100_000 + WITNESS_CHANGELESS_VSIZE
    assert searched.shortfall == 1
