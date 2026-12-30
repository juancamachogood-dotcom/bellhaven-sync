-- database: ./bellhaven.sqlite3

-- 1. How many distinct accounts and names?
SELECT COUNT(*) AS rows,
       COUNT(DISTINCT account_id) AS ids,
       COUNT(DISTINCT name) AS names
FROM crm_accounts;

-- 2. Which rows have no recorded parent?
-- Company accounts can also have a blank parent.
SELECT status, COUNT(*) AS accounts,
       SUM(parent_id = '') AS no_parent
FROM crm_accounts
GROUP BY status;

-- 3. Which name appears on multiple IDs?
SELECT name, COUNT(*) AS accounts
FROM crm_accounts
GROUP BY name
HAVING COUNT(*) > 1;

-- 4. Compare the two CRM records.
-- Short IDs are for display only.
SELECT substr(account_id, -6) AS id_end,
       billing_street AS street, phone
FROM crm_accounts
WHERE name = 'Bellhaven of Owosso'
ORDER BY account_id;

-- 5. What did the website list in Owosso?
SELECT name, address, zip
FROM facilities
WHERE city = 'Owosso' AND is_listed = 1;
