-- database: ./bellhaven.sqlite3

-- 1. Find the local ID for Findlay.
SELECT facility_id, name, city, state, zip
FROM facilities
WHERE city = 'Findlay' AND is_listed = 1;

-- 2. Follow that ID to its care links.
-- Use the ID from step 1 if yours differs.
SELECT facility_id, offering_id
FROM facility_care_offerings
WHERE facility_id = 8;

-- 3. Look up the care labels.
SELECT offering_id, name FROM care_offerings;

-- 4. Put those three tables together.
SELECT f.facility_id, f.city,
       c.offering_id, c.name AS care
FROM facilities AS f
JOIN facility_care_offerings AS fc
  ON fc.facility_id = f.facility_id
JOIN care_offerings AS c
  ON c.offering_id = fc.offering_id
WHERE f.city = 'Findlay' AND f.is_listed = 1;

-- 5. How many places vs. care links?
SELECT COUNT(DISTINCT f.facility_id) AS places,
       COUNT(*) AS care_links
FROM facilities AS f
JOIN facility_care_offerings AS fc
  ON fc.facility_id = f.facility_id
WHERE f.is_listed = 1;

-- 6. Where did we find Findlay's link?
SELECT d.source_url
FROM discovered_links AS d
JOIN facilities AS f USING (facility_url)
WHERE f.city = 'Findlay';
