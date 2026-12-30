-- M27: explicit, auditable human decisions for baseline-fact gaps.
-- A waiver never invents a fact or marks missing source text as extracted.

CREATE TABLE IF NOT EXISTS bp_baseline_gap_waivers (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  gap_key VARCHAR(191) NOT NULL,
  gap_type VARCHAR(40) NOT NULL,
  field VARCHAR(64) NULL,
  reason VARCHAR(1000) NOT NULL,
  waived_at DATETIME NOT NULL,
  revoked_at DATETIME NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_baseline_gap_waiver (project_id, gap_key),
  KEY idx_baseline_gap_waiver_active (project_id, revoked_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
