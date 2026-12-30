CREATE TABLE IF NOT EXISTS bp_policy_templates (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  builtin_key VARCHAR(80) NULL,
  name VARCHAR(200) NOT NULL,
  description VARCHAR(2000) NOT NULL DEFAULT '',
  policy_json LONGTEXT NOT NULL,
  source_note VARCHAR(800) NOT NULL DEFAULT '',
  scope VARCHAR(16) NOT NULL DEFAULT 'project',
  project_id BIGINT UNSIGNED NULL,
  builtin TINYINT(1) NOT NULL DEFAULT 0,
  enabled TINYINT(1) NOT NULL DEFAULT 1,
  created_by VARCHAR(120) NOT NULL DEFAULT '',
  created_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL,
  UNIQUE KEY uq_policy_templates_builtin (builtin_key),
  KEY idx_policy_templates_scope (scope, project_id, enabled),
  CONSTRAINT fk_policy_template_project FOREIGN KEY (project_id) REFERENCES bp_projects(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS bp_policy_template_seeds (
  seed_key VARCHAR(80) NOT NULL PRIMARY KEY,
  applied_at DATETIME NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
