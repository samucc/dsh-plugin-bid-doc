-- 服务类投标技术文件编制系统 · MySQL 5.7
-- 与 WorkHub 业务表完全隔离。全部时间使用 UTC。

CREATE TABLE IF NOT EXISTS bp_projects (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  public_id CHAR(36) NOT NULL,
  name VARCHAR(255) NOT NULL,
  tender_no VARCHAR(160) NOT NULL DEFAULT '',
  package_name VARCHAR(255) NOT NULL DEFAULT '',
  owner_name VARCHAR(255) NOT NULL DEFAULT '',
  model_provider VARCHAR(80) NOT NULL DEFAULT '',
  model_id VARCHAR(160) NOT NULL DEFAULT '',
  stage VARCHAR(24) NOT NULL DEFAULT 'created',
  created_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_project_public (public_id),
  KEY idx_project_updated (updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS bp_sources (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  original_name VARCHAR(500) NOT NULL,
  kind VARCHAR(24) NOT NULL DEFAULT 'other',
  stored_rel VARCHAR(600) NOT NULL,
  sha256 CHAR(64) NOT NULL,
  size_bytes BIGINT UNSIGNED NOT NULL DEFAULT 0,
  mime VARCHAR(160) NOT NULL DEFAULT '',
  status VARCHAR(20) NOT NULL DEFAULT 'uploaded',
  parse_error TEXT NULL,
  block_count INT UNSIGNED NOT NULL DEFAULT 0,
  extract_meta LONGTEXT NULL,
  created_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  KEY idx_source_project (project_id, id),
  UNIQUE KEY uk_source_hash (project_id, sha256)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS bp_source_blocks (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  source_id BIGINT UNSIGNED NOT NULL,
  ordinal INT UNSIGNED NOT NULL,
  block_type VARCHAR(16) NOT NULL DEFAULT 'paragraph',
  heading_level TINYINT UNSIGNED NULL,
  heading_text VARCHAR(500) NULL,
  clause_no VARCHAR(80) NULL,
  page_no INT UNSIGNED NULL,
  content LONGTEXT NOT NULL,
  content_hash CHAR(64) NOT NULL,
  PRIMARY KEY (id),
  KEY idx_block_source (source_id, ordinal),
  KEY idx_block_project (project_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS bp_requirements (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  source_block_id BIGINT UNSIGNED NULL,
  code VARCHAR(80) NOT NULL DEFAULT '',
  category VARCHAR(24) NOT NULL DEFAULT 'technical',
  title VARCHAR(500) NOT NULL,
  body LONGTEXT NOT NULL,
  source_quote LONGTEXT NOT NULL,
  source_page INT UNSIGNED NULL,
  mandatory TINYINT(1) NOT NULL DEFAULT 0,
  status VARCHAR(20) NOT NULL DEFAULT 'draft',
  created_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  KEY idx_req_project (project_id, category, status),
  UNIQUE KEY uk_req_block_category (project_id, source_block_id, category)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS bp_outline_items (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  parent_id BIGINT UNSIGNED NULL,
  requirement_id BIGINT UNSIGNED NULL,
  code VARCHAR(40) NOT NULL,
  title VARCHAR(500) NOT NULL,
  level TINYINT UNSIGNED NOT NULL DEFAULT 1,
  order_index INT UNSIGNED NOT NULL DEFAULT 0,
  origin VARCHAR(24) NOT NULL DEFAULT 'default',
  status VARCHAR(20) NOT NULL DEFAULT 'candidate',
  accepted_version INT UNSIGNED NOT NULL DEFAULT 0,
  accepted_content LONGTEXT NULL,
  created_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  KEY idx_outline_project (project_id, order_index),
  KEY idx_outline_parent (parent_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS bp_jobs (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  kind VARCHAR(48) NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'queued',
  input_json LONGTEXT NOT NULL,
  progress TINYINT UNSIGNED NOT NULL DEFAULT 0,
  resume_index INT UNSIGNED NOT NULL DEFAULT 0,
  attempts TINYINT UNSIGNED NOT NULL DEFAULT 0,
  resume_count INT UNSIGNED NOT NULL DEFAULT 0,
  lease_owner VARCHAR(120) NULL,
  lease_until DATETIME NULL,
  error_text TEXT NULL,
  cancel_requested TINYINT(1) NOT NULL DEFAULT 0,
  pause_requested TINYINT(1) NOT NULL DEFAULT 0,
  paused_at DATETIME NULL,
  created_at DATETIME NOT NULL,
  started_at DATETIME NULL,
  finished_at DATETIME NULL,
  PRIMARY KEY (id),
  KEY idx_job_claim (status, lease_until, id),
  KEY idx_job_project (project_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS bp_candidates (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  section_id BIGINT UNSIGNED NOT NULL,
  version INT UNSIGNED NOT NULL,
  content LONGTEXT NOT NULL,
  source VARCHAR(24) NOT NULL DEFAULT 'worker',
  status VARCHAR(20) NOT NULL DEFAULT 'candidate',
  job_id BIGINT UNSIGNED NULL,
  validation_json LONGTEXT NULL,
  created_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL,
  adopted_at DATETIME NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_candidate_version (section_id, version),
  KEY idx_candidate_project (project_id, section_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS bp_events (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  event_type VARCHAR(64) NOT NULL,
  message VARCHAR(500) NOT NULL DEFAULT '',
  payload LONGTEXT NULL,
  created_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  KEY idx_event_project (project_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS bp_model_usage (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  job_id BIGINT UNSIGNED NULL,
  provider VARCHAR(80) NOT NULL,
  model VARCHAR(160) NOT NULL,
  input_tokens INT UNSIGNED NOT NULL DEFAULT 0,
  output_tokens INT UNSIGNED NOT NULL DEFAULT 0,
  cache_read_tokens INT UNSIGNED NOT NULL DEFAULT 0,
  cache_write_tokens INT UNSIGNED NOT NULL DEFAULT 0,
  reasoning_tokens INT UNSIGNED NOT NULL DEFAULT 0,
  finish_reason VARCHAR(32) NOT NULL DEFAULT '',
  created_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  KEY idx_usage_project (project_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Host 模型网关的持久化异步通道。Worker 不直接接触 provider key，只等待调用结果。
CREATE TABLE IF NOT EXISTS bp_model_calls (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  job_id BIGINT UNSIGNED NULL,
  provider VARCHAR(80) NOT NULL,
  model VARCHAR(160) NOT NULL,
  system_prompt LONGTEXT NULL,
  messages_json LONGTEXT NOT NULL,
  max_tokens INT UNSIGNED NOT NULL DEFAULT 3000,
  temperature DECIMAL(4,2) NULL,
  reasoning_effort VARCHAR(16) NOT NULL DEFAULT 'auto',
  status VARCHAR(20) NOT NULL DEFAULT 'queued',
  result_text LONGTEXT NULL,
  usage_json LONGTEXT NULL,
  finish_reason VARCHAR(32) NULL,
  error_text TEXT NULL,
  cancel_requested TINYINT(1) NOT NULL DEFAULT 0,
  lease_until DATETIME NULL,
  created_at DATETIME NOT NULL,
  started_at DATETIME NULL,
  finished_at DATETIME NULL,
  PRIMARY KEY (id),
  KEY idx_model_call_queue (status, id),
  KEY idx_model_call_job (job_id, id),
  KEY idx_model_call_project (project_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- M28：项目级写作模型配置档案；provider/model 只是 DSH 的公开路由标识，
-- 密钥由 DSH Host 持有，绝不进入本库或浏览器。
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

CREATE TABLE IF NOT EXISTS bp_exports (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  filename VARCHAR(500) NOT NULL,
  stored_rel VARCHAR(600) NOT NULL,
  sha256 CHAR(64) NOT NULL,
  size_bytes BIGINT UNSIGNED NOT NULL DEFAULT 0,
  section_count INT UNSIGNED NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  KEY idx_export_project (project_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- M23：可复用/可设全局的评审策略模板。应用模板只复制快照到项目策略，不反向绑定。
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

-- M27: explicit human acknowledgement of a specific baseline gap (never a fact).
CREATE TABLE IF NOT EXISTS bp_baseline_gap_waivers (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  project_id BIGINT UNSIGNED NOT NULL,
  gap_key VARCHAR(191) NOT NULL,
  gap_type VARCHAR(40) NOT NULL,
  field VARCHAR(64) NULL,
  reason VARCHAR(1000) NOT NULL,
  waived_at DATETIME NOT NULL,
  revoked_at DATETIME NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_baseline_gap_waiver (project_id, gap_key),
  KEY idx_baseline_gap_waiver_active (project_id, revoked_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
