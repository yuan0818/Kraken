ALTER TABLE devices ADD COLUMN browser_headless boolean;
UPDATE devices SET browser_headless=true WHERE platform='browser';
ALTER TABLE devices ADD CONSTRAINT devices_browser_mode_check CHECK ((platform='browser' AND browser_headless IS NOT NULL) OR (platform<>'browser' AND browser_headless IS NULL));
