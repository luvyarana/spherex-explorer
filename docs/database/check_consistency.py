#!/usr/bin/env python3
"""
SPHEREx Explorer — Schema & Mermaid Consistency Checker
Validates structural agreement between SPHEREx_ER.mmd and the database catalog
(or statically against schema.sql in offline/static mode).
"""

import argparse
import os
import re
import subprocess
import sys


def parse_mermaid(mmd_path):
    if not os.path.exists(mmd_path):
        raise FileNotFoundError(f"Mermaid file not found at: {mmd_path}")
    with open(mmd_path, encoding="utf-8") as f:
        mmd = f.read()

    ents = {}
    for m in re.finditer(r"^\s{4}([A-Z_]+)\s*\{\n(.*?)^\s{4}\}", mmd, re.S | re.M):
        cols = {}
        for line in m.group(2).strip().splitlines():
            line = line.strip()
            if not line or line.startswith("%%"):
                continue
            # type (optionally an array such as double[]), name, then PK/FK/UK markers
            attribute = r"\s*(\w+(?:\[\])?)\s+(\w+)(?:\s+((?:PK|FK|UK)(?:,\s*(?:PK|FK|UK))*))?"
            t = re.match(attribute, line)
            if t:
                keys = set(re.split(r",\s*", t.group(3))) if t.group(3) else set()
                cols[t.group(2)] = (t.group(1), keys)
        ents[m.group(1).lower()] = cols
    return ents


def parse_schema_sql_statically(sql_path):
    if not os.path.exists(sql_path):
        raise FileNotFoundError(f"SQL file not found at: {sql_path}")
    with open(sql_path, encoding="utf-8") as f:
        sql = f.read()

    # Strip block comments and line comments
    sql_clean = re.sub(r"/\*.*?\*/", "", sql, flags=re.S)
    lines = [re.sub(r"--.*$", "", line).rstrip() for line in sql_clean.splitlines()]
    sql_no_comments = "\n".join(lines)

    t_blocks = re.findall(r"CREATE TABLE (\w+)\s*\((.*?)\n\);", sql_no_comments, re.S)
    db = {}
    pk = {}
    fk = {}
    uk = {}

    for tname, body in t_blocks:
        cols = {}
        pks = set()
        fks = set()
        uks = set()

        tokens = []
        depth = 0
        start = 0
        for i, c in enumerate(body):
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            elif c == "," and depth == 0:
                tokens.append(body[start:i].strip())
                start = i + 1
        tokens.append(body[start:].strip())

        for tok in tokens:
            tok = " ".join(tok.split())
            if not tok:
                continue
            if re.match(r"^(CONSTRAINT\s+\w+\s+)?PRIMARY KEY", tok, re.I):
                m = re.search(r"PRIMARY KEY\s*\((.*?)\)", tok, re.I)
                if m:
                    for c in m.group(1).split(","):
                        pks.add(c.strip())
            elif re.match(r"^(CONSTRAINT\s+\w+\s+)?FOREIGN KEY", tok, re.I):
                m = re.search(r"FOREIGN KEY\s*\((.*?)\)", tok, re.I)
                if m:
                    for c in m.group(1).split(","):
                        fks.add(c.strip())
            elif re.match(r"^(CONSTRAINT\s+\w+\s+)?UNIQUE", tok, re.I):
                m = re.search(r"UNIQUE\s*\((.*?)\)", tok, re.I)
                if m:
                    cols_u = [c.strip() for c in m.group(1).split(",")]
                    if len(cols_u) == 1:
                        uks.add(cols_u[0])
            elif re.match(r"^(CONSTRAINT\s+\w+\s+)?CHECK", tok, re.I):
                continue
            else:
                m = re.match(r"^(\w+)\s+([a-zA-Z0-9_ ]+)", tok)
                if m:
                    cname = m.group(1)
                    rest = m.group(2).lower()
                    ty = None
                    for full_t, short_t in [
                        ("timestamp with time zone", "timestamptz"),
                        ("double precision", "double"),
                        ("integer", "int"),
                        ("bigint", "bigint"),
                        ("timestamptz", "timestamptz"),
                        ("text", "text"),
                        ("jsonb", "jsonb"),
                        ("polygon", "polygon"),
                    ]:
                        if full_t in rest:
                            ty = short_t
                            break
                    cols[cname] = ty
                    if "primary key" in tok.lower():
                        pks.add(cname)
                    if "references" in tok.lower():
                        fks.add(cname)
                    if "unique" in tok.lower():
                        uks.add(cname)

        db[tname] = cols
        pk[tname] = pks
        fk[tname] = fks
        uk[tname] = uks

    return db, pk, fk, uk


