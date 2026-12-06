-- Phase 2 / Tool: the governed root-cause function the agent calls over MCP.
-- Classification and recommended actions live HERE (not in the LLM). Read-only by construction.
-- Thresholds (PRD §5) are in the `params` CTE: changing them is a reviewed SQL change, not a prompt change.

CREATE OR REPLACE FUNCTION workspace.default.diagnose_home_alone_stockouts(
  target_region STRING COMMENT 'Distribution center region: Midwest, Northeast, South or West (case-insensitive).'
)
RETURNS TABLE (
  status                   STRING  COMMENT 'STOCKOUT (one row per affected SKU), NO_STOCKOUTS, or UNKNOWN_REGION',
  dc_region                STRING,
  sku_id                   STRING,
  sku_name                 STRING,
  category                 STRING,
  stockout_days            INT     COMMENT 'Days in the 30-day window where demand exceeded on-hand inventory',
  avg_forecast_error_pct   DOUBLE  COMMENT 'Average daily (actual - forecast) / forecast x 100',
  max_lead_time_delay_days INT     COMMENT 'Worst supplier delay vs contracted SLA, in days',
  root_cause               STRING  COMMENT 'Promotional Demand Lift | Supplier Lead-Time Bottleneck | Mixed | Unclassified',
  recommended_action       STRING
)
COMMENT 'Diagnoses Home Alone Meal promo stockouts for one DC region. Returns each SKU that stocked out with its stockout days, forecast error, supplier delay, a root-cause classification and a recommended action. Use for any question about stockouts, shortages or running out of items in a region.'
RETURN
  WITH params AS (
    SELECT
      coalesce(initcap(trim(target_region)), '') AS region,
      25.0                                       AS demand_lift_pct,   -- avg forecast error threshold
      3                                          AS delay_days         -- max supplier delay threshold
  ),
  valid_regions AS (
    SELECT DISTINCT dc_region FROM workspace.default.gold_home_alone_stockouts
  ),
  agg AS (
    SELECT
      g.dc_region, g.sku_id, g.sku_name, g.category,
      CAST(SUM(CAST(g.is_stockout AS INT)) AS INT) AS stockout_days,
      ROUND(AVG(g.forecast_error_pct), 1)          AS avg_forecast_error_pct,
      CAST(MAX(g.lead_time_delay_days) AS INT)     AS max_lead_time_delay_days
    FROM workspace.default.gold_home_alone_stockouts AS g
    JOIN params AS p ON g.dc_region = p.region
    GROUP BY g.dc_region, g.sku_id, g.sku_name, g.category
  ),
  classified AS (
    SELECT
      a.*,
      CASE
        WHEN a.avg_forecast_error_pct >= p.demand_lift_pct AND a.max_lead_time_delay_days >= p.delay_days THEN 'Mixed'
        WHEN a.avg_forecast_error_pct >= p.demand_lift_pct THEN 'Promotional Demand Lift'
        WHEN a.max_lead_time_delay_days >= p.delay_days    THEN 'Supplier Lead-Time Bottleneck'
        ELSE 'Unclassified'
      END AS root_cause
    FROM agg AS a CROSS JOIN params AS p
    WHERE a.stockout_days > 0
  ),
  results AS (
    SELECT
      'STOCKOUT' AS status, dc_region, sku_id, sku_name, category,
      stockout_days, avg_forecast_error_pct, max_lead_time_delay_days, root_cause,
      CASE root_cause
        WHEN 'Promotional Demand Lift'       THEN 'Reallocate inventory from regions with surplus; raise the forecast for the rest of the promo.'
        WHEN 'Supplier Lead-Time Bottleneck' THEN 'Expedite in-transit freight; escalate the SLA breach to the vendor; activate a secondary source.'
        WHEN 'Mixed'                         THEN 'Do both: expedite supplier freight and reallocate inventory / raise the forecast.'
        ELSE 'Route to a supply chain analyst for manual review.'
      END AS recommended_action
    FROM classified

    UNION ALL
    SELECT
      'NO_STOCKOUTS', p.region, CAST(NULL AS STRING), CAST(NULL AS STRING), CAST(NULL AS STRING),
      CAST(NULL AS INT), CAST(NULL AS DOUBLE), CAST(NULL AS INT), CAST(NULL AS STRING),
      concat('No stockouts in the ', p.region, ' DC during the promo window.')
    FROM params AS p
    WHERE p.region IN (SELECT dc_region FROM valid_regions)
      AND NOT EXISTS (SELECT 1 FROM classified)

    UNION ALL
    SELECT
      'UNKNOWN_REGION', p.region, CAST(NULL AS STRING), CAST(NULL AS STRING), CAST(NULL AS STRING),
      CAST(NULL AS INT), CAST(NULL AS DOUBLE), CAST(NULL AS INT), CAST(NULL AS STRING),
      concat('Unknown region. Valid regions: ',
             (SELECT concat_ws(', ', sort_array(collect_set(dc_region))) FROM valid_regions), '.')
    FROM params AS p
    WHERE p.region NOT IN (SELECT dc_region FROM valid_regions)
  )
  SELECT * FROM results
  ORDER BY stockout_days DESC NULLS LAST, sku_id;

-- Least privilege (talking point). On Free Edition you are the owner, so this is optional:
-- GRANT USE CATALOG ON CATALOG workspace TO `agent-principal`;
-- GRANT USE SCHEMA ON SCHEMA workspace.default TO `agent-principal`;
-- GRANT EXECUTE ON FUNCTION workspace.default.diagnose_home_alone_stockouts TO `agent-principal`;