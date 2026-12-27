-- M46 validation script
SELECT city, count(*) AS customers, sum(credit_limit) AS credit
FROM m46_customer_test
GROUP BY city
ORDER BY city;
