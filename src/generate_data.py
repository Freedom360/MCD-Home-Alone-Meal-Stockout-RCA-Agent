"""Seeded synthetic Home Alone Meal supply-chain dataset (PRD §4).

Inventory is *simulated* with a daily ledger, so planted anomalies genuinely cause stockouts:

    on_hand[t+1] = on_hand[t] - min(actual_demand[t], on_hand[t]) + units_received[t]

Each day the DC orders the forecast for the day the order is *expected* to arrive
(t + SLA). The order actually arrives after `supplier_lead_time_days[t]`. A demand lift drains
safety stock because orders track the (too low) forecast; a supplier delay opens a gap in receipts.

All data is synthetic. Root-cause *classification* is NOT done here: it lives in governed SQL
(`sql/03_uc_function.sql`). This module only plants the conditions.

Usage:
    python -m src.generate_data            # writes data/home_alone_promo.csv
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

SEED = 20261201
START_DATE = date(2026, 12, 1)
NUM_DAYS = 30
PROMO_CAMPAIGN = "Home_Alone_Meal_2026"
OUTPUT_PATH = Path(__file__).resolve().parent.parent / "data" / "home_alone_promo.csv"

REGIONS: tuple[str, ...] = ("Midwest", "Northeast", "South", "West")
REGION_SCALE: dict[str, float] = {"Midwest": 1.0, "Northeast": 1.1, "South": 1.2, "West": 0.9}
# Mon..Sun demand shape (weekend lift).
WEEKDAY_FACTOR: tuple[float, ...] = (0.90, 0.90, 0.95, 1.00, 1.15, 1.20, 0.90)

DEMAND_NOISE = 0.10          # healthy demand within ±10% of forecast
HEALTHY_DELAY_PROB = 0.25    # chance a healthy order is 1 day late
HEALTHY_SAFETY_DAYS = 3.0    # safety stock, in days of base demand

COLUMNS: list[str] = [
    "date", "dc_region", "sku_id", "sku_name", "category", "promo_campaign",
    "forecast_units", "actual_demand_units", "on_hand_inventory", "units_received",
    "safety_stock_units", "supplier_lead_time_days", "expected_lead_time_days",
]


@dataclass(frozen=True)
class Sku:
    """One item in the SKU catalog (PRD §4.3)."""

    sku_id: str
    sku_name: str
    category: str
    sla_lead_time_days: int
    base_daily_units: int


@dataclass(frozen=True)
class Scenario:
    """A planted anomaly for one region × SKU (PRD §4.5)."""

    demand_multiplier: float = 1.0   # actual ≈ forecast × multiplier
    delay_days: int = 0              # extra lead time added to orders...
    delay_start_day: int = 0         # ...placed on or after this day index
    safety_stock_days: float = HEALTHY_SAFETY_DAYS
    expected_root_cause: str = ""    # what governed SQL should conclude (used by tests/golden set)


SKUS: tuple[Sku, ...] = (
    Sku("PKG-MCSHAKER-BAG-HA", "Little Nero's Pizza McShaker Bag", "Promotional Packaging", 3, 1200),
    Sku("PKG-HA-MEAL-BOX", "Home Alone Meal Carton", "Promotional Packaging", 3, 1500),
    Sku("PKG-HA-CUP-32OZ", "Home Alone 32oz Promo Cup", "Promotional Packaging", 4, 1400),
    Sku("MERCH-SOCKS-HA", "Home Alone Collectible Socks", "Promotional Merch", 5, 400),
    Sku("MERCH-HA-ORNAMENT", "Home Alone Holiday Ornament", "Promotional Merch", 6, 300),
    Sku("MERCH-HA-STICKER-PACK", "Home Alone Sticker Pack", "Promotional Merch", 5, 600),
    Sku("SAUCE-CHEESE-PIZZA", "Lovely Cheese Pizza Dipping Sauce", "LTO Condiment", 2, 2000),
    Sku("SAUCE-HA-MARINARA", "Holiday Marinara Dip Cup", "LTO Condiment", 2, 1800),
    Sku("ING-MCFLURRY-EVERYTHING", "Everything Sundae Topping Kit", "LTO Dessert", 3, 900),
    Sku("ING-HA-PEPPERMINT-CRUNCH", "Peppermint Crunch Topping", "LTO Dessert", 3, 800),
)

PLANTED: dict[tuple[str, str], Scenario] = {
    ("Midwest", "PKG-MCSHAKER-BAG-HA"): Scenario(
        demand_multiplier=1.72, safety_stock_days=1.5, expected_root_cause="Promotional Demand Lift"),
    ("Midwest", "MERCH-SOCKS-HA"): Scenario(
        delay_days=7, delay_start_day=7, safety_stock_days=2.0,
        expected_root_cause="Supplier Lead-Time Bottleneck"),
    ("Northeast", "MERCH-HA-ORNAMENT"): Scenario(
        demand_multiplier=1.40, delay_days=4, delay_start_day=9, safety_stock_days=2.0,
        expected_root_cause="Mixed"),
    ("South", "SAUCE-HA-MARINARA"): Scenario(
        delay_days=4, delay_start_day=11, safety_stock_days=1.5,
        expected_root_cause="Supplier Lead-Time Bottleneck"),
}


def forecast_units(sku: Sku, region: str, day: int) -> int:
    """Deterministic daily forecast for any day index (may lie beyond the 30-day window)."""
    weekday = (START_DATE + timedelta(days=day)).weekday()
    return round(sku.base_daily_units * REGION_SCALE[region] * WEEKDAY_FACTOR[weekday])


def simulate_series(sku: Sku, region: str, rng: np.random.Generator) -> list[dict[str, object]]:
    """Simulate the 30-day inventory ledger for one region × SKU and return its rows."""
    planted = PLANTED.get((region, sku.sku_id))
    scenario = planted or Scenario()
    sla = sku.sla_lead_time_days
    safety_stock = round(scenario.safety_stock_days * sku.base_daily_units * REGION_SCALE[region])

    # Receipts by arrival day. Pre-fill the pipeline with on-time orders placed before Dec 1.
    receipts: dict[int, int] = {day: forecast_units(sku, region, day) for day in range(sla)}

    rows: list[dict[str, object]] = []
    on_hand = safety_stock
    for day in range(NUM_DAYS):
        forecast = forecast_units(sku, region, day)
        noise = rng.uniform(1 - DEMAND_NOISE, 1 + DEMAND_NOISE)
        actual = round(forecast * scenario.demand_multiplier * noise)

        if planted is not None:
            delay = scenario.delay_days if day >= scenario.delay_start_day else 0
        else:
            delay = int(rng.random() < HEALTHY_DELAY_PROB)
        lead_time = sla + delay
        # Order today the forecast for the day it is *expected* to arrive.
        arrival = day + lead_time
        receipts[arrival] = receipts.get(arrival, 0) + forecast_units(sku, region, day + sla)

        received = receipts.get(day, 0)
        rows.append({
            "date": START_DATE + timedelta(days=day),
            "dc_region": region,
            "sku_id": sku.sku_id,
            "sku_name": sku.sku_name,
            "category": sku.category,
            "promo_campaign": PROMO_CAMPAIGN,
            "forecast_units": forecast,
            "actual_demand_units": actual,
            "on_hand_inventory": on_hand,
            "units_received": received,
            "safety_stock_units": safety_stock,
            "supplier_lead_time_days": lead_time,
            "expected_lead_time_days": sla,
        })
        on_hand = on_hand - min(actual, on_hand) + received
    return rows


def generate_dataset(seed: int = SEED) -> pd.DataFrame:
    """Generate the full 1,200-row dataset (10 SKUs × 4 regions × 30 days), deterministically."""
    rng = np.random.default_rng(seed)
    rows = [row for region in REGIONS for sku in SKUS for row in simulate_series(sku, region, rng)]
    return pd.DataFrame(rows, columns=COLUMNS)


def region_sku_metrics(df: pd.DataFrame) -> pd.DataFrame:
    """Aggregate metrics per region × SKU, using the PRD §5 definitions.

    Mirrors the Gold/UC-function math so tests can check planted conditions offline.
    It does not classify: labels come only from governed SQL.
    """
    work = df.assign(
        forecast_error_pct=(df["actual_demand_units"] - df["forecast_units"]) / df["forecast_units"] * 100,
        lead_time_delay_days=df["supplier_lead_time_days"] - df["expected_lead_time_days"],
        is_stockout=df["actual_demand_units"] > df["on_hand_inventory"],
    )
    return (
        work.groupby(["dc_region", "sku_id"], as_index=False)
        .agg(
            stockout_days=("is_stockout", "sum"),
            avg_forecast_error_pct=("forecast_error_pct", "mean"),
            max_lead_time_delay_days=("lead_time_delay_days", "max"),
        )
        .round({"avg_forecast_error_pct": 1})
    )


def main() -> None:
    """Write the CSV and print the stockout summary for a quick visual check."""
    df = generate_dataset()
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUTPUT_PATH, index=False)
    print(f"Wrote {len(df):,} rows to {OUTPUT_PATH}")

    metrics = region_sku_metrics(df)
    stockouts = metrics[metrics["stockout_days"] > 0].sort_values(["dc_region", "sku_id"])
    print("\nRegion × SKU with stockouts:")
    print(stockouts.to_string(index=False) if not stockouts.empty else "  none")
    for region in REGIONS:
        if region not in set(stockouts["dc_region"]):
            print(f"  {region}: no stockouts")


if __name__ == "__main__":
    main()
