-- Demo source and target tables for trying the MySQL connector. Safe to re-run: it resets both tables.
-- Dedicated database: nothing outside dfx_mysql_demo is touched.
-- Run as a MySQL administrator, e.g.:  mysql -h 127.0.0.1 -u root -p < db/demo/mysql_setup_demo.sql
-- (docker compose --profile mysql up -d mysql  loads this file automatically on first start.)
CREATE DATABASE IF NOT EXISTS dfx_mysql_demo CHARACTER SET utf8mb4;
USE dfx_mysql_demo;

DROP TABLE IF EXISTS customers_src;
CREATE TABLE customers_src (
    customer_id   INT NOT NULL PRIMARY KEY,
    customer_name VARCHAR(100) NOT NULL,
    status        VARCHAR(20)  NOT NULL,
    balance       DECIMAL(12,2),
    signup_date   DATE NOT NULL,
    is_vip        TINYINT(1) NOT NULL DEFAULT 0,
    updated_at    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;
INSERT INTO customers_src (customer_id, customer_name, status, balance, signup_date, is_vip) VALUES
 (1, 'alice rao',     'ACTIVE',   15000.50, '2024-01-15', 1),
 (2, '  bob khan ',   'ACTIVE',     800.00, '2024-02-01', 0),
 (3, 'carol dsouza',  'INACTIVE', 22000.00, '2023-11-30', 0),
 (4, 'dinesh kumar',  'ACTIVE',    3000.00, '2024-03-10', 0),
 (5, 'esha patel',    'ACTIVE',    5200.75, '2024-04-22', 0),
 (6, 'farhan ali',    'ACTIVE',        NULL, '2024-05-05', 0),
 (7, 'gita menon',    'ACTIVE',   10000.00, '2024-06-18', 1),
 (8, 'hari om',       'ACTIVE',    1200.00, '2024-07-01', 0);

DROP TABLE IF EXISTS customers_dim;
CREATE TABLE customers_dim (
    customer_id   INT NOT NULL PRIMARY KEY,
    customer_name VARCHAR(100) NOT NULL,
    balance       DECIMAL(12,2),
    tier          VARCHAR(20),
    signup_date   DATE,
    loaded_at     TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- Users: one that can read and write the demo database, one that can only read it (for permission tests).
-- Passwords are for local development only.
CREATE USER IF NOT EXISTS 'dfx_demo_user'@'%' IDENTIFIED BY 'demo_password_mysql';
GRANT SELECT, INSERT, UPDATE, DELETE ON dfx_mysql_demo.* TO 'dfx_demo_user'@'%';
CREATE USER IF NOT EXISTS 'dfx_readonly'@'%' IDENTIFIED BY 'readonly_password_mysql';
GRANT SELECT ON dfx_mysql_demo.* TO 'dfx_readonly'@'%';
