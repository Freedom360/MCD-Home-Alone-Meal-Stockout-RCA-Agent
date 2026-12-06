-- Phase 2 exit check: run each query; results must match the expected comment (PRD §4.5).

-- Expect 2 rows: PKG-MCSHAKER-BAG-HA (Promotional Demand Lift, 30d), MERCH-SOCKS-HA (Supplier Lead-Time Bottleneck, 9d)
SELECT * FROM workspace.default.diagnose_home_alone_stockouts('Midwest');

-- Expect 1 row: MERCH-HA-ORNAMENT (Mixed, 27d). Lowercase + spaces prove input normalization.
SELECT * FROM workspace.default.diagnose_home_alone_stockouts(' northeast ');

-- Expect 1 row: SAUCE-HA-MARINARA (Supplier Lead-Time Bottleneck, 5d)
SELECT * FROM workspace.default.diagnose_home_alone_stockouts('South');

-- Expect 1 row: status NO_STOCKOUTS
SELECT * FROM workspace.default.diagnose_home_alone_stockouts('West');

-- Expect 1 row: status UNKNOWN_REGION, action lists "Midwest, Northeast, South, West"
SELECT * FROM workspace.default.diagnose_home_alone_stockouts('Midwst');
