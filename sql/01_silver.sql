-- Phase 2 / Silver: typed, cleaned, deduplicated, validated copy of Bronze.
-- Run in the Databricks SQL Editor AFTER uploading the CSV as workspace.default.bronze_home_alone_promo.

CREATE OR REPLACE TABLE workspace.default.silver_home_alone_promo
COMMENT 'Home Alone Meal promo supply chain (synthetic). Typed, deduplicated, region-validated. Grain: date x dc_region x sku_id.'
AS
WITH typed AS (
  SELECT
    CAST(date AS DATE)                     AS date,
    initcap(trim(dc_region))               AS dc_region,
    upper(trim(sku_id))                    AS sku_id,
    trim(sku_name)                         AS sku_name,
    trim(category)                         AS category,
    trim(promo_campaign)                   AS promo_campaign,
    CAST(forecast_units AS INT)            AS forecast_units,
    CAST(actual_demand_units AS INT)       AS actual_demand_units,
    CAST(on_hand_inventory AS INT)         AS on_hand_inventory,
    CAST(units_received AS INT)            AS units_received,
    CAST(safety_stock_units AS INT)        AS safety_stock_units,
    CAST(supplier_lead_time_days AS INT)   AS supplier_lead_time_days,
    CAST(expected_lead_time_days AS INT)   AS expected_lead_time_days
  FROM workspace.default.bronze_home_alone_promo
)
SELECT *
FROM typed
WHERE date IS NOT NULL
  AND sku_id IS NOT NULL
  AND dc_region IN ('Midwest', 'Northeast', 'South', 'West')
-- Keep one row per key if Bronze ever receives duplicate loads.
QUALIFY ROW_NUMBER() OVER (PARTITION BY date, dc_region, sku_id ORDER BY date) = 1;

-- Delta CHECK constraints: future writes that break these rules are rejected (governance talking point).
ALTER TABLE workspace.default.silver_home_alone_promo
  ADD CONSTRAINT valid_region CHECK (dc_region IN ('Midwest', 'Northeast', 'South', 'West'));
ALTER TABLE workspace.default.silver_home_alone_promo
  ADD CONSTRAINT non_negative_units CHECK (
    forecast_units > 0 AND actual_demand_units >= 0 AND on_hand_inventory >= 0 AND units_received >= 0
  );

-- ---------- Checks (each should match the comment) ----------

-- 1,200 rows, 4 regions, 10 SKUs
SELECT count(*) AS row_count, count(DISTINCT dc_region) AS regions, count(DISTINCT sku_id) AS skus
FROM workspace.default.silver_home_alone_promo;

-- No date gaps: expect ZERO rows (every region x SKU has 30 consecutive days)
SELECT dc_region, sku_id, count(*) AS days, datediff(max(date), min(date)) + 1 AS span
FROM workspace.default.silver_home_alone_promo
GROUP BY dc_region, sku_id
HAVING count(*) <> 30 OR datediff(max(date), min(date)) + 1 <> 30;
