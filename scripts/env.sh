#!/bin/sh
export PGHOST=127.0.0.1
export PGPORT=55889
export PGUSER=postgres
export PGPASSWORD=maplesecret
export PGDATABASE=qa_2589
export PIC_TEST_DSN=postgresql+psycopg://postgres:maplesecret@127.0.0.1:55889/qa_2589
export SAI_OBJECT_ROOT=$PWD/.objects
export SAI_STAGING_ROOT=$PWD/.staging
