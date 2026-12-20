"""Edges of the waste score, and of the choice it is used to make.

The score is three terms added up, and each of them can be driven to zero or
past it by a rate the caller picked: a long-term rate of zero bills a future
change spend nothing, a request paying nothing at all makes the input term the
mirror of the change term, and a forbidden change output turns the whole
remainder into the score. The cases here sit on those rates rather than near
them.

The other half is what the facade does with the score. ``select_least_waste``
runs both strategies, so everything the strategies take has to reach them
unchanged - the policy, the search budget, the size of the input the change
output will one day become - and a caller bug has to surface as the exception
it is rather than as a selection that merely wastes a lot.

Shapes reach the score the way they reach a fee: an input naming a script type
is billed the weight it occupies rather than a legacy size, and a change output
naming one fixes what spending it later will cost, so the size hint beside it
is never read.
"""

import pytest

from utxo_select import (
    DEFAULT_LONG_TERM_FEE_RATE,
    ChangePolicy,
    FailureReason,
    ScriptType,
    Selection,
    SelectionFailure,
    SelectionPolicy,
    SelectionRequest,
    Target,
    Utxo,
    select_largest_first,
    select_least_waste,
    waste,
)

FEE_RATE = 1_000

# A legacy input, a legacy change output, and the two transactions one input
# and one legacy target form with and without that change output.
INPUT_VSIZE = 148
CHANGE_OUTPUT_VSIZE = 34
CHANGELESS_VSIZE = 192
CHANGE_VSIZE = 226

# A legacy input costs this much to spend at 12 base units per virtual byte.
INPUT_FEE_WHEN_DEAR = 1_776


def utxo(value, *, tag="a", confirmations=6, script_type=None):
    return Utxo(
        txid=tag * 64,
        vout=0,
        value=value,
        confirmations=confirmations,
        script_type=script_type,
    )


def request(
    value=100_000,
    *,
    fee_rate=FEE_RATE,
    dust_threshold=546,
    change_policy=ChangePolicy.ALLOW_CHANGE,
    change_type=None,
):
    return SelectionRequest(
        targets=(Target(value=value),),
        fee_rate=fee_rate,
        dust_threshold=dust_threshold,
        change_policy=change_policy,
        change_script_type=change_type,
    )


def scoring(long_term_fee_rate, **kwargs):
    return SelectionPolicy(long_term_fee_rate=long_term_fee_rate, **kwargs)


def test_a_free_future_bills_the_change_output_only_once():
    asked = request(dust_threshold=0)
    result = select_largest_first([utxo(100_374)], asked)

    assert isinstance(result, Selection)
    assert result.change == 148
    # The input costs its 148 now against nothing later, and the change output
    # costs its 34 now against nothing to spend.
    assert waste(result, asked, scoring(0)) == INPUT_VSIZE + CHANGE_OUTPUT_VSIZE


def test_a_free_block_now_cancels_the_change_it_leaves_behind():
    asked = request(fee_rate=0)
    result = select_largest_first([utxo(200_000)], asked)

    assert isinstance(result, Selection)
    assert result.fee == 0
    assert result.change == 100_000
    # The input was moved 148 below what it would have cost later, and the
    # change output costs nothing now and exactly that 148 to spend.
    assert waste(result, asked, scoring(FEE_RATE)) == 0


def test_the_change_spend_size_is_what_the_future_input_is_billed_as():
    asked = request(dust_threshold=0)
    result = select_largest_first([utxo(100_374)], asked)
    policy = scoring(FEE_RATE)

    assert isinstance(result, Selection)
    assert waste(result, asked, policy) == CHANGE_OUTPUT_VSIZE + INPUT_VSIZE
    # 41 vbytes of input overhead and a one-byte unlocking script.
    assert (
        waste(result, asked, policy, change_spend_script_size=1)
        == CHANGE_OUTPUT_VSIZE + 42
    )


def test_a_named_change_type_ignores_the_spend_size_hint():
    asked = request(dust_threshold=0, change_type=ScriptType.P2WPKH)
    result = select_largest_first([utxo(200_000)], asked)
    policy = scoring(FEE_RATE)

    assert isinstance(result, Selection)
    assert result.vsize == 223
    assert result.change == 200_000 - 100_000 - 223
    # 31 vbytes for the witness change output now and 68 to spend it later,
    # whatever size a caller offers beside the type.
    assert waste(result, asked, policy) == 31 + 68
    assert waste(result, asked, policy, change_spend_script_size=1) == 99
    assert waste(result, asked, policy, change_spend_script_size=500) == 99


