"""The waste score, and picking between two selections by it.

Waste is where the two strategies stop being alternatives and become a choice:
they pay the same targets at the same rate, and what separates them is a change
output that will be spent at some other rate later. Most cases here are written
in legacy shapes at one base unit per virtual byte, so every figure can be read
as a size - an input is 148, a change output 34, a changeless transaction 192
and one with change 226.

The long-term rate is carried by the policy and passed explicitly rather than
left at its default, since it is the whole of the disagreement: the same wallet
and the same request pick the changeless spend when inputs are expected to turn
dear and the change when spending it later is expected to be free.

The last group checks the three selections the README argues over, at the rate
it argues them at: the score has to order them the way the prose does, and the
consolidating sweep has to win below the long-term rate and nowhere else.
"""

import pytest

from utxo_select import (
    DEFAULT_LONG_TERM_FEE_RATE,
    ChangePolicy,
    FailureReason,
    InputPreference,
    Selection,
    SelectionFailure,
    SelectionPolicy,
    SelectionRequest,
    Target,
    Utxo,
    select_branch_and_bound,
    select_largest_first,
    select_least_waste,
    waste,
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

# The wallet and the rate the README's three selections are argued on.
README_WALLET = (200_000, 102_400, 45_000, 12_000, 900)
README_FEE_RATE = 12_000


def utxo(value, *, tag="a"):
    return Utxo(txid=tag * 64, vout=0, value=value, confirmations=6)


def wallet(values):
    return [utxo(value, tag=tag) for tag, value in zip("abcdef", values)]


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


def scoring(long_term_fee_rate, **kwargs):
    return SelectionPolicy(long_term_fee_rate=long_term_fee_rate, **kwargs)


def readme_selections(fee_rate):
    """The baseline, the search and the sweep, on the README's wallet."""
    pool = wallet(README_WALLET)
    asked = request(fee_rate=fee_rate)
    sweeping = SelectionPolicy(input_preference=InputPreference.MORE_INPUTS)
    return (
        asked,
        select_largest_first(pool, asked),
        select_branch_and_bound(pool, asked),
        select_largest_first(pool, asked, policy=sweeping),
    )


def test_the_long_term_rate_is_quoted_like_any_other_fee_rate():
    assert DEFAULT_LONG_TERM_FEE_RATE == 10_000
    assert SelectionPolicy().long_term_fee_rate == DEFAULT_LONG_TERM_FEE_RATE
    assert SelectionPolicy(long_term_fee_rate=0).long_term_fee_rate == 0


@pytest.mark.parametrize("rate", [-1])
def test_a_policy_refuses_a_long_term_rate_out_of_range(rate):
    with pytest.raises(ValueError):
        SelectionPolicy(long_term_fee_rate=rate)


@pytest.mark.parametrize("rate", [True, 1.0, "10000", None])
def test_a_policy_refuses_a_long_term_rate_that_is_not_a_plain_int(rate):
    with pytest.raises(TypeError):
        SelectionPolicy(long_term_fee_rate=rate)


def test_an_exact_match_wastes_nothing():
    asked = request()
    result = select_largest_first([utxo(100_192)], asked)

    assert isinstance(result, Selection)
    assert not result.has_change
    assert result.fee == CHANGELESS_VSIZE
    assert waste(result, asked, scoring(FEE_RATE)) == 0


def test_a_remainder_given_to_the_miner_is_what_a_changeless_spend_wastes():
    asked = request(dust_threshold=0)
    result = select_branch_and_bound([utxo(100_374)], asked)

    assert isinstance(result, Selection)
    assert not result.has_change
    assert result.fee == 374
    assert waste(result, asked, scoring(FEE_RATE)) == COST_OF_CHANGE


def test_a_change_output_is_wasted_twice_over():
    asked = request(dust_threshold=0)
    result = select_largest_first([utxo(100_374)], asked)

    assert isinstance(result, Selection)
    assert result.change == 148
    assert result.fee == CHANGE_VSIZE
    assert waste(result, asked, scoring(FEE_RATE)) == COST_OF_CHANGE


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
    assert waste(result, asked, scoring(500)) == 256


def test_spending_while_fees_are_low_wastes_less_than_it_saves():
    asked = request(dust_threshold=0)
    result = select_branch_and_bound([utxo(100_374)], asked)

    scored = waste(result, asked, scoring(12_000))

    assert scored < 0
    assert scored == INPUT_VSIZE - 1_776 + COST_OF_CHANGE


def test_forbid_change_wastes_the_whole_remainder():
    asked = request(change_policy=ChangePolicy.FORBID_CHANGE)
    result = select_largest_first([utxo(200_000)], asked)

    assert isinstance(result, Selection)
    assert result.fee == 100_000
    assert (
        waste(result, asked, scoring(FEE_RATE)) == 100_000 - CHANGELESS_VSIZE
    )


def test_the_score_defaults_to_the_default_policys_rate():
    asked = request(dust_threshold=0)
    result = select_largest_first([utxo(100_374)], asked)

    assert waste(result, asked) == waste(
        result, asked, scoring(DEFAULT_LONG_TERM_FEE_RATE)
    )


def test_change_is_kept_when_spending_it_later_is_free():
    pool = [utxo(100_374)]
    asked = request(dust_threshold=0)

    chosen = select_least_waste(pool, asked, policy=scoring(0))

    assert isinstance(chosen, Selection)
    assert chosen == select_largest_first(pool, asked)
    assert chosen.change == 148


def test_change_is_dropped_when_spending_it_later_would_be_dear():
    pool = [utxo(100_374)]
    asked = request(dust_threshold=0)

    chosen = select_least_waste(pool, asked, policy=scoring(12_000))

    assert isinstance(chosen, Selection)
    assert chosen == select_branch_and_bound(pool, asked)
    assert not chosen.has_change
    assert chosen.fee == 374


def test_a_tie_goes_to_the_changeless_spend():
    pool = [utxo(100_374)]
    asked = request(dust_threshold=0)
    policy = scoring(FEE_RATE)

    chosen = select_least_waste(pool, asked, policy=policy)
    baseline = select_largest_first(pool, asked)

    assert isinstance(chosen, Selection)
    assert waste(chosen, asked, policy) == waste(baseline, asked, policy)
    assert not chosen.has_change


def test_a_wallet_that_cannot_pay_gets_the_baseline_explanation():
    pool = [utxo(99_000)]

    chosen = select_least_waste(pool, request())

    assert isinstance(chosen, SelectionFailure)
    assert chosen == select_largest_first(pool, request())
    assert chosen.reason is FailureReason.INSUFFICIENT_FUNDS


def test_the_candidates_may_arrive_as_an_iterator():
    result = select_least_waste(iter([utxo(200_000)]), request())

    assert isinstance(result, Selection)


@pytest.mark.parametrize("values", WALLETS)
@pytest.mark.parametrize("long_term", LONG_TERM_RATES)
def test_neither_strategy_beats_the_selection_that_was_picked(
    values, long_term
):
    pool = wallet(values)
    asked = request(dust_threshold=0)
    policy = scoring(long_term)

    chosen = select_least_waste(pool, asked, policy=policy)
    if not isinstance(chosen, Selection):
        assert chosen == select_largest_first(pool, asked, policy=policy)
        return

    picked = waste(chosen, asked, policy)
    for strategy in (select_largest_first, select_branch_and_bound):
        other = strategy(pool, asked, policy=policy)
        if isinstance(other, Selection):
            assert picked <= waste(other, asked, policy)


@pytest.mark.parametrize("size", [0, -1])
def test_the_score_refuses_a_change_spend_size_out_of_range(size):
    asked = request()
    result = select_largest_first([utxo(200_000)], asked)

    with pytest.raises(ValueError):
        waste(result, asked, change_spend_script_size=size)


def test_the_facade_refuses_a_change_spend_size_out_of_range():
    with pytest.raises(ValueError):
        select_least_waste(
            [utxo(200_000)], request(), change_spend_script_size=0
        )


def test_the_three_selections_of_the_readme_are_what_it_says():
    _, baseline, searched, swept = readme_selections(README_FEE_RATE)

    assert [spent.value for spent in baseline.inputs] == [200_000]
    assert (baseline.vsize, baseline.fee, baseline.change) == (
        226,
        2_712,
        97_288,
    )

    assert [spent.value for spent in searched.inputs] == [102_400]
    assert (searched.vsize, searched.fee, searched.change) == (192, 2_400, 0)

    assert sorted(spent.value for spent in swept.inputs) == [
        12_000,
        45_000,
        102_400,
    ]
    assert (swept.vsize, swept.fee, swept.change) == (522, 6_264, 53_136)


def test_the_three_selections_rank_by_waste_as_argued():
    asked, baseline, searched, swept = readme_selections(README_FEE_RATE)
    policy = scoring(DEFAULT_LONG_TERM_FEE_RATE)

    # 296 for an input moved at 12 when 10 was expected, and then the 96 given
    # to the miner, or the change output's 408 now and 1_480 to spend it later.
    assert waste(searched, asked, policy) == 392
    assert waste(baseline, asked, policy) == 2_184
    assert waste(swept, asked, policy) == 2_776


@pytest.mark.parametrize(
    "fee_rate, cheaper_than_the_baseline",
    [(2_000, True), (DEFAULT_LONG_TERM_FEE_RATE, False), (12_000, False)],
)
def test_consolidation_wins_only_below_the_long_term_rate(
    fee_rate, cheaper_than_the_baseline
):
    asked, baseline, _, swept = readme_selections(fee_rate)
    policy = scoring(DEFAULT_LONG_TERM_FEE_RATE)

    swept_waste = waste(swept, asked, policy)
    baseline_waste = waste(baseline, asked, policy)

    assert (swept_waste < baseline_waste) is cheaper_than_the_baseline
    if fee_rate == DEFAULT_LONG_TERM_FEE_RATE:
        # At the rate it is measured against, an extra input costs nothing.
        assert swept_waste == baseline_waste


def test_consolidation_below_the_long_term_rate_scores_what_the_readme_says():
    asked, baseline, _, swept = readme_selections(2_000)
    policy = scoring(DEFAULT_LONG_TERM_FEE_RATE)

    assert sorted(spent.value for spent in swept.inputs) == [
        900,
        12_000,
        45_000,
        102_400,
    ]
    assert swept.fee == 1_340
    assert waste(swept, asked, policy) == -3_188
    assert waste(baseline, asked, policy) == 364