def query_postgres_catalog(host, port, user, dbname):
    cmd_base = ["psql"]
    if host:
        cmd_base.extend(["-h", host])
    if port:
        cmd_base.extend(["-p", str(port)])
    if user:
        cmd_base.extend(["-U", user])
    if dbname:
        cmd_base.extend(["-d", dbname])
    cmd_base.extend(["-Atc"])

    def run_q(sql):
        res = subprocess.run(cmd_base + [sql], capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"psql query failed: {res.stderr.strip()}")
        return res.stdout.strip().splitlines()

    tmap = {
        "integer": "int",
        "bigint": "bigint",
        "text": "text",
        "double precision": "double",
        "timestamp with time zone": "timestamptz",
        "jsonb": "jsonb",
        "polygon": "polygon",
    }

    db = {}
    for r in run_q(
        "SELECT table_name, column_name, data_type, udt_name FROM information_schema.columns "
        "WHERE table_schema='public' AND table_name NOT IN ('detection_significance') "
        "ORDER BY table_name, ordinal_position"
    ):
        if not r:
            continue
        t, c, d, udt = r.split("|")
        if d == "ARRAY":  # e.g. double precision[] has udt_name _float8
            element = {"_float8": "double", "_int4": "int", "_int8": "bigint", "_text": "text"}
            db.setdefault(t, {})[c] = element.get(udt, udt) + "[]"
        else:
            db.setdefault(t, {})[c] = tmap.get(d, d)

    pk = {}
    for r in run_q(
        "SELECT tc.table_name, kcu.column_name FROM information_schema.table_constraints tc "
        "JOIN information_schema.key_column_usage kcu USING (constraint_name, table_schema) "
        "WHERE tc.constraint_type='PRIMARY KEY' AND tc.table_schema='public'"
    ):
        if not r:
            continue
        t, c = r.split("|")
        pk.setdefault(t, set()).add(c)

    fkcols = {}
    for r in run_q(
        "SELECT cl.relname, a.attname FROM pg_constraint c "
        "JOIN pg_class cl ON cl.oid=c.conrelid "
        "JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=ANY(c.conkey) "
        "WHERE c.contype='f'"
    ):
        if not r:
            continue
        t, c = r.split("|")
        fkcols.setdefault(t, set()).add(c)

    # A column is UK only when a UNIQUE constraint covers that column alone, as in
    # the static parser and the Mermaid diagram. Columns of a multi-column UNIQUE
    # (such as uq_input_job_order) are not each unique on their own.
    ukcols = {}
    for r in run_q(
        "SELECT cl.relname, a.attname FROM pg_constraint c "
        "JOIN pg_class cl ON cl.oid=c.conrelid "
        "JOIN pg_namespace n ON n.oid=cl.relnamespace "
        "JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=c.conkey[1] "
        "WHERE c.contype='u' AND cardinality(c.conkey)=1 AND n.nspname='public'"
    ):
        if not r:
            continue
        t, c = r.split("|")
        ukcols.setdefault(t, set()).add(c)

    return db, pk, fkcols, ukcols


