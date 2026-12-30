-- M7: project-scoped, source-backed review policy.
-- Thresholds are never inferred from a demo project or silently invented by the
-- engine.  The user records the applicable rule and where it came from. The
-- deterministic reviewer then applies that policy and includes it in the
-- content fingerprint.
CREATE TABLE IF NOT EXISTS bp_review_policies (
  project_id BIGINT UNSIGNED NOT NULL,
  policy_json LONGTEXT NOT NULL,
  source_note VARCHAR(800) NOT NULL DEFAULT '',
  updated_by VARCHAR(120) NOT NULL DEFAULT '',
  updated_at DATETIME NOT NULL,
  PRIMARY KEY (project_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
