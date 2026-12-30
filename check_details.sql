-- 1. Compare distinct URLs with current facilities and their care links.
SELECT
    (SELECT COUNT(DISTINCT facility_url) FROM discovered_links) AS discovered,
    COUNT(DISTINCT f.facility_id) AS listed_facilities,
    COUNT(DISTINCT fc.offering_id) AS care_types,
    COUNT(fc.offering_id) AS care_links
FROM facilities AS f
LEFT JOIN facility_care_offerings AS fc USING (facility_id)
WHERE f.is_listed = 1;

-- 2. Show one row per care offering for the Findlay example.
SELECT f.facility_id, f.name, f.city, f.state, f.zip, c.offering_id, c.name AS care
FROM facilities AS f
JOIN facility_care_offerings AS fc USING (facility_id)
JOIN care_offerings AS c USING (offering_id)
WHERE f.is_listed = 1 AND f.city = 'Findlay'
ORDER BY c.name;

-- 3. Find every facility with more than one offering.
SELECT f.name, COUNT(*) AS offerings, GROUP_CONCAT(c.name, ' | ') AS care
FROM facilities AS f
JOIN facility_care_offerings AS fc USING (facility_id)
JOIN care_offerings AS c USING (offering_id)
WHERE f.is_listed = 1
GROUP BY f.facility_id
HAVING COUNT(*) > 1
ORDER BY f.name;

-- 4. Both checks should return zero rows.
SELECT DISTINCT d.facility_url AS missing_facility_or_care
FROM discovered_links AS d
LEFT JOIN facilities AS f ON d.facility_url = f.facility_url AND f.is_listed = 1
LEFT JOIN facility_care_offerings AS fc USING (facility_id)
WHERE fc.offering_id IS NULL;

PRAGMA foreign_key_check;
