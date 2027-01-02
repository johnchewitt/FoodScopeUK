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

## Amendment — 30 December 2026 (review of Stages 9–11)

**Context.** John provided the CQC **directory**. It is not the "care directory with filters" this record assumed: it has no coordinates, no beds and no care-home flag, and it names the authority responsible for social care, which in two-tier areas is the county. The build as merged would have refused it. The review also found that a flood file too large to commit was deleted without its derivation, so the national RoFRS file could never have produced a figure.

**Decision.**
- **The document states its basis.** `register_authority` (CQC directory) or `coordinates` (care directory with filters, preferred when both are present). Figures belong to an *authority* with the list of councils it covers.
- **A county's figure is shown in its districts' profiles, named as the county's.** The alternative was to show nothing for 164 of England's 296 councils, Great Yarmouth included. Sharing the county's homes out among districts was rejected: it would invent data. The map outlines the rest of the county so that the area is visible.
- **Postcodes are not used to find the district.** That needs an official postcode lookup, which the project does not hold, and the care directory with filters makes it unnecessary (B86).
- **Dual registrations count once** (same name and postcode, different provider), and both totals are published.
- **Missing is not zero.** Beds and nursing are `null` when the file does not record them; a blank bed count is counted as unknown. The first version added blanks as zero.
- **Only what the figures need is committed:** care-home rows and eight columns, with the original's checksum.
- **Flood figure:** High, Medium and Low. Very Low (under 0.1 % a year) is the Agency's lowest band, and counting it would call people exposed whom the source puts there. Each council carries its total areas and residents, so exposure can be read as a share.
- **Large extents are read in batches and reduced in the online step** to `code,band` per small area, committed with the source's checksum.

**Consequences.** A CQC directory edition can be added with two commands. When the care directory with filters arrives, its columns must be verified before use, and district figures and beds appear without an app change.

## Second amendment — 30 December 2026 (care directory with filters received)

John provided CQC's care directory with filters the same day. Decisions:
- **It is the published source.** Every English council has its own homes and beds. The CQC directory stays as the fallback, because CQC says its monthly file can be late; the county wording and outline above apply only then.
- **CQC's list decides dual registrations**, and its primary record supplies the beds. The name-and-postcode rule stays for registrations the list does not cover, and is counted separately.
- **Dormant homes are counted and named**, so that the figure matches CQC's own filter. Scenario E should leave them out: CQC defines them as registered but not in use.
- **CQC's authority name checks the coordinates.** A build with more than 0.1 % of homes outside it stops.
- **The file is read row by row** (`ods.iter_sheets`): its content is 446 MB of XML. No dependency was added.
- **UPRNs are kept but not used.** They would link homes to S39 in Stage 12.

## Third amendment — 31 December 2026 (flood extents with and without defences replace RoFRS)

**Context.** John provided the Environment Agency's *Flood Risk Areas*. They are places given priority for flood planning (2011 and 2018), not flood extents, and the Agency says they are not suitable for other flood mapping. Tested on the published small areas, the 2018 areas would show nobody exposed in 132 of England's 296 councils (Manchester among them) and everybody exposed in 30, because the surface water areas follow whole cities. They are not used. RoFRS (S43) is still offered by area of interest, with no national file listed. The Agency's *Rivers and Sea defended and undefended flood risk extents - present day* (S45) does list one: a national geodatabase ZIP. John agreed to use it.

**Decision.**
- **S45 is the source; S42 and S43 are disabled.** The URL comes from the data.gov.uk record and the four layer names from the Agency's product description. The first fetch confirms both: a layer that is missing, or in another projection, stops the run, which still records what the file holds.
- **Two states of the defences, two likelihoods.** `higher` is 1 in 100 a year for rivers with 1 in 200 for the sea; `any` adds the 1 in 1,000 extent. High, Medium, Low and Very Low are RoFRS's bands and are no longer used: S45 does not measure them, and mapping one to the other would invent a comparison.
- **The profile leads with defences working**, because it describes a council as it is now. The figure without defences sits below it, for Scenario E and evacuation planning.
- **The two are never subtracted.** A defence can send water elsewhere, and "without defences" is not a model of one failing. The difference is not a number of people protected.
- **The original file is never committed**, whatever its size. The online step keeps its checksum, its layers and fields, and one row per exposed small area. `--extent-file` and the 80 MB rule are gone.
- **The recount is part of the fetch.** The file is only in hand then, so Great Yarmouth (coastal) and York (inland) are counted again with GDAL's own spatial filter, and a difference stops the run.
- **Geodatabase ZIPs open with or without their folder.** The Agency's Flood Risk Areas ZIP has none, and the merged code accepted only GeoPackage and shapefile. It also took the file's name from the wrong part of the URL.
- **GDAL's `ONLY_CCW` shortcut for complex polygons is not used**: on the Flood Risk Areas it changes the total area by 7 %. The default took under a second for one polygon of 120,000 rings.