def main():
    parser = argparse.ArgumentParser(
        description="Check consistency between SPHEREx Mermaid ER and SQL schema/catalog"
    )
    parser.add_argument(
        "--static",
        action="store_true",
        help="Perform offline static analysis against schema.sql (no database required)",
    )
    parser.add_argument(
        "--host", default=os.environ.get("PGHOST"), help="PostgreSQL host / socket path"
    )
    parser.add_argument("--port", default=os.environ.get("PGPORT", "5432"), help="PostgreSQL port")
    parser.add_argument(
        "--user", default=os.environ.get("PGUSER", os.environ.get("USER")), help="PostgreSQL user"
    )
    parser.add_argument(
        "--dbname",
        default=os.environ.get("PGDATABASE", "postgres"),
        help="PostgreSQL database name",
    )
    parser.add_argument(
        "--mmd",
        default="SPHEREx_ER.mmd",
        help="Mermaid diagram to check (default: the v1 diagram). Use SPHEREx_ER_v2.mmd "
        "against a live v2 database; --static reads schema.sql only, so it checks v1.",
    )
    args = parser.parse_args()

    base_dir = os.path.dirname(os.path.abspath(__file__))
    mmd_path = os.path.join(base_dir, args.mmd)
    sql_path = os.path.join(base_dir, "schema.sql")
    if args.static and args.mmd != "SPHEREx_ER.mmd":
        print("ERROR: --static checks schema.sql (v1) only; check other diagrams live.")
        sys.exit(2)

    try:
        ents = parse_mermaid(mmd_path)
    except Exception as e:
        print(f"ERROR: Failed to parse Mermaid file: {e}", file=sys.stderr)
        sys.exit(1)

    # Determine mode: live DB or static fallback
    if args.static:
        mode_str = "Static schema.sql analysis"
        try:
            db, pk, fkcols, ukcols = parse_schema_sql_statically(sql_path)
        except Exception as e:
            print(f"ERROR: Static parsing of schema.sql failed: {e}", file=sys.stderr)
            sys.exit(1)
    else:
        # Check if psql is available
        which_psql = subprocess.run(["which", "psql"], capture_output=True, text=True)
        if which_psql.returncode != 0:
            print(
                "INFO: 'psql' client not found in PATH; "
                "falling back to static schema.sql validation."
            )
            mode_str = "Static schema.sql analysis (fallback)"
            try:
                db, pk, fkcols, ukcols = parse_schema_sql_statically(sql_path)
            except Exception as e:
                print(f"ERROR: Static parsing failed: {e}", file=sys.stderr)
                sys.exit(1)
        else:
            mode_str = (
                f"Live PostgreSQL catalog query ({args.host or 'local'}:{args.port}/{args.dbname})"
            )
            try:
                db, pk, fkcols, ukcols = query_postgres_catalog(
                    args.host, args.port, args.user, args.dbname
                )
            except Exception as e:
                print(f"WARNING: PostgreSQL connection failed: {e}")
                print("Falling back to static schema.sql validation...")
                mode_str = "Static schema.sql analysis (fallback after DB error)"
                db, pk, fkcols, ukcols = parse_schema_sql_statically(sql_path)

    errs = []
    if set(ents) != set(db):
        errs.append(f"Table sets differ: Mermaid={set(ents) - set(db)}, DB={set(db) - set(ents)}")

    for t, cols in ents.items():
        if t not in db:
            continue
        if list(cols) != list(db[t]):
            errs.append(f"{t}: column list/order differs. Mermaid={list(cols)} vs DB={list(db[t])}")
        for c, (ty, keys) in cols.items():
            db_type = db[t].get(c)
            if db_type != ty:
                errs.append(f"{t}.{c}: data type mismatch (Mermaid={ty}, DB={db_type})")
            if ("PK" in keys) != (c in pk.get(t, set())):
                errs.append(
                    f"{t}.{c}: PK mismatch (Mermaid={'PK' in keys}, DB={c in pk.get(t, set())})"
                )
            if ("FK" in keys) != (c in fkcols.get(t, set())):
                errs.append(
                    f"{t}.{c}: FK mismatch (Mermaid={'FK' in keys}, DB={c in fkcols.get(t, set())})"
                )
            if ("UK" in keys) != (c in ukcols.get(t, set())):
                errs.append(
                    f"{t}.{c}: UK mismatch (Mermaid={'UK' in keys}, DB={c in ukcols.get(t, set())})"
                )

    print(f"Mode: {mode_str}")
    print(f"Entities checked: {len(ents)} tables, {sum(len(c) for c in ents.values())} columns")
    if not errs:
        print(
            "RESULT: CONSISTENT "
            "(0 discrepancies found across tables, columns, types, PK, FK, and UK)"
        )
        sys.exit(0)
    else:
        print(f"RESULT: MISMATCH ({len(errs)} discrepancy/discrepancies found):")
        for e in errs:
            print(f"  - {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
