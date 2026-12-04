-- v23 down: 只删评测四表，不影响 trace 观测与业务表
DROP TABLE IF EXISTS evaluation_gate_results;
DROP TABLE IF EXISTS evaluation_scores;
DROP TABLE IF EXISTS evaluation_cases;
DROP TABLE IF EXISTS evaluation_runs;
