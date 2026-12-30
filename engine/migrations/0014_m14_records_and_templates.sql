-- M14: rich snapshots of one structured record per row can be many megabytes
-- (pages + embedded images).  Store them beside the data root and keep the
-- legacy inline rich_html columns readable.
ALTER TABLE bp_structured_evidence
  ADD COLUMN rich_rel VARCHAR(512) NULL AFTER rich_sha;

-- M12 templates serve two distinct jobs: optional reference prose vs. the
-- mandatory document format.  Default existing rows to reference.
ALTER TABLE bp_templates
  ADD COLUMN role VARCHAR(24) NOT NULL DEFAULT 'reference' AFTER status,
  ADD COLUMN content_json LONGTEXT NULL AFTER structure_json;
