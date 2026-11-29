"""The waste metric, and picking between two selections by it.

Waste is where the two strategies stop being alternatives and become a choice:
they pay the same targets at the same rate, and what separates them is a change
output that will be spent at some other rate later. The cases here are written
in legacy shapes at one base unit per virtual byte, so every figure below can
be read as a size - an input is 148, a change output 34, a changeless
transaction 192 and one with change 226.

The long-term rate is passed explicitly rather than left at its default, since
it is the whole of the disagreement: the same wallet and the same request pick
the changeless spend when inputs are expected to turn dear and the change when
spending it later is expected to be free.
"""

import pytest

from utxo_select import (
    DEFAULT_LONG_TERM_FEE_RATE,
    ChangePolicy,
    FailureReason,
    Selection,
    SelectionFailure,
    SelectionRequest,
    Target,
    Utxo,
    select_branch_and_bound,
    select_largest_first,
    select_least_waste,
    selection_waste,
)

FEE_RATE = 1_000

# One legacy input and one legacy target is 10 + 148 + 34 vbytes, and 226 with
# a legacy change output beside the target.
CHANGELESS_VSIZE = 192
CHANGE_VSIZE = 226

# A legacy input, and a legacy change output.
INPUT_VSIZE = 148
CHANGE_OUTPUT_VSIZE = 34

# The change output's own fee plus the fee of spending it later, at one base
# unit per virtual byte.
COST_OF_CHANGE = CHANGE_OUTPUT_VSIZE + INPUT_VSIZE

WALLETS = (
    (100_374,),
    (200_000,),
    (60_000, 60_000),
    (100_192, 50_000),
    (99_000,),
)
LONG_TERM_RATES = (0, 500, FEE_RATE, 12_000, DEFAULT_LONG_TERM_FEE_RATE)


def utxo(value, *, tag="a"):
    return Utxo(txid=tag * 64, vout=0, value=value, confirmations=6)


def request(
    value=100_000,
    *,
    fee_rate=FEE_RATE,
    dust_threshold=546,
    change_policy=ChangePolicy.ALLOW_CHANGE,
):
    return SelectionRequest(
        targets=(Target(value=value),),
        fee_rate=fee_rate,
        dust_threshold=dust_threshold,
        change_policy=change_policy,
    )


def test_the_long_term_rate_is_quoted_like_any_other_fee_rate():
    assert DEFAULT_LONG_TERM_FEE_RATE == 10_000


def test_an_exact_match_wastes_nothing():
    asked = request()
    result = select_largest_first([utxo(100_192)], asked)

    assert isinstance(result, Selection)
    assert not result.has_change
    assert result.fee == CHANGELESS_VSIZE
    assert selection_waste(result, asked, long_term_fee_rate=FEE_RATE) == 0


def test_a_remainder_given_to_the_miner_is_what_a_changeless_spend_wastes():
    asked = request(dust_threshold=0)
    result = select_branch_and_bound([utxo(100_374)], asked)

    assert isinstance(result, Selection)
    assert not result.has_change
    assert result.fee == 374
    assert (
        selection_waste(result, asked, long_term_fee_rate=FEE_RATE)
        == COST_OF_CHANGE
    )


def test_a_change_output_is_wasted_twice_over():
    asked = request(dust_threshold=0)
    result = select_largest_first([utxo(100_374)], asked)

    assert isinstance(result, Selection)
    assert result.change == 148
    assert result.fee == CHANGE_VSIZE
    assert (
        selection_waste(result, asked, long_term_fee_rate=FEE_RATE)
        == COST_OF_CHANGE
    )


def test_every_input_is_billed_against_the_long_term_rate():
    asked = request()
    result = select_largest_first(
        [utxo(60_000, tag="a"), utxo(60_000, tag="b")], asked
    )

    assert isinstance(result, Selection)
    assert len(result.inputs) == 2
    assert result.has_change
    # Two inputs at 148 against 74 each, the change output's 34 now and 74 to
    # spend it at half the rate later.
    assert selection_waste(result, asked, long_term_fee_rate=500) == 256


def test_spending_while_fees_are_low_wastes_less_than_it_saves():
    asked = request(dust_threshold=0)
    result = select_branch_and_bound([utxo(100_374)], asked)

    waste = selection_waste(result, asked, long_term_fee_rate=12_000)

    assert waste < 0
    assert waste == INPUT_VSIZE - 1_776 + COST_OF_CHANGE


