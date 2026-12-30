CREATE TABLE IF NOT EXISTS bp_writing_rosters (
  project_id BIGINT UNSIGNED NOT NULL,
  selection_json LONGTEXT NOT NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'draft',
  confirmed_by VARCHAR(120) NULL,
  confirmed_at DATETIME NULL,
  updated_at DATETIME NOT NULL,
  PRIMARY KEY (project_id),
  CONSTRAINT fk_writing_rosters_project FOREIGN KEY (project_id) REFERENCES bp_projects(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
