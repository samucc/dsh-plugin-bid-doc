-- M1: versioned baseline plus facts that keep their source quotation.
-- Append-only migrations are applied once and checked by SHA-256 on every boot.

CREATE TABLE IF NOT EXISTS bp_baseline_revisions (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  revision INT UNSIGNED NOT NULL,
  snapshot_json LONGTEXT NOT NULL,
  invalidated_at DATETIME NULL,
  confirmed_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_baseline_revision (project_id, revision),
  KEY idx_baseline_active (project_id, invalidated_at, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS bp_facts (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  source_block_id BIGINT UNSIGNED NULL,
  field VARCHAR(64) NOT NULL,
  label VARCHAR(120) NOT NULL,
  value LONGTEXT NOT NULL,
  value_hash CHAR(64) NOT NULL,
  original_value LONGTEXT NULL,
  quote LONGTEXT NOT NULL,
  source_page INT UNSIGNED NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'candidate',
  created_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_fact_value (project_id, field, value_hash),
  KEY idx_fact_project (project_id, field, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
