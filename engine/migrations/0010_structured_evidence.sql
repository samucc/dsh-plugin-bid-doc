-- M7 structured bidder evidence. Records are declarative data supplied by the
-- bidder and are never treated as authenticated by themselves. Checks compare
-- record fields with source text, adopted sections and simple arithmetic.
CREATE TABLE IF NOT EXISTS bp_structured_evidence (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  kind VARCHAR(32) NOT NULL,
  record_key VARCHAR(240) NOT NULL,
  payload_json LONGTEXT NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'active',
  created_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_evidence_record (project_id, kind, record_key),
  KEY idx_evidence_project_kind (project_id, kind, status),
  CONSTRAINT fk_evidence_project FOREIGN KEY (project_id) REFERENCES bp_projects(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
