-- Real specifications group several paragraphs beneath a numbered heading.
-- Keep that provenance so an outline item can represent the whole clause
-- group instead of turning every sentence into a separate chapter.
ALTER TABLE bp_requirements
  ADD COLUMN section_block_id INT NULL AFTER source_page,
  ADD COLUMN section_no VARCHAR(64) NULL AFTER section_block_id,
  ADD COLUMN section_title VARCHAR(255) NULL AFTER section_no,
  ADD INDEX ix_requirements_section (project_id, section_block_id);
