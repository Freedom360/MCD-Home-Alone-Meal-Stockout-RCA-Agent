-- Phase 2 / Gold: daily stockout metrics (PRD §5 definitions).

CREATE OR REPLACE TABLE workspace.default.gold_home_alone_stockouts
COMMENT 'Daily stockout metrics per DC region x SKU (synthetic). Source for diagnose_home_alone_stockouts.'
AS
SELECT
  s.*,
  -- Signed: positive = demand above forecast
  (s.actual_demand_units - s.forecast_units) * 100.0 / s.forecast_units          AS forecast_error_pct,
  -- Positive = supplier later than contracted SLA (order placed this day)
  s.supplier_lead_time_days - s.expected_lead_time_days                           AS lead_time_delay_days,
  -- Customers wanted more than was on the shelf this morning
  s.actual_demand_units > s.on_hand_inventory                                     AS is_stockout,
  -- Trailing 7-day demand baseline (Silver guarantees no date gaps, so ROWS = days)
  ROUND(AVG(s.actual_demand_units) OVER (
    PARTITION BY s.dc_region, s.sku_id
    ORDER BY s.date
    ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
  ), 1)                                                                           AS rolling_7d_avg_demand
FROM workspace.default.silver_home_alone_promo AS s;

-- ---------- Check: expect exactly 4 rows (the planted scenarios) ----------
-- Midwest PKG-MCSHAKER-BAG-HA 30 days ~70% / 0d | Midwest MERCH-SOCKS-HA 9 days ~0% / 7d
-- Northeast MERCH-HA-ORNAMENT 27 days ~37% / 4d  | South SAUCE-HA-MARINARA 5 days ~-1% / 4d
SELECT
  dc_region, sku_id,
  SUM(CAST(is_stockout AS INT))          AS stockout_days,
  ROUND(AVG(forecast_error_pct), 1)      AS avg_forecast_error_pct,
  MAX(lead_time_delay_days)              AS max_lead_time_delay_days
FROM workspace.default.gold_home_alone_stockouts
GROUP BY dc_region, sku_id
HAVING SUM(CAST(is_stockout AS INT)) > 0
ORDER BY dc_region, sku_id;
