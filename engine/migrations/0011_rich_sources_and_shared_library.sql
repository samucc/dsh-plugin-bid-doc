-- Rich source blocks and opt-in shared (global) enterprise library.
-- Shared rows live in the existing tables under project_id=0. No bid project
-- owns them, so they remain available after the creating project is removed.
ALTER TABLE bp_source_blocks
  ADD COLUMN rich_html LONGTEXT NULL AFTER content_hash,
  ADD COLUMN media_json LONGTEXT NULL AFTER rich_html;

ALTER TABLE bp_structured_evidence
  DROP FOREIGN KEY fk_evidence_project;
