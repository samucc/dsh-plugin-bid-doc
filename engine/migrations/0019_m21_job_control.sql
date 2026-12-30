ALTER TABLE bp_jobs
  ADD COLUMN pause_requested TINYINT(1) NOT NULL DEFAULT 0 AFTER cancel_requested,
  ADD COLUMN paused_at DATETIME NULL AFTER pause_requested,
  ADD COLUMN resume_index INT UNSIGNED NOT NULL DEFAULT 0 AFTER progress,
  ADD COLUMN resume_count INT UNSIGNED NOT NULL DEFAULT 0 AFTER attempts;
