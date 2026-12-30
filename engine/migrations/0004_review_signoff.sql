-- M3: deterministic, content-bound checks and human sign-off.
CREATE TABLE IF NOT EXISTS bp_check_runs (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  ruleset_version VARCHAR(80) NOT NULL,
  content_hash CHAR(64) NOT NULL,
  issues_json LONGTEXT NOT NULL,
  blocker_count INT UNSIGNED NOT NULL DEFAULT 0,
  confirm_count INT UNSIGNED NOT NULL DEFAULT 0,
  warning_count INT UNSIGNED NOT NULL DEFAULT 0,
  metrics_json LONGTEXT NULL,
  created_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  KEY idx_check_project (project_id, id),
  KEY idx_check_hash (project_id, content_hash, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS bp_signoffs (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  check_id BIGINT UNSIGNED NOT NULL,
  content_hash CHAR(64) NOT NULL,
  signer VARCHAR(120) NOT NULL,
  mode VARCHAR(24) NOT NULL DEFAULT 'self_review',
  statement VARCHAR(500) NOT NULL,
  note TEXT NULL,
  signed_at DATETIME NOT NULL,
  revoked_at DATETIME NULL,
  PRIMARY KEY (id),
  KEY idx_signoff_project (project_id, id),
  KEY idx_signoff_hash (project_id, content_hash, revoked_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

ALTER TABLE bp_exports
  ADD COLUMN signoff_id BIGINT UNSIGNED NULL AFTER mode;
