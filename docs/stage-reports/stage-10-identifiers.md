# Stage 10 — Open identifiers foundation (Release 2)

Built 29 December 2026 on `stage/10-identifiers`, per John's Release 2 plan (18 Dec 2026; "start
stage 9" in the plan's own numbering = roadmap Stage 10) and ADR-0028. Release 1 was tagged
`v1.0` the same day (John), with the deploy workflow's `ref` input merged as PR #27.

## What was built

**Pipeline**

- `sources/os_identifiers.py`: `fetch-identifiers` (ONLINE, Actions only) — caches the OS
  Downloads listings for OpenUPRN (S39), OpenUSRN (S40) and LIDS (S41); downloads UPRN (CSV zip)
  and USRN (GeoPackage) to a temporary folder; verifies size and MD5 against the listing; records
  the header/layers actually found (`uprn-schema.json`, `usrn-schema.json` — field names
  confirmed at fetch, never assumed, the S35 candidates pattern); streams the ~40 m UPRN rows in
  1 m-row chunks through a bulk point-in-polygon counter (shapely STRtree, prepared geometries)
  against the full-resolution BFE council boundaries (EPSG:27700, the stores edition, ADR-0020);
  counts USRNs by `point_on_surface` of each line, read in 400 k-feature batches. Commits only
  the listings, schemas and `uprn-/usrn-council-counts.csv` (assigned + unassigned = rows,
  unassigned reported, never redistributed). `--measure-extracts` additionally measures — but
  does not commit — per-council extract sizes (gzipped CSV `uprn,x,y`), evidence for B78.
- `identifiers.py`: `build-identifiers` (OFFLINE) — reconciles the counts against the fetch's
  accounting and the published council list, and writes the `identifiers` family
  (`council-identifier-counts.json` + provenance sidecar validated against the manifest schema)
  and `reports/identifiers-qa-<snapshot>.json` (totals, by-nation sums, unassigned share). NI's
  eleven councils are listed under `notCovered` with the reason, never zero-padded.
- `schemas/identifiers-council-counts.schema.json`; catalogue entries S39–S41;
  `refresh-reference-data.yml` gains the `identifiers` set (skips `fetch-reference`, runs
  `fetch-identifiers --measure-extracts`; job timeout 30 → 90 min; summary and fail-step wired).

**App**

- `identifiers.council_counts` is optional: `useProfile` loads it only when the manifest lists it.
- Profiles gain two KPI cards — "Addressable properties (UPRN)" and "Streets (USRN)" — with full
  provenance (`uprnsIndicator`/`usrnsIndicator`: provenance `derived`, S39/S40, method naming
  point-in-polygon and the identifiers-not-dwellings caveat). States: ready; loading; error;
  family unpublished ("the data refresh has not run yet"); NI ("Pointer … is not an open
  product", P11 — stated, never zeros). Types generated from the schema (`gen:types`).

**Docs**: S39–S41 in `03-DATA-SOURCES.md` (🟡 until G20) with the NI gap row and the OS Open ID
attribution wording (to confirm against the products' copyright files at first fetch); ADR-0028;
roadmap v1.0 (Release 2 = stages 10–13, gates G20–G21, decision log); maintenance cadence row;
CLAUDE.md stage line and commands; backlog B76–B81.

## Commands run and results

- `cd pipeline && uv run pytest` — **153 passed** (whole suite, including the 12 new tests:
  counter accounting, chunked CSV reading with field-candidate rejection, USRN GeoPackage
  counting, checksum-mismatch rejection, incremental rerun without downloads, extract-size
  report; builder reconciliation, stray-council and missing-council rejection, deterministic
  rerun, provenance sidecar content).
- `npm run lint` and `npm test` — pass (exit 0; the three new component tests cover the
  unpublished, published and NI card states against the real manifest plus a synthetic
  identifiers fixture).
- `npm run typecheck` — pass. `npm run gen:types` — `identifiers-council-counts.ts` committed.

## What was NOT verified, and why

- **No real OS data has been fetched.** The build sandbox cannot reach `api.os.uk` (same as HMRC
  and ONS), so the first real run happens on a `data/**` branch with `SET: identifiers`. Until
  then: the actual CSV header and GeoPackage layer names are unconfirmed (the code records what
  it finds and fails loudly on a mismatch); real totals, per-council counts, runtimes within the
  90-minute limit, and extract sizes are unknown; **gate G20 is open**. The recount of three
  councils (one per GB nation) from the raw file happens on that run's output before the counts
  merge to `main`.
- The OS Open ID attribution wording is taken from the Open ID policy as published; the exact
  per-product copyright-file wording is confirmed at first fetch (noted in `03-DATA-SOURCES.md`).
- E2E was not run in this sandbox for this change; the new UI is covered by component tests, and
  the cards' live look joins the existing live-check backlog (B48).
- `expectedCadence` is recorded as `quarterly` (the UPRN product's); USRN publishes monthly — the
  manifest field takes one value, the mixed cadence is in the sidecar notes and maintenance table.

## Open questions

- B76 (NI Pointer licence), B77/G21 (ONSUD for small-area counts), B78 (extract publish decision
  on measured sizes), B79 (LIDS processing), B80 (CompareDialog rows).
- The first `SET: identifiers` branch needs an operator edit of `SNAPSHOT`/`SET` in
  `refresh-reference-data.yml` on that branch, as for every set.

## Addendum — review of 30 December 2026

The first fetch (29 Dec 2026) recorded the OS listings, then stopped at a byte order mark in the UPRN file (fixed in PR #30). A second fetch on 30 December (`data/identifiers-2026-12-30`) succeeded: see below. "Addressable properties" is now "Addressable locations": a UPRN also identifies things that are not properties. See `docs/reviews/2026-12-30-review-stages-9-11.md`.

## Data published, 30 December 2026 (gate G20 cleared)

- **Fetch:** 11 minutes on GitHub Actions, against a 90-minute limit. December 2026 editions: 41,756,118 UPRNs (902 in no council) and 1,773,769 USRNs (12 in no council). No identifier is repeated.
- **Independent recount** (`pipeline/scripts/recount_identifiers.py`, no pipeline code, both files downloaded again): UPRN counts equal in Great Yarmouth (65,613), Manchester (364,013), Glasgow City (505,097) and Cardiff (233,221). USRN counts lie within the least and most they can be in all four.
- **The build now refuses** counts whose recount failed, or was made on another edition or other counts.
- **Figures name the edition** Ordnance Survey gives (December 2026), not the date they were fetched. The UPRN file was extracted by OS on 6 November 2026.
- **Attribution** confirmed from the licence file in each download (`source-licences.json`); the statement about Scottish Local Government was missing and has been added.
- **Extract sizes** (evidence for ADR-0028 and B78): 280,537,894 bytes for all councils, gzipped; the largest is Birmingham, 3,865,503 bytes.
- **A failed run cannot be repaired with GitHub's "Re-run":** it runs the old commit. Push a new `data/**` branch from `main`.

![Great Yarmouth with its UPRN and USRN counts](../reviews/2026-12-30/uprn-1920-great-yarmouth.jpg)
