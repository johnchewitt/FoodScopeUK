# Stage 11 — Hazard and care data (Release 2)

Built 29 December 2026 on `stage/11-hazard-care`, per John's Release 2 plan (stage 10 in the
plan's own numbering) and ADR-0029. **Process note:** John, as gate owner, directed this stage
to start before Stage 10's data gate (G20) had cleared, with a review of both stages to follow
before Stage 12; the Stage 10 data branch (`data/identifiers-2026-12-29`) was pushed first and
its Actions fetch was running while this stage was built.

## What was built

**Pipeline**

- `config/hazard_sources.json` + `sources/ea_flood.py`: the EA sources (RoFRS S43 enabled;
  Flood Zones S42 disabled until RoFRS is through end to end) with pages, licences and CRS
  recorded now and download routes recorded **only once confirmed** — the DSP serves spatial
  data through "download by area of interest", not a stable URL, so `fetch-hazards` refuses to
  run while a route is unverified, naming gate G22. Nothing is guessed. Once a route is
  recorded: download, sha256, layers/fields recorded as found; files over 80 MB are not
  committed (the derived outputs are, with `build-hazards --extent-file` for same-run
  processing).
- `hazards.py` (`build-hazards`): per English council, the small areas and Census residents
  whose population-weighted centroid falls in a RoFRS extent of each band — most severe wins,
  multi-band counted once, border artefacts (non-English centroids) counted and excluded. The
  small areas come from the published scenario family (S15–S18), so the step is fully offline.
  Publishes the `hazard` family with provenance and a QA report.
- `establishments.py` (`build-establishments`): CQC care directory by the **provided-file**
  route (the monthly URL is dated; S38 precedent) — columns found from candidates and recorded;
  care homes located by the directory's own coordinates, point-in-polygon on the BFE boundaries
  (ADR-0020); rows without coordinates are rejects with reasons. Publishes the `establishments`
  family: care homes and registered beds per English council — register facts, not occupancy.
- Workflow: `SET: hazards` runs `fetch-hazards`; schemas `hazard-flood-exposure` and
  `establishments-care`; catalogue S42–S44 (`to_verify`); manifest republished (the catalogue
  now carries S39–S44).

**App**: two profile cards — "Registered care homes (CQC)" (beds in the detail) and "Residents
in flood-risk areas (RoFRS)" ("estimated exposure", centroid-in-extent stated in the method) —
manifest-gated like Stage 10's: until the families publish they say the refresh has not run;
Scottish, Welsh and NI councils state the England-only coverage, never zeros (P11).

**Docs**: S42–S44 (🟡), gaps and attribution rows, gate G22, ADR-0029, roadmap v1.1, backlog
B82–B85, maintenance cadences, CLAUDE.md.

## Deviations from the stage prompt, and why

- **No Risk Explorer flood map layer yet** (B82). A national extent overlay's size is unknown
  until the first fetch, and a shading layer needs `selectMapShadesAreas` and a colour per
  basemap style (ADR-0022). Decided on evidence, not guessed — the exposure figures ship now.
- **England first** (B83, B84): NRW/SEPA/DfI extents and CIW/Care Inspectorate/RQIA registers
  wait on licence and route verification; the cards state the gaps.
- **No UPRN-in-extent counts** (B85): UPRN coordinates are never committed (ADR-0028), so the
  extent intersection needs a combined online step — designed with Scenario E, not improvised.

## Commands run and results

- `cd pipeline && uv run pytest` — **165 passed** (12 new: the G22 refusal and the shipped
  config's honesty about it; synthetic fetch with schema recording and incremental rerun;
  exposure build with band precedence, multi-band and border accounting, unknown-band
  rejection, deterministic rerun; care-directory column finding, rejects accounting, and a
  real-boundary build putting two Westminster homes and one Manchester home in the right
  councils with a sea point unlocated).
- `npm run typecheck`, `npm run lint`, component tests (3 new: unpublished/published/England-only
  card states), `npm run gen:types`, `npm run build` — pass (final run logs in the PR).

## What was NOT verified, and why

