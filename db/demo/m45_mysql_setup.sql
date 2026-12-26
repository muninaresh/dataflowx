-- M45 TEST DATA (not production): source table for M45_AI_BUILDER_CUSTOMER_LOAD. Re-runnable; touches only dfx_mysql_demo.customers.
--   docker compose exec -T mysql mysql -uroot -pdev_root_password_change_me < db/demo/m45_mysql_setup.sql
CREATE DATABASE IF NOT EXISTS dfx_mysql_demo CHARACTER SET utf8mb4;
CREATE USER IF NOT EXISTS 'dfx_demo_user'@'%' IDENTIFIED BY 'demo_password_mysql';
USE dfx_mysql_demo;
DROP TABLE IF EXISTS customers;
CREATE TABLE customers (CUSTOMER_ID INT NULL, CUSTOMER_NAME VARCHAR(100), ACTIVE_FLAG CHAR(1), DATE_OF_BIRTH DATE) ENGINE=InnoDB;
INSERT INTO customers VALUES (1,'Alice Rao','Y','1990-03-15'), (2,'Bob Khan','Y','1985-11-02'), (3,'Carol Dsouza','N','1979-06-30'),
    (NULL,'No Id','Y','2000-01-01'), (4,'Dinesh Kumar','Y','2001-09-09'), (5,'Esha Patel','Y',NULL);
GRANT SELECT, INSERT, UPDATE, DELETE ON dfx_mysql_demo.* TO 'dfx_demo_user'@'%';
