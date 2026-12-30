CREATE TABLE IF NOT EXISTS bp_section_prompts (
  project_id BIGINT UNSIGNED NOT NULL,
  section_id BIGINT UNSIGNED NOT NULL,
  prompt_text MEDIUMTEXT NOT NULL,
  updated_at DATETIME NOT NULL,
  PRIMARY KEY (section_id),
  KEY idx_section_prompts_project (project_id),
  CONSTRAINT fk_section_prompts_project FOREIGN KEY (project_id) REFERENCES bp_projects(id) ON DELETE CASCADE,
  CONSTRAINT fk_section_prompts_section FOREIGN KEY (section_id) REFERENCES bp_outline_items(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