- **No real EA or CQC data has flowed.** Gate G22 (the EA download route) is open — the shipped
  config says so and the fetch refuses to run. No real RoFRS field names, sizes or totals; the
  band-field candidates (`prob_4band`, …) and CQC column candidates are recorded expectations
  that the code confirms or loudly rejects at first contact. The coastal/inland recount happens
  on the first hazards run before anything merges.
- The CQC attribution and column names are confirmed when the first provided edition arrives.
- E2E not run in this sandbox; the new UI is component-tested (live checks remain B48).
- Stage 10's G20 was still open when this stage was built (John's direction, above).

## Open questions

- G22: who confirms the DSP route — a session with browser access can do it and record the URL.
- B78 evidence (extract sizes) arrives with the Stage 10 data branch now running.
- The first CQC edition needs a person to download the monthly file (maintenance §1).

## Addendum — review of 30 December 2026

John provided the CQC directory first and then the care directory with filters this report expected. The care-home build was rewritten for both and publishes homes and beds for every English council; the flood route for files too large to commit, described above as working, did not exist and has been built; the Very Low band no longer counts as exposure. See `docs/reviews/2026-12-30-review-stages-9-11.md`.

## Addendum — 31 December 2026: flood source changed to S45 (`stage/11-flood-extents`)

Built from `main` (aff807d), with John's agreement. Decision and reasons: ADR-0029, third amendment.

**Built**
- `fetch-hazards` downloads the national S45 geodatabase ZIP, checks its four layers and projection, tests every small area and keeps one row per exposed area. It recounts Great Yarmouth and York with GDAL's own filter while the file is in hand.
- `build-hazards` writes exposure per English council with defences working and without (schema version 2).
- Profile, comparison and Evidence page show both states, each with its share of residents, and never subtract one from the other.

**Two faults this download would have hit in the merged code:** the file name was read from the wrong part of the platform's URL, and a zipped geodatabase was refused.

**Checked**

| Check | Result |
|---|---|
| Rehearsal: a four-layer geodatabase made from the outlines John attached, zipped the Agency's way, through the real fetch and build | Areas and residents equal a separate count made beforehand with other code, in all four combinations; both council recounts agree; 3.6 s |
| One polygon of 120,000 rings | Read in 0.2 s, area exact |
| Pipeline tests, unit and component tests, types, lint, format, banned imports, build | Pass |
| Browser tests of the profile section, at desktop, tablet and phone widths, with axe | Pass; the flood figures in them are synthetic and exist only in the test |

**First real fetch** (GitHub Actions run 52948090697, 31 December 2026, about 16 minutes): 3.0 GB, four layers, 2,201,238 polygons; both council recounts agree. National totals recounted from the fetched rows with separate code: 2,153,124 residents with defences working and 3,565,468 without.

| Council | Defences working | Without defences |
|---|---|---|
| Great Yarmouth | 13,147 (13.2 %) | 8,645 (8.7 %) |
| Boston | 0 | 64,661 (91.7 %) |
| Kingston upon Hull | 40,420 (15.1 %) | 226,990 (85.0 %) |
| York | 21,825 (10.8 %) | 20,654 (10.2 %) |
| Manchester | 49,237 (8.9 %) | 49,237 (8.9 %) |

**Changed after seeing the real figures:** the card shows both shares; zeros are explained; councils with more exposed with defences than without say why; the notes round residents as the figures do. The tests now use the real figures, and the synthetic ones are gone.

**Combined with Stage 10's data** (PR #32, merged 31 December 2026): ten files overlapped, all in text, tests or neighbouring lines. The data index was rebuilt from the published files, not merged by hand. An English council now has every key figure, so its "Not published yet" card is gone.

**Not checked**
- The figures against the Agency's own counts of people at risk by council (B93). The centroid test probably undercounts.
- Safari, Firefox, a screen reader or a real phone.

## Addendum — 2 January 2027: checked against the Agency's own counts (B93)

Our estimates were compared with the Environment Agency's counts for all 296 councils (S46). They are too low where people live behind defences, so the Agency's count is now the headline and ours sit below it. Results and decision: ADR-0029, fifth amendment; every council: `pipeline/reports/hazards-qa-2027-01-02.json`.

The comparison was made twice, by the build and by a separate script, with the same results. The estimates themselves did not change.

![Great Yarmouth: the Agency's count first, our estimates below](../reviews/2026-12-30/flood-official-2027-01-02.jpg)
