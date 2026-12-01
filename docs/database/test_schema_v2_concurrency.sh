#!/usr/bin/env bash
# Concurrency tests for schema_v2_additions.sql (PR #2 review).
# A residual must sit on a difference_fits or significance_fits artifact.
# A trigger cannot guarantee that when a residual insert and an artifact
# retype run in two transactions at the same time; the composite foreign
# key can. This script opens two psql sessions and runs both orderings.
#
# Run on a scratch database that already has schema.sql and
# schema_v2_additions.sql applied. Connection settings come from the usual
# PG* environment variables (PGHOST, PGPORT, PGUSER, PGDATABASE).
set -euo pipefail

psql_q() { psql -X -q -tA -v ON_ERROR_STOP=1 "$@"; }

failures=0
check() { # name, expected, actual
    if [[ "$2" == "$3" ]]; then
        echo "PASS $1"
    else
        echo "FAIL $1 (expected '$2', got '$3')"
        failures=$((failures + 1))
    fi
}

# fixture: one job, two difference artifacts (one per ordering)
job=$(psql_q -c "INSERT INTO comparison_job(parameters) VALUES ('{\"conc\":1}') RETURNING job_id")
art1=$(psql_q -c "INSERT INTO processing_artifact(job_id,artifact_type,storage_uri) VALUES ($job,'difference_fits','/o/conc1.fits') RETURNING artifact_id")
art2=$(psql_q -c "INSERT INTO processing_artifact(job_id,artifact_type,storage_uri) VALUES ($job,'difference_fits','/o/conc2.fits') RETURNING artifact_id")

insert_residual() { # artifact_id
    echo "INSERT INTO difference_residual(artifact_id,job_id,artifact_type,x_pixel,y_pixel,peak_z,npix)
          VALUES ($1,$job,'difference_fits',7,7,6,4);"
}
retype() { # artifact_id
    echo "UPDATE processing_artifact SET artifact_type='run_manifest' WHERE artifact_id=$1;"
}
bad_rows() { # artifact_id: residuals left on a non-difference artifact
    psql_q -c "SELECT count(*) FROM difference_residual r JOIN processing_artifact a USING (artifact_id)
               WHERE a.artifact_id=$1 AND a.artifact_type NOT IN ('difference_fits','significance_fits')"
}

# Ordering 1: the retype holds its transaction open while the residual is inserted.
psql_q -c "BEGIN; $(retype "$art1") SELECT pg_sleep(2); COMMIT;" >/dev/null &
first=$!
sleep 0.5
if psql_q -c "$(insert_residual "$art1")" >/dev/null 2>&1; then second=ok; else second=refused; fi
wait "$first" && first_rc=ok || first_rc=refused
check 'retype first: the retype commits' ok "$first_rc"
check 'retype first: the concurrent residual insert is refused' refused "$second"
check 'retype first: no residual on a non-difference artifact' 0 "$(bad_rows "$art1")"

# Ordering 2: the residual insert holds its transaction open while the artifact is retyped.
psql_q -c "BEGIN; $(insert_residual "$art2") SELECT pg_sleep(2); COMMIT;" >/dev/null &
first=$!
sleep 0.5
if psql_q -c "$(retype "$art2")" >/dev/null 2>&1; then second=ok; else second=refused; fi
wait "$first" && first_rc=ok || first_rc=refused
check 'insert first: the residual insert commits' ok "$first_rc"
check 'insert first: the concurrent retype is refused' refused "$second"
check 'insert first: no residual on a non-difference artifact' 0 "$(bad_rows "$art2")"

# clean up the fixture (cascades to artifacts and residuals)
psql_q -c "DELETE FROM comparison_job WHERE job_id=$job" >/dev/null

if ((failures > 0)); then
    echo "TEST SUITE FAILED: $failures concurrency test(s) failed"
    exit 1
fi
echo "concurrency tests: 6 passed, 0 failed"