**Consequences.** `hazard-flood-exposure` is schema version 2; no version 1 file was ever published. S45 says nothing about depth, speed, surface water or groundwater. The product description also describes a 1 in 30 layer with defences, which the download page does not list; if the file holds it, the fetch's schema record will say so. Gate G22 closes when the first run on GitHub succeeds.

## Fourth amendment — 31 December 2026 (the real extents)

The first run on GitHub fetched the national file the same day: 3.0 GB, 2,201,238 polygons in the four expected layers, about 16 minutes. Both council recounts agreed. The product description's 1 in 30 layer is not in the file.

Real figures changed how the two states are shown:
- **The card gives both shares.** Boston has nobody exposed with defences working and 92 % of residents without. A zero on its own would mislead.
- **A zero is explained** and never reads as "no risk": 49 councils have none with defences working, 33 without.
- **More exposed with defences than without** is true, at one level of chance or both, for 36 councils, Great Yarmouth among them (13,147 residents against 8,645 at 1 in 1,000). The two sets of extents are modelled separately, and defences can send water elsewhere. The profile says so where it happens. This is why the two are never subtracted.
- **The figures probably undercount.** The centroid test misses people at the edge of an area whose centre is dry. The Agency publishes its own counts of people at risk by local authority (RoFRS Key Summary Information); comparing with them is B93.

## Fifth amendment — 2 January 2027 (the Agency's own counts lead)

**Context.** B93 asked how our centroid estimates compare with the Environment Agency's own counts by council (S46, December 2026 edition). Compared as shares of people, because the Agency's people are homes times 2.38 and not Census residents:

| | Agency: High, Medium and Low | Our estimate, defences working |
|---|---|---|
| England | 2,717,201 people, 4.3 % | 2,153,124 residents, 3.8 % |
| Great Yarmouth | 17,657, 14.7 % | 13,147, 13.2 % |
| Boston | 21,468, 27.6 % | 0, 0.0 % |
| South Holland | 49,452, 45.3 % | 9,246, 9.7 % |
| Manchester | 53,824, 8.2 % | 49,237, 8.9 % |
| York | 18,871, 8.5 % | 21,825, 10.8 % |

- The estimate is within 1 point of the Agency in 136 councils and within 2 in 210. It is more than 5 points out in 14, most of all in South Holland, Boston, Fenland and East Lindsey.
- In 49 councils the estimate is zero. The Agency counts 118,471 people at risk in them.
- Two causes: the defended extents assume that every defence holds, while the Agency allows for failure and overtopping; and one centroid stands for a whole small area.
- Without defences, the estimate follows the Agency's total including Very Low closely (correlation 0.96).

**Decision.**
- **The Agency's count is the headline**, on the card, in the profile and in the comparison. It is an official estimate, labelled as the Agency's.
- **Our two estimates stay below it**, labelled as ours. They are the only figures that separate the two states of the defences.
- **Very Low is stated apart**, never added to the headline.
- **The comparison is rebuilt with the data** (`againstOfficialCounts` in `hazards-qa-<snapshot>.json`, every council listed).

**For Scenario E.** "Without defences" alone is not the worst case: in Great Yarmouth it gives 8.7 %, against 17.0 % by the Agency at any chance. Taking an area in *either* extent gives 14.4 % there, 91.7 % in Boston and 6.6 % in England. Use either extent, and say that it is an estimate.

**Consequences.** `hazard-flood-exposure` is schema version 3. `build-hazards` takes the extents and the counts from their own raw snapshots. The version 2 file is removed from `public/data`; its figures are unchanged in version 3.
