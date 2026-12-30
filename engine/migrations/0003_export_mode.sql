ALTER TABLE bp_exports
  ADD COLUMN mode VARCHAR(20) NOT NULL DEFAULT 'accepted' AFTER section_count;
