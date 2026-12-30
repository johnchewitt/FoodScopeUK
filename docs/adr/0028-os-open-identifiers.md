# ADR-0028 — OS Open Identifiers: derived commits, council counts, extracts deferred

- Status: Accepted (Release 2, Stage 10)
- Date: 2026-12-29

## Context

Release 2 (John's plan, 18 Dec 2026, amended 29 Dec 2026) brings GeoPlace's open identifiers into
FOODSCOPE UK: OS Open UPRN (S39, every addressable location in Great Britain, about 40 million
points), OS Open USRN (S40, every street, about 1.6 million lines) and OS Open Linked Identifiers
(S41, the UPRN↔USRN↔TOID relationships). Local authorities run on these identifiers, and OS and
GeoPlace will promote the app to them only if it uses them correctly.

Three constraints shape the design:

1. **The files cannot be committed.** OS Open UPRN's CSV zip is hundreds of MB and the USRN
   GeoPackage about 216 MB; GitHub refuses files over 100 MB and the repository and Pages budgets
   are finite. The raw-responses-committed rule (ADR-0016) cannot apply as written — the
   precedent is OS Open Roads (S35): download on Actions, verify checksums, commit only derived,
   deterministic outputs with the source's size and MD5 recorded.
2. **The sandbox cannot reach api.os.uk**, so everything online runs in
   `refresh-reference-data.yml` (`SET: identifiers`) and everything after it runs offline from
   the committed derivations — the same split as HMRC (ADR-0016) and ONS.
3. **Small-area assignment is not yet verifiable.** Full GB small-area *boundaries* are not in the
   raw cache (Stage 7 committed centroids, S15–S18). ONSUD (the ONS UPRN Directory) would map
   UPRN→small area directly, but its coverage and licence are unverified (gate G21) — and
   inventing an assignment is out of the question.

## Decision

- **Commit derivations, not sources** (the S35 pattern): `fetch-identifiers` downloads each file
  to a temporary folder, checks size and MD5 against the OS Downloads listing, records the header
  or layers it actually finds (`uprn-schema.json`, `usrn-schema.json` — field names are confirmed
  at fetch, never assumed), and commits only per-council counts with full accounting (assigned +
  unassigned = rows; unassigned is reported, never redistributed).
- **Council counts now; small-area counts behind G21.** UPRNs and USRNs are assigned
  point-in-polygon against the full-resolution BFE council boundaries in EPSG:27700 — the same
  edition and method family that assigns stores (ADR-0020). Small-area UPRN counts wait for ONSUD
  verification; nothing ships meanwhile.
- **USRN assignment is by a point on the line** (`shapely.point_on_surface`): one street, one
  council, stated with the figure. Splitting street lengths across councils would claim a
  precision the simplified open geometry does not support.
- **Per-council UPRN extracts are designed but not published.** The format is fixed — gzipped CSV
  `uprn,x,y` (EPSG:27700, whole metres), one file per council, loaded on demand like the deep
  profiles — and the fetch can measure every council's extract size (`--measure-extracts`,
  committed as `extract-size-report.json`). Whether the extracts fit the repository and Pages
  budgets is decided on that evidence when the stage that needs them (Scenario E, council
  uploads) is built, not guessed now.
- **OS Open Linked Identifiers is recorded, not processed.** Its listing, licence and cadence are
  cached and on the Evidence page; the relationship files are processed by the stage that
  consumes them.
- **The app treats the family as optional.** Profiles show "Addressable properties (UPRN)" and
  "Streets (USRN)" when `identifiers.council_counts` is in the manifest; until the first data
  branch runs, the cards say the refresh has not happened. Northern Ireland's councils are listed
  as not covered — Pointer is not an open product — and the cards state that, never zeros (P11).

## Consequences

- *(Cleared 30 Dec 2026; results in the Stage 10 report.)* The first `data/**` branch with `SET: identifiers` clears gate G20: it records the real
  headers, totals and checksums, and three councils (one per GB nation) are recounted
  independently from the raw file before the counts merge.
- A count of UPRNs is a count of addressable location identifiers — not dwellings, households or
  delivery points. Indicator methods say so, and the figures are never compared with Census
  household counts without that caveat.
- The job timeout in `refresh-reference-data.yml` rises to 90 minutes for the UPRN download and
  point-in-polygon pass; other sets are unaffected.
- When extracts ship (later stage, on G20's size evidence), they follow the deep-profile pattern:
  per-council files, loaded only when that council's analysis opens, never a national file in the
  browser.
