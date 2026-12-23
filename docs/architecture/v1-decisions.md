# Classical V1 decisions

Recorded on 24 December 2026. These decisions settle the places where the
code and Implementation Plan v1.3 disagree, or where the plan leaves a choice
open. They apply to the Classical V1 release. A later change needs a new
entry here with its reason.

## D1. Jobs run on PostgreSQL, and the schema stays in SQL files

**Decision.** PostgreSQL is the job queue. Workers claim jobs with
`FOR UPDATE SKIP LOCKED`, hold a lease while they work, and publish only
while the lease is still theirs (Task 31, `ingest_worker.py`). There is no
Celery or Redis. Schema changes stay as versioned SQL files in
`docs/database/`, so there is no SQLAlchemy or Alembic.

**Why.** Both already exist and are tested in CI. PostgreSQL holds the
authoritative job state anyway, so a broker would add a second copy of that
state, plus one more service to run, monitor and back up. The SQL files are
tested on every push in both directions: upgrade on filled databases, and
rollback.

**What changes in the plan.**

- Section 1.4: Celery, Redis, SQLAlchemy and Alembic are not part of V1.
- Appendix A: `GET /v1/health` checks PostgreSQL and a connected worker.
  It does not check Redis.
- Task 31 and A27: a "broker outage" is a PostgreSQL outage. Dispatch is
  the claim query.
- Reproject, OpenCV, Matplotlib and Plotly.js are not used either. Task 13
  resamples with its own bilinear code, and the web app draws its plots on a
  canvas.

**Revisit if** the queue outgrows one database, or a job needs scheduling
or chaining that the claim query cannot express.

## D2. Difference imaging runs only where every gate passes

**Decision.** A comparison job starts with the A1 suitability check.
Difference imaging runs only when A1 allows it and the pair then passes
alignment (A11), PSF matching (Task 14), the blank-sky noise check
(Task 16) and the tail check (Task 17). Otherwise the job falls back to
direct tracking and records which gate failed. V1 ships as the plan's
conditional beta (section 6.A). Browsing, direct tracking and measurements
are enabled. Difference significance is reported as unavailable wherever its
gates fail.

**Why.** Every DR1 pair checked for the release fails a gate (Task 36). The
Ophelia pairs fail A1 on passband mismatch. The December M101 pairs fail on
alignment, PSF matching or coverage. Showing significance for them would
present an unvalidated residual as a result, which section 6.A lists as a
NO GO condition.

**Revisit if** a pair passes every gate on the release revision. Its
evidence then goes into the Task 36 record, and pairs like it run in
difference mode.

## D3. The section 6 starting thresholds are the V1 release thresholds

**Decision.** The quantitative criteria in plan section 6 are the V1 release
gates, unchanged. For each gate, the Task 36 record keeps the commit SHA,
input archive IDs and SHA-256 values, the command, the configuration and the
outcome. The project owner signs off on each one.

| Gate | V1 threshold |
| --- | --- |
| Data contract | Every product family used in V1 has a contract fixture; no unresolved critical field for units, time, WCS, quality mask or uncertainty |
| Provenance | Every sampled derived product resolves to input hashes, archive IDs, parameters, package version and Git SHA |
| WCS and alignment | Held-out stars: median residual at most 0.10 pixel and p95 at most 0.25 pixel |
| Photometry | Injected isolated sources: absolute median flux bias at most 2%, p95 at most 5% |
| Significance | Blank sky: \|median(Z)\| at most 0.10, with dispersion and both tail rates inside tolerances declared before the run |
| Detection | At the reference SNR, at least 90% of injections recovered and at most 5% false positives |
| Artifact control | Every known critical artifact class carries a visible flag |
| API | Contract, auth and health tests pass; p95 metadata response under 1 s at the declared load |
| Viewer | p95 cached preview under 500 ms; no critical accessibility violation |
| Reliability | Restore drill meets the documented recovery targets; rollback completes in its target time; no open critical security finding |
| Governance | Archive attribution, privacy, support ownership and the recovery runbook are written down and approved |

**Why.** The plan calls these starting gates, to be finalised from
simulations. Nothing measured since gives a reason to change them, and fixing
them before the release run stops thresholds from moving after the results
are known.

**Revisit if** a SPHEREx-specific study shows that a gate cannot be met for
a physical reason, for example the undersampled PSF. A change needs a written
reason here before the release run, never after it.
