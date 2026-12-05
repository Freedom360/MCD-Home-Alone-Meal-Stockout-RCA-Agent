"""Offline data-quality gates for the synthetic dataset (PRD FR-1). Must pass before upload."""

from __future__ import annotations

from datetime import timedelta

import pandas as pd
import pytest

from src.generate_data import (
    COLUMNS,
    NUM_DAYS,
    OUTPUT_PATH,
    PLANTED,
    REGIONS,
    SKUS,
    START_DATE,
    generate_dataset,
    region_sku_metrics,
)

# Classification thresholds from PRD §5. Governed SQL is the source of truth; these tests only
# check that the data *plants* conditions on the correct side of each threshold.
DEMAND_LIFT_PCT = 25
DELAY_DAYS = 3

KEY = ["date", "dc_region", "sku_id"]
INT_COLUMNS = [
    "forecast_units", "actual_demand_units", "on_hand_inventory", "units_received",
    "safety_stock_units", "supplier_lead_time_days", "expected_lead_time_days",
]


@pytest.fixture(scope="module")
def df() -> pd.DataFrame:
    """The dataset as generated in memory."""
    return generate_dataset()


@pytest.fixture(scope="module")
def metrics(df: pd.DataFrame) -> pd.DataFrame:
    """Region × SKU aggregates indexed by (dc_region, sku_id)."""
    return region_sku_metrics(df).set_index(["dc_region", "sku_id"])


# --- Schema & integrity ---------------------------------------------------------------

def test_schema(df: pd.DataFrame) -> None:
    """Columns match the PRD §4.2 schema, in order, with integer quantities."""
    assert list(df.columns) == COLUMNS
    for col in INT_COLUMNS:
        assert pd.api.types.is_integer_dtype(df[col]), col


def test_row_count(df: pd.DataFrame) -> None:
    """10 SKUs × 4 regions × 30 days = 1,200 rows."""
    assert len(df) == len(SKUS) * len(REGIONS) * NUM_DAYS == 1200


def test_no_null_keys(df: pd.DataFrame) -> None:
    """Key and descriptive columns are never null."""
    assert df[KEY + ["sku_name", "category", "promo_campaign"]].notna().all().all()


def test_unique_keys(df: pd.DataFrame) -> None:
    """One row per date × region × SKU."""
    assert not df.duplicated(KEY).any()


def test_non_negative_quantities(df: pd.DataFrame) -> None:
    """No negative units, inventory or lead times; forecasts are positive (no divide-by-zero)."""
    assert (df[INT_COLUMNS] >= 0).all().all()
    assert (df["forecast_units"] > 0).all()


def test_allowed_values(df: pd.DataFrame) -> None:
    """Regions, categories and campaign come from the closed sets in the PRD."""
    assert set(df["dc_region"]) == set(REGIONS)
    assert set(df["category"]) == {sku.category for sku in SKUS}
    assert set(df["promo_campaign"]) == {"Home_Alone_Meal_2026"}


def test_no_date_gaps(df: pd.DataFrame) -> None:
    """Each region × SKU has all 30 consecutive days (the 7-day rolling window relies on it)."""
    expected = {START_DATE + timedelta(days=i) for i in range(NUM_DAYS)}
    for (_, _), group in df.groupby(["dc_region", "sku_id"]):
        assert set(group["date"]) == expected


def test_lead_time_never_early(df: pd.DataFrame) -> None:
    """Suppliers can be late but never earlier than the contracted SLA."""
    assert (df["supplier_lead_time_days"] >= df["expected_lead_time_days"]).all()


# --- Causal correctness ---------------------------------------------------------------

def test_inventory_ledger_consistent(df: pd.DataFrame) -> None:
    """on_hand[t+1] == on_hand[t] - min(demand[t], on_hand[t]) + received[t] on every row."""
    for (_, _), g in df.sort_values("date").groupby(["dc_region", "sku_id"]):
        on_hand = g["on_hand_inventory"].to_numpy()
        demand = g["actual_demand_units"].to_numpy()
        received = g["units_received"].to_numpy()
        for t in range(len(g) - 1):
            assert on_hand[t + 1] == on_hand[t] - min(demand[t], on_hand[t]) + received[t]


def test_starts_at_safety_stock(df: pd.DataFrame) -> None:
    """Day-1 inventory equals the safety-stock target."""
    first = df[df["date"] == START_DATE]
    assert (first["on_hand_inventory"] == first["safety_stock_units"]).all()


# --- Planted scenarios (PRD §4.5) -----------------------------------------------------

@pytest.mark.parametrize(("region", "sku_id"), list(PLANTED))
def test_planted_scenario_causes_stockouts(metrics: pd.DataFrame, region: str, sku_id: str) -> None:
    """Each planted scenario stocks out and lands on the intended side of both thresholds."""
    row = metrics.loc[(region, sku_id)]
    expected = PLANTED[(region, sku_id)].expected_root_cause
    lift = row["avg_forecast_error_pct"] >= DEMAND_LIFT_PCT
    delay = row["max_lead_time_delay_days"] >= DELAY_DAYS

    assert row["stockout_days"] > 0
    assert (lift, delay) == {
        "Promotional Demand Lift": (True, False),
        "Supplier Lead-Time Bottleneck": (False, True),
        "Mixed": (True, True),
    }[expected], f"{region}/{sku_id}: {row.to_dict()}"


def test_only_planted_skus_stock_out(metrics: pd.DataFrame) -> None:
    """Every non-planted region × SKU is absorbed by safety stock: zero stockout days."""
    stocked_out = set(metrics.index[metrics["stockout_days"] > 0])
    assert stocked_out == set(PLANTED)


def test_west_is_healthy(metrics: pd.DataFrame) -> None:
    """West has no stockouts (drives the empty-state golden case)."""
    assert metrics.loc["West", "stockout_days"].sum() == 0


def test_healthy_rows_within_noise(df: pd.DataFrame) -> None:
    """Healthy rows: demand within ±10% of forecast (±1 unit rounding) and delay at most 1 day."""
    planted = df.set_index(["dc_region", "sku_id"]).index.isin(list(PLANTED))
    healthy = df[~planted]
    error = (healthy["actual_demand_units"] - healthy["forecast_units"]).abs()
    assert (error <= healthy["forecast_units"] * 0.10 + 1).all()
    assert (healthy["supplier_lead_time_days"] - healthy["expected_lead_time_days"]).max() <= 1


# --- Reproducibility ------------------------------------------------------------------

def test_deterministic(df: pd.DataFrame) -> None:
    """Same seed, same data."""
    pd.testing.assert_frame_equal(df, generate_dataset())


def test_csv_matches_generator(df: pd.DataFrame) -> None:
    """The CSV on disk (what gets uploaded) is exactly what the generator produces."""
    if not OUTPUT_PATH.exists():
        pytest.skip("CSV not generated yet: run `python -m src.generate_data`")
    on_disk = pd.read_csv(OUTPUT_PATH, parse_dates=["date"])
    on_disk["date"] = on_disk["date"].dt.date
    pd.testing.assert_frame_equal(on_disk, df)
