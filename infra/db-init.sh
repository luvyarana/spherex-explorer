#!/bin/sh
# First start of an empty database: schema v1, then v2, v2.1, v2.2, then the
# SPHEREx detector bands. (The postgres image would run *.sql in name order,
# which puts v2.1 before v2.)
set -eu
for file in schema.sql schema_v2_additions.sql schema_v21_additions.sql \
            schema_v22_additions.sql seed_spectral_bands.sql; do
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
        -f "/schema/$file"
done
