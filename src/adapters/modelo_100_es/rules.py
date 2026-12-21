"""Reconciliation rules and effective-rate definitions, expressed over alias names (year-aware)."""
from __future__ import annotations

from src.adapters.base import RateSpec, ReconcileRule

# each alias catalogue lists the rules that hold for its filings under `reconcile:`
RULES = [
    ReconcileRule(
        name="savings_base_composition",
        kind="sum_equals",
        lhs=("base_ahorro",),
        rhs=("cd_interest", "bond_income", "tbill_income", "equities_gain", "futures_result"),
        description="Savings base = deposits/CDs + bonds + T-bills + equity gains + futures result "
        "(simplified; real forms apply loss-offset rules)",
    ),
    ReconcileRule(
        name="general_base_matches_net_work_income",
        kind="sum_equals",
        lhs=("base_general",),
        rhs=("work_net_income_reduced",),
        description="General base = reduced net work income (simplified for the synthetic model)",
    ),
    ReconcileRule(
        name="net_tax_not_above_gross_tax",
        kind="lte",
        lhs=("cuota_liquida",),
        rhs=("cuota_integra",),
        description="Cuota líquida must not exceed cuota íntegra",
    ),
    ReconcileRule(
        name="net_tax_not_above_gross_tax_state",
        kind="lte",
        lhs=("cuota_liquida_estatal",),
        rhs=("cuota_integra_estatal",),
        description="State cuota líquida must not exceed state cuota íntegra",
    ),
    ReconcileRule(
        name="net_tax_not_above_gross_tax_regional",
        kind="lte",
        lhs=("cuota_liquida_autonomica",),
        rhs=("cuota_integra_autonomica",),
        description="Regional cuota líquida must not exceed regional cuota íntegra",
    ),
    ReconcileRule(
        name="result_equals_net_tax_minus_withholdings",
        kind="sum_equals",
        lhs=("cuota_diferencial",),
        rhs=("cuota_liquida", "withholdings_total"),
        rhs_sign=(1, -1),
        description="Cuota diferencial = cuota líquida − retenciones",
    ),
]

# The form leaves the net box empty when gains and losses net to a loss: {net alias: (gains, losses)}
NET_LOSS_FALLBACKS = {"capital_gains_savings": ("savings_gains_sum", "savings_losses_sum")}
# some forms declare that loss in a box of its own, as a positive amount: {net alias: {year: box}}
NET_LOSS_BOXES = {"capital_gains_savings": {2015: "371", 2016: "385"}}

RATES = [
    RateSpec(
        name="effective_rate_on_taxable_base",
        numerator=("cuota_liquida",),
        denominator=("base_general", "base_ahorro"),
        description="Cuota líquida / (base general + base del ahorro)",
    ),
    RateSpec(
        name="withholding_rate_on_gross_work_income",
        numerator=("salary_withholding",),
        denominator=("work_income_gross",),
        description="Retenciones del trabajo / ingresos íntegros del trabajo",
    ),
]
