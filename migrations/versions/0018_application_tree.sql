-- Grouping belongs to the case container; immutable JSON and attempt snapshots are untouched.
ALTER TABLE catalog_entries DROP CONSTRAINT catalog_entries_kind_check;
ALTER TABLE catalog_entries DROP CONSTRAINT catalog_entries_check;
ALTER TABLE catalog_entries ADD COLUMN app_id uuid REFERENCES catalog_entries(id);
ALTER TABLE catalog_entries ADD COLUMN position integer NOT NULL DEFAULT 0;
DO $$
DECLARE fallback_name text := '待整理应用'; suffix integer := 0;
BEGIN
 WHILE EXISTS(SELECT 1 FROM catalog_entries WHERE kind='application' AND lower(name)=lower(fallback_name)) LOOP
  suffix := suffix + 1;
  fallback_name := '待整理应用（迁移 ' || suffix || '）';
 END LOOP;
 INSERT INTO catalog_entries(id,kind,name,description) VALUES
 ('00000000-0000-0000-0000-000000001801','application',fallback_name,'旧用例未明确所属应用，请按实际产品整理');
END $$;
DROP INDEX unique_catalog_name;
UPDATE catalog_entries SET app_id=parent_id,parent_id=NULL,kind='module' WHERE kind='app_module';
UPDATE catalog_entries SET app_id='00000000-0000-0000-0000-000000001801',kind='module' WHERE kind='system_module';
CREATE UNIQUE INDEX unique_catalog_name ON catalog_entries(kind,
 coalesce(app_id,'00000000-0000-0000-0000-000000000000'::uuid),
 coalesce(parent_id,'00000000-0000-0000-0000-000000000000'::uuid),lower(name));
ALTER TABLE catalog_entries ADD CHECK(kind IN ('module','app_version','application','android_version','ios_version','device_model','chip_platform'));
ALTER TABLE catalog_entries ADD CHECK(
 (kind='module' AND app_id IS NOT NULL) OR
 (kind='app_version' AND parent_id IS NOT NULL AND app_id IS NULL) OR
 (kind NOT IN ('module','app_version') AND parent_id IS NULL AND app_id IS NULL));
ALTER TABLE catalog_entries ADD CHECK(parent_id IS DISTINCT FROM id);
ALTER TABLE cases ADD COLUMN app_id uuid REFERENCES catalog_entries(id);
ALTER TABLE cases ADD COLUMN module_id uuid REFERENCES catalog_entries(id);
ALTER TABLE cases ADD COLUMN organization_revision integer NOT NULL DEFAULT 1;
UPDATE cases c SET
 app_id=coalesce((SELECT e.id FROM catalog_entries e WHERE e.id::text=v.content->>'app_id' AND e.kind='application'),
                (SELECT e.app_id FROM catalog_entries e WHERE e.id::text=v.content->>'module_id' AND e.kind='module'),
                '00000000-0000-0000-0000-000000001801'::uuid),
 module_id=(SELECT e.id FROM catalog_entries e WHERE e.id::text=v.content->>'module_id' AND e.kind='module')
 FROM (SELECT DISTINCT ON(case_id) case_id,content FROM case_versions ORDER BY case_id,created_at DESC,id DESC) v
 WHERE v.case_id=c.id;
UPDATE cases SET app_id='00000000-0000-0000-0000-000000001801' WHERE app_id IS NULL;
ALTER TABLE cases ALTER COLUMN app_id SET NOT NULL;
ALTER TABLE cases ALTER COLUMN app_id SET DEFAULT '00000000-0000-0000-0000-000000001801';
CREATE INDEX cases_organization ON cases(app_id,module_id);
CREATE INDEX module_children ON catalog_entries(app_id,parent_id) WHERE kind='module';
