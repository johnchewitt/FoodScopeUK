# ADR-0029 — Hazard and care data: verified routes, centroid-in-extent, evidence-gated display

- Status: Accepted (Release 2, Stage 11)
- Date: 2026-12-29

## Context

Release 2's flood-vulnerability scenario needs two kinds of ground truth: where the published
flood risk is (EA Risk of Flooding from Rivers and Sea, RoFRS; later the planning flood zones
and the devolved equivalents) and where the people who would need assisted evacuation are
concentrated (the care registers, CQC first). Three constraints:

1. **The EA's spatial downloads have no stable static URL.** The Defra Data Services Platform
   serves them through "download by area of interest". The licence (OGL v3.0) and CRS
   (EPSG:27700) are confirmed from the published metadata; the national bulk route is not.
   Guessing an endpoint would break the no-invented-endpoints rule.
2. **CQC's monthly directory URL is dated**, changing each edition, and its API needs a
   subscription key. The repository already has a route for exactly this: provided files
   (S38) — downloaded by a person, checked for embedded metadata, committed with checksums.
3. **UPRN coordinates are never committed** (ADR-0028), so "UPRNs in the extent" cannot be
   computed offline. The published small areas (S15–S18, the scenario family) carry every
   population-weighted centroid in EPSG:27700 and *are* committed.

## Decision

- **Routes are verified, never guessed.** `config/hazard_sources.json` records each EA source's
  page, licence and CRS now, and its `downloadUrl` only once confirmed on the DSP (gate G22).
  `fetch-hazards` refuses to run while an enabled source is unverified, naming the gate — a run
  can never silently skip or improvise a source. Flood zones (S42) stay disabled until RoFRS is
  through end to end.
- **Exposure is centroid-in-extent on the published small areas.** A small area counts in a
  band when its population-weighted centroid falls in an extent of that band; an area in
  several bands counts once, under the most severe (multi-band counted); border artefacts
  (non-English centroids in an England product) are counted and excluded, never redistributed.
  The approximation is stated in the schema, the sidecar and every indicator's method — the
  centroid stands for the area exactly as the Scenario Lab's straight-line distances do.
- **CQC arrives as a provided file** (`pipeline/raw/cqc-provided/<edition>/`), columns found
  from candidates and recorded, care homes located by the directory's own coordinates and
  assigned point-in-polygon on the BFE boundaries (ADR-0020). Register facts, not occupancy.
- **England first, gaps stated.** RoFRS and CQC cover England; the profile cards state the
  NRW/SEPA/DfI and CIW/Care Inspectorate/RQIA gaps (B83, B84) rather than showing zeros (P11).
- **The flood map layer waits for evidence** (B82). A national extent overlay's size is unknown
  until the first fetch; a layer that shades areas also needs `selectMapShadesAreas` wiring and
  a colour per basemap style (ADR-0022). The profile exposure figures ship now; the layer ships
  on measured sizes.
- **UPRN-in-extent waits for a combined online step** (B85): the UPRN file and the extents must
  be in hand together on the runner. Designed with Scenario E (Stage 12), not improvised here.

## Consequences

- Gate G22 is the stage's data gate: confirm the RoFRS national download route on the DSP,
  record it in the config, push a `data/**` branch with `SET: hazards`, and recount one coastal
  and one inland council from the raw extents before the figures merge.
- A fetched file over 80 MB is not committed (GitHub's limit is 100 MB): the online step records
  its checksum and the derived outputs only, with `build-hazards --extent-file` doing the
  processing in the same run.
- Every new figure is `derived`, with sources S43/S44 (+S15/S18 for the small areas), the
  centroid-in-extent or register-fact caveat in its method, and "estimated exposure" wording —
  never "shortage", never a forecast (P-rules as in the Scenario Lab).
