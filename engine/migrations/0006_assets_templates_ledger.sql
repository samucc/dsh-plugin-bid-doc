-- M4: project-scoped enterprise evidence, reference templates, and numeric ledger.
CREATE TABLE IF NOT EXISTS bp_enterprise_assets (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  title VARCHAR(240) NOT NULL,
  kind VARCHAR(40) NOT NULL DEFAULT 'other',
  original_name VARCHAR(500) NOT NULL,
  stored_rel VARCHAR(800) NOT NULL,
  sha256 CHAR(64) NOT NULL,
  size_bytes BIGINT UNSIGNED NOT NULL DEFAULT 0,
  text_content LONGTEXT NOT NULL,
  summary TEXT NULL,
  valid_until DATE NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'active',
  created_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  KEY idx_asset_project (project_id, status, valid_until),
  UNIQUE KEY uq_asset_project_sha (project_id, sha256)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS bp_templates (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  original_name VARCHAR(500) NOT NULL,
  stored_rel VARCHAR(800) NOT NULL,
  sha256 CHAR(64) NOT NULL,
  size_bytes BIGINT UNSIGNED NOT NULL DEFAULT 0,
  structure_json LONGTEXT NULL,
  page_width_cm DECIMAL(8,2) NULL,
  page_height_cm DECIMAL(8,2) NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'active',
  created_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  KEY idx_template_project (project_id, status),
  UNIQUE KEY uq_template_project_sha (project_id, sha256)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS bp_commitments (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  section_id BIGINT UNSIGNED NOT NULL,
  token VARCHAR(180) NOT NULL,
  kind VARCHAR(20) NOT NULL,
  quote VARCHAR(500) NOT NULL,
  evidence_json LONGTEXT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'untraced',
  created_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  KEY idx_commitment_project (project_id, section_id),
  UNIQUE KEY uq_commitment_section_token (section_id, token)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

ALTER TABLE bp_exports
  ADD COLUMN template_id BIGINT UNSIGNED NULL AFTER signoff_id,
  ADD COLUMN template_name VARCHAR(500) NULL AFTER template_id;
