"""Coin selection for UTXO chains."""

from utxo_select.models import (
    DEFAULT_INPUT_SCRIPT_SIZE,
    DEFAULT_OUTPUT_SCRIPT_SIZE,
    ChangePolicy,
    SelectionRequest,
    Target,
    Utxo,
)
from utxo_select.policy import (
    DEFAULT_CONSOLIDATION_FEE_RATE,
    DEFAULT_POLICY,
    InputPreference,
    SelectionPolicy,
)
from utxo_select.selection import (
    FailureReason,
    Selection,
    SelectionFailure,
    select_branch_and_bound,
    select_largest_first,
)
from utxo_select.sizes import (
    WITNESS_SCALE_FACTOR,
    ScriptType,
    estimate_fee,
    estimate_vsize,
    estimate_weight,
)
from utxo_select.waste import (
    DEFAULT_LONG_TERM_FEE_RATE,
    select_least_waste,
    selection_waste,
)

__all__ = [
    "DEFAULT_CONSOLIDATION_FEE_RATE",
    "DEFAULT_INPUT_SCRIPT_SIZE",
    "DEFAULT_LONG_TERM_FEE_RATE",
    "DEFAULT_OUTPUT_SCRIPT_SIZE",
    "DEFAULT_POLICY",
    "WITNESS_SCALE_FACTOR",
    "ChangePolicy",
    "FailureReason",
    "InputPreference",
    "ScriptType",
    "Selection",
    "SelectionFailure",
    "SelectionPolicy",
    "SelectionRequest",
    "Target",
    "Utxo",
    "__version__",
    "estimate_fee",
    "estimate_vsize",
    "estimate_weight",
    "select_branch_and_bound",
    "select_largest_first",
    "select_least_waste",
    "selection_waste",
]

__version__ = "0.1.0"
