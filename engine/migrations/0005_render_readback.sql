CREATE TABLE IF NOT EXISTS bp_render_runs (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  export_id BIGINT UNSIGNED NOT NULL,
  renderer VARCHAR(40) NOT NULL,
  engine_version VARCHAR(80) NULL,
  status VARCHAR(20) NOT NULL,
  page_count INT UNSIGNED NOT NULL DEFAULT 0,
  text_chars INT UNSIGNED NOT NULL DEFAULT 0,
  pdf_rel VARCHAR(600) NULL,
  pdf_sha256 CHAR(64) NULL,
  readback_json JSON NULL,
  error_text VARCHAR(2000) NULL,
  created_at DATETIME NOT NULL,
  finished_at DATETIME NULL,
  PRIMARY KEY (id),
  KEY idx_render_export (export_id, id),
  KEY idx_render_project (project_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
