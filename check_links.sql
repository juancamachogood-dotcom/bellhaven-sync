-- How many facility links did we see on each page?
SELECT source_url, COUNT(*) AS links
FROM discovered_links
GROUP BY source_url
ORDER BY source_url;

-- How many pages should the detail scraper visit?
SELECT COUNT(DISTINCT facility_url) AS unique_facilities
FROM discovered_links;

-- Which facilities would a directory-only scraper miss?
SELECT facility_url FROM discovered_links
WHERE source_url = 'https://analyst-assessment-production.up.railway.app/'
EXCEPT
SELECT facility_url FROM discovered_links
WHERE source_url LIKE '%/communities%';
