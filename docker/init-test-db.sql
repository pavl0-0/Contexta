-- Creates dedicated test database for integration tests on real PostgreSQL 16.
SELECT 'CREATE DATABASE contexta_test OWNER contexta'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'contexta_test')\gexec
