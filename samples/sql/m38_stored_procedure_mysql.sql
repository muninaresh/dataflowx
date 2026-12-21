-- M38 Stored Procedure transformation: test objects for MySQL 5.7+ / 8 and MariaDB 10.x (run in the database the connection uses; re-runnable).
-- Uses the mysql client's DELIMITER command. The business scenario of the brief (sp_process_customer_account) plus the small procedures the tests use.
DROP TABLE IF EXISTS customer_account_log;
CREATE TABLE customer_account_log (
    log_id INT AUTO_INCREMENT PRIMARY KEY, customer_id INT, process_status VARCHAR(20), account_reference VARCHAR(30),
    account_status VARCHAR(20), processed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP) ENGINE=InnoDB;
DROP TABLE IF EXISTS log_entries;
CREATE TABLE log_entries (entry_id INT AUTO_INCREMENT PRIMARY KEY, msg VARCHAR(200), logged_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP) ENGINE=InnoDB;

DELIMITER //
DROP PROCEDURE IF EXISTS sp_process_customer_account//
CREATE PROCEDURE sp_process_customer_account(
    IN IN_CUSTOMER_ID INT, IN IN_CUSTOMER_NAME VARCHAR(100), IN IN_ACCOUNT_TYPE VARCHAR(20), IN IN_ACCOUNT_BALANCE DECIMAL(14,2),
    OUT OUT_PROCESS_STATUS VARCHAR(20), OUT OUT_PROCESS_MESSAGE VARCHAR(200), OUT OUT_ACCOUNT_REFERENCE VARCHAR(30))
BEGIN
    DECLARE v_acc_status VARCHAR(20) DEFAULT 'REJECTED';
    SET OUT_ACCOUNT_REFERENCE = NULL;
    IF IN_CUSTOMER_ID IS NULL OR IN_CUSTOMER_ID <= 0 THEN
        SET OUT_PROCESS_STATUS = 'REJECTED', OUT_PROCESS_MESSAGE = 'Invalid customer id';
    ELSEIF IN_CUSTOMER_NAME IS NULL OR TRIM(IN_CUSTOMER_NAME) = '' THEN
        SET OUT_PROCESS_STATUS = 'REJECTED', OUT_PROCESS_MESSAGE = 'Customer name is required';
    ELSEIF IN_ACCOUNT_TYPE IS NULL OR UPPER(IN_ACCOUNT_TYPE) NOT IN ('SAVINGS', 'CURRENT', 'PREMIUM') THEN
        SET OUT_PROCESS_STATUS = 'REJECTED', OUT_PROCESS_MESSAGE = CONCAT('Unknown account type ', IFNULL(IN_ACCOUNT_TYPE, 'NULL'));
    ELSEIF IN_ACCOUNT_BALANCE IS NULL OR IN_ACCOUNT_BALANCE < 0 THEN
        SET OUT_PROCESS_STATUS = 'REJECTED', OUT_PROCESS_MESSAGE = 'Balance cannot be negative';
    ELSEIF UPPER(IN_ACCOUNT_TYPE) = 'PREMIUM' AND IN_ACCOUNT_BALANCE < 10000 THEN
        SET OUT_PROCESS_STATUS = 'REVIEW', OUT_PROCESS_MESSAGE = 'Premium accounts need a balance of at least 10000',
            OUT_ACCOUNT_REFERENCE = CONCAT('ACC-PRE-', LPAD(IN_CUSTOMER_ID, 6, '0')), v_acc_status = 'PENDING';
    ELSE
        SET OUT_PROCESS_STATUS = 'OK', OUT_PROCESS_MESSAGE = 'Account processed',
            OUT_ACCOUNT_REFERENCE = CONCAT('ACC-', LEFT(UPPER(IN_ACCOUNT_TYPE), 3), '-', LPAD(IN_CUSTOMER_ID, 6, '0')), v_acc_status = 'ACTIVE';
    END IF;
    INSERT INTO customer_account_log (customer_id, process_status, account_reference, account_status)
    VALUES (IN_CUSTOMER_ID, OUT_PROCESS_STATUS, OUT_ACCOUNT_REFERENCE, v_acc_status);
    -- the result set
    SELECT IN_CUSTOMER_ID AS CUSTOMER_ID, IN_CUSTOMER_NAME AS CUSTOMER_NAME, OUT_ACCOUNT_REFERENCE AS ACCOUNT_REFERENCE,
           v_acc_status AS ACCOUNT_STATUS, NOW() AS PROCESSED_TIMESTAMP;
END//

DROP PROCEDURE IF EXISTS sp_adjust_balance//
CREATE PROCEDURE sp_adjust_balance(INOUT p_balance DECIMAL(14,2), IN p_delta DECIMAL(14,2))
BEGIN SET p_balance = IFNULL(p_balance, 0) + IFNULL(p_delta, 0); END//

DROP FUNCTION IF EXISTS fn_add_tax//
CREATE FUNCTION fn_add_tax(p_amount DECIMAL(14,2), p_rate DECIMAL(6,2)) RETURNS DECIMAL(14,2) DETERMINISTIC
BEGIN RETURN ROUND(p_amount * (1 + p_rate / 100), 2); END//

DROP PROCEDURE IF EXISTS sp_two_result_sets//
CREATE PROCEDURE sp_two_result_sets(IN p_n INT)
BEGIN
    SELECT p_n AS N, 'first' AS WHICH;
    SELECT p_n * 2 AS N2, 'second' AS WHICH2, 'extra' AS EXTRA;
END//

DROP PROCEDURE IF EXISTS sp_write_log//
CREATE PROCEDURE sp_write_log(IN p_msg VARCHAR(200)) BEGIN INSERT INTO log_entries (msg) VALUES (p_msg); END//

DROP PROCEDURE IF EXISTS sp_fail_if_negative//
CREATE PROCEDURE sp_fail_if_negative(IN p_value INT)
BEGIN
    INSERT INTO log_entries (msg) VALUES (CONCAT('before-fail ', IFNULL(p_value, 'NULL')));
    IF p_value < 0 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'negative value not allowed'; END IF;
END//

DROP PROCEDURE IF EXISTS sp_sleep//
CREATE PROCEDURE sp_sleep(IN p_seconds DECIMAL(6,2)) BEGIN DO SLEEP(p_seconds); END//

DROP PROCEDURE IF EXISTS sp_no_args//
CREATE PROCEDURE sp_no_args() BEGIN INSERT INTO log_entries (msg) VALUES ('no-args'); END//

DROP PROCEDURE IF EXISTS sp_restricted//
CREATE PROCEDURE sp_restricted() SQL SECURITY DEFINER BEGIN INSERT INTO log_entries (msg) VALUES ('restricted'); END//
DELIMITER ;
