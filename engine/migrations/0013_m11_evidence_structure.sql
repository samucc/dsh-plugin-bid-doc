-- M11: 影像证据按材料章节归并；结构化证据保存原始证明文件的富文本快照。
ALTER TABLE bp_media
  ADD COLUMN group_key VARCHAR(96) NOT NULL DEFAULT '' AFTER origin_sha,
  ADD COLUMN group_title VARCHAR(300) NOT NULL DEFAULT '' AFTER group_key,
  ADD COLUMN group_order INT UNSIGNED NOT NULL DEFAULT 0 AFTER group_title;
ALTER TABLE bp_structured_evidence
  ADD COLUMN rich_html LONGTEXT NULL AFTER payload_json,
  ADD COLUMN rich_name VARCHAR(500) NULL AFTER rich_html,
  ADD COLUMN rich_sha VARCHAR(64) NULL AFTER rich_name;