def test_forbid_change_wastes_the_whole_remainder():
    asked = request(change_policy=ChangePolicy.FORBID_CHANGE)
    result = select_largest_first([utxo(200_000)], asked)

    assert isinstance(result, Selection)
    assert result.fee == 100_000
    assert (
        selection_waste(result, asked, long_term_fee_rate=FEE_RATE)
        == 100_000 - CHANGELESS_VSIZE
    )


def test_change_is_kept_when_spending_it_later_is_free():
    wallet = [utxo(100_374)]
    asked = request(dust_threshold=0)

    chosen = select_least_waste(wallet, asked, long_term_fee_rate=0)

    assert isinstance(chosen, Selection)
    assert chosen == select_largest_first(wallet, asked)
    assert chosen.change == 148


def test_change_is_dropped_when_spending_it_later_would_be_dear():
    wallet = [utxo(100_374)]
    asked = request(dust_threshold=0)

    chosen = select_least_waste(wallet, asked, long_term_fee_rate=12_000)

    assert isinstance(chosen, Selection)
    assert chosen == select_branch_and_bound(wallet, asked)
    assert not chosen.has_change
    assert chosen.fee == 374


def test_a_tie_goes_to_the_changeless_spend():
    wallet = [utxo(100_374)]
    asked = request(dust_threshold=0)

    chosen = select_least_waste(wallet, asked, long_term_fee_rate=FEE_RATE)
    baseline = select_largest_first(wallet, asked)

    assert isinstance(chosen, Selection)
    assert selection_waste(
        chosen, asked, long_term_fee_rate=FEE_RATE
    ) == selection_waste(baseline, asked, long_term_fee_rate=FEE_RATE)
    assert not chosen.has_change


def test_a_wallet_that_cannot_pay_gets_the_baseline_explanation():
    wallet = [utxo(99_000)]

    chosen = select_least_waste(wallet, request())

    assert isinstance(chosen, SelectionFailure)
    assert chosen == select_largest_first(wallet, request())
    assert chosen.reason is FailureReason.INSUFFICIENT_FUNDS


def test_the_candidates_may_arrive_as_an_iterator():
    result = select_least_waste(iter([utxo(200_000)]), request())

    assert isinstance(result, Selection)


@pytest.mark.parametrize("values", WALLETS)
@pytest.mark.parametrize("long_term", LONG_TERM_RATES)
def test_neither_strategy_beats_the_selection_that_was_picked(
    values, long_term
):
    wallet = [
        utxo(value, tag=tag) for tag, value in zip("abcdef", values)
    ]
    asked = request(dust_threshold=0)

    chosen = select_least_waste(wallet, asked, long_term_fee_rate=long_term)
    if not isinstance(chosen, Selection):
        assert chosen == select_largest_first(wallet, asked)
        return

    picked = selection_waste(chosen, asked, long_term_fee_rate=long_term)
    for strategy in (select_largest_first, select_branch_and_bound):
        other = strategy(wallet, asked)
        if isinstance(other, Selection):
            assert picked <= selection_waste(
                other, asked, long_term_fee_rate=long_term
            )


@pytest.mark.parametrize(
    "kwargs",
    [{"long_term_fee_rate": -1}, {"change_spend_script_size": 0}],
)
def test_waste_refuses_a_rate_or_a_size_out_of_range(kwargs):
    asked = request()
    result = select_largest_first([utxo(200_000)], asked)

    with pytest.raises(ValueError):
        selection_waste(result, asked, **kwargs)


@pytest.mark.parametrize("rate", [True, 1.0, "1000", None])
def test_waste_refuses_a_rate_that_is_not_a_plain_int(rate):
    asked = request()
    result = select_largest_first([utxo(200_000)], asked)

    with pytest.raises(TypeError):
        selection_waste(result, asked, long_term_fee_rate=rate)


def test_the_facade_refuses_a_long_term_rate_out_of_range():
    with pytest.raises(ValueError):
        select_least_waste(
            [utxo(200_000)], request(), long_term_fee_rate=-1
        )


@pytest.mark.parametrize("rate", [True, 1.0, None])
def test_the_facade_refuses_a_long_term_rate_that_is_not_a_plain_int(rate):
    with pytest.raises(TypeError):
        select_least_waste(
            [utxo(200_000)], request(), long_term_fee_rate=rate
        )
