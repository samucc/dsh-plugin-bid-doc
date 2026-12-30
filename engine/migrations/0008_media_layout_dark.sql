CREATE TABLE IF NOT EXISTS bp_media (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  project_id BIGINT NOT NULL,
  sha256 CHAR(64) NOT NULL,
  origin_sha CHAR(64) NULL,
  original_name VARCHAR(500) NOT NULL,
  stored_rel VARCHAR(800) NOT NULL,
  mime_type VARCHAR(100) NOT NULL,
  size_bytes BIGINT NOT NULL DEFAULT 0,
  width INT NOT NULL DEFAULT 0,
  height INT NOT NULL DEFAULT 0,
  page_no INT NULL,
  kind VARCHAR(32) NOT NULL DEFAULT 'credential',
  title VARCHAR(300) NOT NULL,
  caption VARCHAR(800) NULL,
  ocr_text LONGTEXT NULL,
  ocr_status VARCHAR(24) NOT NULL DEFAULT 'skipped',
  ocr_engine VARCHAR(100) NULL,
  ocr_confidence DECIMAL(6,2) NULL,
  source_type VARCHAR(32) NOT NULL DEFAULT 'upload',
  full_page TINYINT(1) NOT NULL DEFAULT 0,
  include_in_export TINYINT(1) NOT NULL DEFAULT 1,
  dark_allowed TINYINT(1) NOT NULL DEFAULT 1,
  status VARCHAR(24) NOT NULL DEFAULT 'active',
  created_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL,
  UNIQUE KEY uq_bp_media_project_sha (project_id, sha256),
  INDEX idx_bp_media_project (project_id, status, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

ALTER TABLE bp_exports
  ADD COLUMN dark_mode TINYINT(1) NOT NULL DEFAULT 0 AFTER mode,
  ADD COLUMN layout_json LONGTEXT NULL AFTER template_name;
