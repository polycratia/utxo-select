"""What a selection costs once the change it creates is counted too.

A fee is what a transaction pays now, and it is not what a selection costs. A
change output is also a future input, and an input spent today is an input that
will not have to be spent later at whatever rate holds then. Two selections
paying the same targets at the same rate can differ in both, and the receipt
does not say which one leaves the wallet better off.

The waste score puts a number on that difference, measured against the policy's
:attr:`~utxo_select.policy.SelectionPolicy.long_term_fee_rate`: the rate a
caller expects to pay on an ordinary day rather than the one in front of them.
Every input is charged what it costs now less what it would have cost at the
long-term rate, so spending while fees are low is worth something and spending
while they are high costs something. A selection that returns change adds the
change output's fee now and the fee of spending it later; a changeless one adds
the remainder it handed to the miner instead.

Waste can come out negative, and that is not an error: it is a selection that
used a cheap block to move outputs which would have cost more to move later.
The figure only orders selections against each other - on its own it is not an
amount anybody pays - and :func:`select_least_waste` is what the ordering is
for.
"""

from __future__ import annotations

from collections.abc import Iterable

from utxo_select._validate import _check_int
from utxo_select.models import (
    DEFAULT_INPUT_SCRIPT_SIZE,
    SelectionRequest,
    Utxo,
)
from utxo_select.policy import DEFAULT_POLICY, SelectionPolicy
from utxo_select.selection import (
    _DEFAULT_MAX_TRIES,
    Selection,
    SelectionFailure,
    select_branch_and_bound,
    select_largest_first,
)
from utxo_select.sizes import (
    estimate_fee,
    input_weight,
    output_weight,
    weight_to_vsize,
)

__all__ = [
    "select_least_waste",
    "waste",
]


def waste(
    selection: Selection,
    request: SelectionRequest,
    policy: SelectionPolicy = DEFAULT_POLICY,
    *,
    change_spend_script_size: int = DEFAULT_INPUT_SCRIPT_SIZE,
) -> int:
    """What this selection costs beyond the size it pays for.

    Three terms are added up, against the policy's ``long_term_fee_rate``.
    Every input is billed the difference between its fee at the request's rate
    and its fee at the long-term rate, which is negative while fees are low. A
    selection that returns change is billed the change output's fee at the
    request's rate, because creating it is what the transaction pays for now,
    plus the fee of spending it at the long-term rate, because that is when it
    will be spent; the future input is priced by ``change_script_type`` when
    the request names one and by ``change_spend_script_size`` when it does not.
    A selection without change is billed the remainder it gave to the fee
    instead - what it paid above what its own size required.

    The result compares selections paying the same request and means nothing on
    its own. It may be negative.
    """
    _check_int(change_spend_script_size, "change_spend_script_size", minimum=1)
    long_term_fee_rate = policy.long_term_fee_rate

    total = 0
    for utxo in selection.inputs:
        vsize = weight_to_vsize(
            input_weight(utxo.script_type, utxo.script_size)
        )
        total += estimate_fee(vsize, request.fee_rate) - estimate_fee(
            vsize, long_term_fee_rate
        )

    if selection.has_change:
        change_vsize = weight_to_vsize(
            output_weight(
                request.change_script_type, request.change_script_size
            )
        )
        change_spend_vsize = weight_to_vsize(
            input_weight(request.change_script_type, change_spend_script_size)
        )
        total += estimate_fee(change_vsize, request.fee_rate)
        total += estimate_fee(change_spend_vsize, long_term_fee_rate)
    else:
        total += selection.fee - estimate_fee(
            selection.vsize, request.fee_rate
        )

    return total


def select_least_waste(
    utxos: Iterable[Utxo],
    request: SelectionRequest,
    *,
    policy: SelectionPolicy = DEFAULT_POLICY,
    max_tries: int = _DEFAULT_MAX_TRIES,
    change_spend_script_size: int = DEFAULT_INPUT_SCRIPT_SIZE,
) -> Selection | SelectionFailure:
    """Return whichever of the two strategies wastes less.

    Branch-and-bound and largest-first are both run on the same candidates
    under the same policy, and the selection with the lower waste is the one
    returned. A tie goes to the changeless spend: the two cost the same then,
    and one of them leaves nothing behind to spend again.

    Which one wins is a question about the policy's long-term rate rather than
    about the strategies. When spending a change output later is expected to be
    dear, handing a small remainder to the miner is the better trade; when it
    is expected to be cheap, returning the change is.

    Branch-and-bound falls back to the baseline when it finds no changeless
    match, so the two either both pay or both fail. When they fail, the
    baseline's explanation is what comes back.
    """
    candidates = tuple(utxos)
    searched = select_branch_and_bound(
        candidates,
        request,
        policy=policy,
        max_tries=max_tries,
        change_spend_script_size=change_spend_script_size,
    )
    baseline = select_largest_first(candidates, request, policy=policy)

    selections = [
        result
        for result in (searched, baseline)
        if isinstance(result, Selection)
    ]
    if not selections:
        return baseline

    def cost(selection: Selection) -> tuple[int, bool, int]:
        return (
            waste(
                selection,
                request,
                policy,
                change_spend_script_size=change_spend_script_size,
            ),
            selection.has_change,
            len(selection.inputs),
        )

    return min(selections, key=cost)
