-- 0014 已给 bp_templates 增加 role/content_json。本迁移只补采购格式模板的用途
-- 标记（兼容迁移前已存在的模板）以及目录实际采用的格式模板 id。
UPDATE bp_templates
SET role='format'
WHERE role='reference'
  AND (original_name LIKE '%技术文件格式%'
       OR original_name LIKE '%技术文件模板%'
       OR original_name LIKE '%技术标格式%'
       OR original_name LIKE '%投标文件格式%');

-- Record the source format template actually used for each outline, so an
-- export can preserve the exact document instead of guessing from its name.
ALTER TABLE bp_projects
  ADD COLUMN outline_format_template_id BIGINT NULL AFTER stage;