def test_an_input_named_by_type_is_billed_the_weight_it_occupies():
    asked = request()
    witness = select_largest_first(
        [utxo(200_000, script_type=ScriptType.P2WPKH)], asked
    )
    hinted = select_largest_first([utxo(200_000)], asked)
    policy = scoring(500)

    assert isinstance(witness, Selection)
    assert isinstance(hinted, Selection)
    assert witness.vsize == 147
    assert hinted.vsize == CHANGE_VSIZE
    # 68 vbytes for the witness input against the 148 of a legacy one, each
    # billed at 1000 now and at 500 later; the change output is legacy in both.
    assert waste(witness, asked, policy) == 34 + CHANGE_OUTPUT_VSIZE + 74
    assert waste(hinted, asked, policy) == 74 + CHANGE_OUTPUT_VSIZE + 74


def test_forbid_change_wastes_every_unit_above_its_own_size():
    asked = request(change_policy=ChangePolicy.FORBID_CHANGE)
    result = select_largest_first(
        [utxo(60_000, tag="a"), utxo(60_000, tag="b")], asked
    )

    assert isinstance(result, Selection)
    assert not result.has_change
    assert result.vsize == 340
    assert result.fee == 20_000
    # Two inputs at 148 against 74 each, and then everything the fee carries
    # above what the transaction's own size asked for.
    assert waste(result, asked, scoring(500)) == 2 * 74 + (20_000 - 340)


@pytest.mark.parametrize("size", [True, 1.0, "107", None])
def test_the_score_refuses_a_change_spend_size_that_is_not_a_plain_int(size):
    asked = request()
    result = select_largest_first([utxo(200_000)], asked)

    with pytest.raises(TypeError):
        waste(result, asked, change_spend_script_size=size)


def test_the_facade_carries_the_search_budget_to_the_strategy():
    pool = [utxo(100_374)]
    asked = request(dust_threshold=0)
    policy = scoring(12_000)

    searched = select_least_waste(pool, asked, policy=policy)
    budgetless = select_least_waste(pool, asked, policy=policy, max_tries=0)

    assert isinstance(searched, Selection)
    assert not searched.has_change
    assert searched.fee == 374

    assert isinstance(budgetless, Selection)
    assert budgetless == select_largest_first(pool, asked, policy=policy)
    assert budgetless.change == 148


def test_the_facade_carries_the_policy_to_both_strategies():
    deep = utxo(200_000, tag="a")
    shallow = utxo(500_000, tag="b", confirmations=0)
    asked = request()
    policy = scoring(FEE_RATE, min_confirmations=1)

    chosen = select_least_waste([deep, shallow], asked, policy=policy)

    assert isinstance(chosen, Selection)
    assert chosen.inputs == (deep,)
    assert chosen.change == 200_000 - 100_000 - CHANGE_VSIZE


def test_the_facade_scores_against_the_default_long_term_rate():
    pool = [utxo(100_374)]
    asked = request(dust_threshold=0)

    chosen = select_least_waste(pool, asked)

    assert chosen == select_least_waste(
        pool, asked, policy=scoring(DEFAULT_LONG_TERM_FEE_RATE)
    )
    assert isinstance(chosen, Selection)
    # At ten base units per vbyte the change output would cost 1_480 to spend
    # later, against the 182 handed to the miner instead.
    assert not chosen.has_change


def test_require_change_cannot_be_scored_out_of_its_change():
    pool = [utxo(100_300, tag="a"), utxo(50_000, tag="b")]
    asked = request(change_policy=ChangePolicy.REQUIRE_CHANGE)
    policy = scoring(12_000)

    chosen = select_least_waste(pool, asked, policy=policy)

    assert isinstance(chosen, Selection)
    assert chosen == select_largest_first(pool, asked, policy=policy)
    assert chosen.change == 49_926
    # The change is kept at a rate that would otherwise have dropped it, and
    # the score says so: two cheap inputs now, a dear change spend later.
    assert waste(chosen, asked, policy) == 2 * (
        INPUT_VSIZE - INPUT_FEE_WHEN_DEAR
    ) + CHANGE_OUTPUT_VSIZE + INPUT_FEE_WHEN_DEAR


def test_a_wallet_that_only_needs_to_wait_is_told_so_by_the_facade():
    pool = [utxo(50_000, tag="a"), utxo(100_000, tag="b", confirmations=0)]
    asked = request(120_000)
    policy = scoring(FEE_RATE, min_confirmations=1)

    chosen = select_least_waste(pool, asked, policy=policy)

    assert isinstance(chosen, SelectionFailure)
    assert chosen == select_largest_first(pool, asked, policy=policy)
    assert chosen.reason is FailureReason.INSUFFICIENT_CONFIRMATIONS
    assert chosen.withheld_value == 100_000
    assert chosen.fee == CHANGELESS_VSIZE
    assert chosen.shortfall == 120_000 + CHANGELESS_VSIZE - 50_000


def test_a_caller_bug_is_raised_rather_than_scored():
    spent = utxo(200_000)

    with pytest.raises(ValueError):
        select_least_waste([spent, spent], request())
    with pytest.raises(TypeError):
        select_least_waste([spent, 200_000], request())
    with pytest.raises(TypeError):
        select_least_waste([spent], request(), max_tries=1.0)
