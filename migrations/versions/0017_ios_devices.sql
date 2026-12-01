ALTER TABLE devices
 ADD COLUMN platform text NOT NULL DEFAULT 'android' CHECK(platform IN ('android','ios')),
 ADD COLUMN transport_state text,
 ADD COLUMN device_model text,
 ADD COLUMN os_version text,
 ADD COLUMN automation_state text,
 ADD COLUMN observation_reason text NOT NULL DEFAULT '',
 ADD COLUMN device_capabilities jsonb NOT NULL DEFAULT '[]';
CREATE UNIQUE INDEX one_ios_udid ON devices(serial) WHERE platform='ios';
