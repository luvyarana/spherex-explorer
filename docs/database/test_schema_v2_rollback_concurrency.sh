#!/usr/bin/env bash
# Concurrency tests for schema_v2_rollback.sql (PR #2 review).
# The rollback refuses when v2-only data exists. Its checks must also see
# rows written by another session that is still in progress when the
# rollback starts; otherwise such a row commits after the checks and is
# dropped with its table or column. This script opens two psql sessions.
#
# Run on a SCRATCH database that has schema.sql and schema_v2_additions.sql
# applied and nothing else: the last case rolls it back to v1. Connection
# settings come from the usual PG* environment variables.
set -euo pipefail
cd "$(dirname "$0")"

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

# Run the rollback while another session holds an open write.
# $1: the other session's SQL (it sleeps 2 s before ending its transaction).
# Prints "committed" or "refused" for the rollback.
rollback_during() {
    psql_q -c "BEGIN; $1" >/dev/null 2>&1 &
    local writer=$!
    sleep 0.5
    local result=refused
    if psql_q -f schema_v2_rollback.sql >/dev/null 2>&1; then result=committed; fi
    wait "$writer" || true
    echo "$result"
}
is_v2() { psql_q -c "SELECT to_regclass('source') IS NOT NULL"; }

# fixture: one observation with no v2 data yet
psql_q -c "INSERT INTO spectral_band(band_name,wavelength_min_um,wavelength_max_um) VALUES ('RC',1,2)" >/dev/null
psql_q -c "INSERT INTO observation(archive_id,band_id,observation_time,ra_center_deg,dec_center_deg,data_product,fits_uri)
           SELECT 'RC_O1', band_id, now(), 1, 1, 'spectral_image', '/d/rc1.fits' FROM spectral_band WHERE band_name='RC'" >/dev/null

# 1. a row inserted into a v2-only table, not yet committed
r=$(rollback_during "INSERT INTO source(ra_deg,dec_deg) VALUES (10,20); SELECT pg_sleep(2); COMMIT;")
check 'uncommitted insert into source: rollback refused' refused "$r"
check 'uncommitted insert into source: schema still v2' t "$(is_v2)"
check 'uncommitted insert into source: the row survived' 1 "$(psql_q -c "SELECT count(*) FROM source")"
psql_q -c "DELETE FROM source" >/dev/null

# 2. a v2 column on a v1 table populated, not yet committed
r=$(rollback_during "UPDATE observation SET sha256=repeat('a',64) WHERE archive_id='RC_O1'; SELECT pg_sleep(2); COMMIT;")
check 'uncommitted v2 column update: rollback refused' refused "$r"
check 'uncommitted v2 column update: the value survived' "$(printf 'a%.0s' {1..64})" \
    "$(psql_q -c "SELECT sha256 FROM observation WHERE archive_id='RC_O1'")"
psql_q -c "UPDATE observation SET sha256=NULL WHERE archive_id='RC_O1'" >/dev/null

# 3. the other session gives up: the rollback waits for it, then proceeds
r=$(rollback_during "INSERT INTO source(ra_deg,dec_deg) VALUES (10,20); SELECT pg_sleep(2); ROLLBACK;")
check 'writer rolled back: rollback committed after waiting' committed "$r"
check 'writer rolled back: schema is v1' f "$(is_v2)"

if ((failures > 0)); then
    echo "TEST SUITE FAILED: $failures rollback concurrency test(s) failed"
    exit 1
fi
echo "rollback concurrency tests: 7 passed, 0 failed"
