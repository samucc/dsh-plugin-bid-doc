CREATE TABLE IF NOT EXISTS bp_outline_links (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  outline_id BIGINT UNSIGNED NOT NULL,
  resource_kind VARCHAR(16) NOT NULL,
  resource_id BIGINT UNSIGNED NOT NULL,
  created_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_outline_link (outline_id, resource_kind, resource_id),
  KEY idx_outline_links_project (project_id),
  KEY idx_outline_links_resource (resource_kind, resource_id),
  CONSTRAINT fk_outline_links_project FOREIGN KEY (project_id) REFERENCES bp_projects(id) ON DELETE CASCADE,
  CONSTRAINT fk_outline_links_outline FOREIGN KEY (outline_id) REFERENCES bp_outline_items(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
