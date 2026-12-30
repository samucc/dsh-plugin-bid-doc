CREATE TABLE IF NOT EXISTS bp_model_configs (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  name VARCHAR(120) NOT NULL,
  provider VARCHAR(80) NOT NULL,
  model VARCHAR(160) NOT NULL,
  max_tokens INT UNSIGNED NOT NULL DEFAULT 16000,
  temperature DECIMAL(4,2) NULL,
  reasoning_effort VARCHAR(16) NOT NULL DEFAULT 'auto',
  is_active TINYINT(1) NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_model_config_project_name (project_id, name),
  KEY idx_model_config_project_active (project_id, is_active, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

ALTER TABLE bp_model_calls ADD COLUMN reasoning_effort VARCHAR(16) NOT NULL DEFAULT 'auto';

INSERT INTO bp_model_configs
  (project_id, name, provider, model, max_tokens, temperature, reasoning_effort,
   is_active, created_at, updated_at)
SELECT p.id, '默认写作配置', p.model_provider, p.model_id, 16000, NULL, 'auto',
       1, UTC_TIMESTAMP(), UTC_TIMESTAMP()
FROM bp_projects p
WHERE p.model_provider <> '' AND p.model_id <> ''
  AND NOT EXISTS (SELECT 1 FROM bp_model_configs c WHERE c.project_id = p.id);
