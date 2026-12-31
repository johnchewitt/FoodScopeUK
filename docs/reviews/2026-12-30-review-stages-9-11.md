# Review of Stages 9, 10 and 11: completion report

- Date: 30 December 2026
- Branch: `review/stages-9-11`, from `main` (bc98b39, with PRs #28, #29 and #30 merged). Committed locally first (John's instruction), then pushed with his agreement as PR #31. Not deployed.
- Brief (John): verify Stages 9–11 and their data; implement the five highest-impact improvements without breaking anything; validate spatial operations, statistics, field mappings and attribution; check mobile, tablet, loading, accessibility and map response; run every check; update the documentation and the roadmap; commit; do not begin the next stage. John attached CQC's directory with the brief, and its care directory with filters the same day, after the first commit.

## 1. Where the three stages stood

| Stage | On `main` | Real data before this review | After it |
|---|---|---|---|
| 9 Hardening, Release 1 | `v1.0` tagged; most of its checklist has no evidence | — | Some evidence added; the rest is listed in B89 |
| 10 UPRN and USRN counts | Code merged | **None.** The one fetch stopped at a byte order mark (fixed since in PR #30) | **Still none** (gate G20) |
| 11 Care homes | Code merged | **None** | **Real:** 14,426 homes and 457,111 registered beds, for every English council |
| 11 Flood exposure | Code merged | **None** | **Still none** (gate G22) |

The live site showed four "Data unavailable" cards on every profile, one of them saying "gate G22". At 1366 px they were off the right-hand edge.

**Two CQC files.** The first John attached is the *CQC directory*: no coordinates, beds or care-home flag, and the county instead of the district in two-tier areas. The second is the *care directory with filters*, which has them all, and is what the site now uses. The first stays as the fallback, because CQC says its monthly file can be late. The merged Stage 11 code could read neither: it expected CSV with the header on the first line.

## 2. Faults found and fixed

1. **Care homes:** the build could not read either CQC file. It also added a blank bed count as zero, and counted a home registered by two providers twice.
2. **Flood files over 80 MB** were deleted without keeping what the figures need. The Stage 11 report described this route as working. The national file will be over the limit, so Stage 11 could never have produced a flood figure.
3. **Flood exposure counted the Very Low band** (under 0.1 % a year) as "in flood-risk areas", and had no total to compare with.
4. **"Addressable properties"** overstated what a UPRN is; it is now "Addressable locations".
5. **Sources S39–S41** were marked verified although no data had been read.
6. **Two browser tests were failing on `main`** (section 6). Stages 10 and 11 had not run them.

## 3. The five improvements

1. **Analytical integrity: real care homes and beds for every English council.** A home registered twice counts once, using CQC's own list. Dormant homes are named. CQC's authority for each home checks where the map puts it. If only the weekly file is available, a district shows its county's figure, named as the county's, and beds are said to be missing.
2. **Usability: "Places, streets and care".** A profile section gives each figure with its source, or a plain reason why it is missing. Unpublished figures share one card instead of four. The council comparison gains care homes and beds per 10,000 residents.
3. **Cartography: the area a county figure covers.** With the fallback file, the county's other districts have a dotted outline and faint tint, with a legend entry and a "Show Norfolk on the map" button.
4. **Performance and loading: the profile no longer waits for the 8.5 MB store file.** Figures and the council outline come first and the stores join them. If the store file fails, the rest of the profile stays. Median of five loads:

   | | First figures | Council outline | Stores |
   |---|---|---|---|
   | 20 Mbit/s, before → after | 4.5 → 3.1 s | 4.5 → 3.7 s | 4.5 → 4.5 s |
   | 8 Mbit/s, CPU slowed 4×, before → after | 9.9 → 6.6 s | 9.9 → 7.8 s | 9.9 → 10.3 s |

5. **Accessibility: every key figure can be reached and read.** Paging buttons serve a mouse without a sideways wheel. Card labels are shorter, with the full label as the accessible name. The tablet date button's name now matches what it shows (a serious axe finding that was already on `main`). Long dates no longer push the panel 6 px too wide on tablets.

![Before: the new cards are off screen](2026-12-30/before-1366-stage-10-11-hidden.jpg)
![After: care homes at 1366 px](2026-12-30/after-1366-care-homes.jpg)
![After: Great Yarmouth's own homes and beds](2026-12-30/after-1920-great-yarmouth.jpg)
![Fallback file: Norfolk's figure and the area it covers](2026-12-30/fallback-1920-norfolk.jpg)

## 4. Validation

| Check | Method | Result |
|---|---|---|
| Homes and beds, all 296 councils | Recounted from John's original ODS with a separate script: its own ODS reader, merging and point test | 0 differences; 14,426 homes, 457,111 beds, 4 homes without coordinates |
| Placement of each home | Council from the coordinates against the authority CQC names | **14,910 of 14,910 agree.** The build now stops if this fails |
| The two CQC files against each other | Homes per authority, 1 and 23 December, from different fields | Within 2 homes in all 153 authorities |
| Homes registered twice | CQC's list against the name-and-postcode rule | 464 of CQC's 466 pairs found by the rule; CQC's list is used first. The 22 the rule adds have identical beds and coordinates |
| Fallback file, 153 authorities | Recounted with a separate script | 0 differences; 14,430 homes, 9 without an authority |
| Council → county | ONS MYE2; district populations summed | All 21 counties equal the published county total; 164 districts, each in one county; England 58,834,812 |
| Rates | By hand | Great Yarmouth 34 ÷ 100,957 = 3.37 homes and 1,009 ÷ 100,957 = 99.9 beds per 10,000 residents; Manchester 1.46 and 37.7; England 2.45 and 77.7 |
| Flood exposure | Synthetic extents only | The most severe band wins; the committed derivation gives the same bytes as the full file; batch size does not matter |
| Field mappings | Each reader refuses a missing column, an undated file, a repeated ID, or a care-home flag that disagrees with the service type | Tested; verified fields are listed under S44 |
| Attribution | Published record and Evidence page | CQC and ONS credited, OGL v3.0; the boundaries keep their ONS credit on the map |

## 5. Data sources used

- **New:** CQC care directory with filters, 1 December 2026, and CQC directory, 23 December 2026, as the fallback (S44, OGL v3.0).
- **Reused:** ONS mid-2025 population (S18) and council boundaries (S14).
- **Not in use yet:** OS Open UPRN and USRN (S39, S40), Environment Agency RoFRS (S43).

Only care-home rows and the columns the figures use are in the repository, with each original's checksum. Names of managers and phone numbers are left out.

## 6. Checks

| Check | Result |
|---|---|
| TypeScript, ESLint, Prettier, banned imports | Pass |
| Unit and component tests | 716 pass (697 before) |
| Pipeline tests | 361 pass, 1 skipped by design |
| Production build | Pass; start-up script +2.7 kB before compression |
| Browser tests, full run of 96, here | 93 passed. One of the three failures was a loose test, fixed and rerun; the other two exceed their time limit here (below) |
| Browser tests, full run of 94, GitHub Actions, first commit | 93 passed. The one failure pressed a key a fixed number of times on a slow runner; it now presses until the row has moved, and passes here |
| axe | No serious or critical issue on Profiles at 1920, 1366, 820 and 390 px, or in the comparison |
| Sideways scrolling at 820 and 390 px | None |

**Browser tests that failed on the way:**
- *Other modules hide the Origins layers:* the test read the new label "Over 1 km away" as a figure. Test updated.
- *Scenario A:* also fails on `main`; "6.8 kt" matched both the card and the screen-reader message. Test made exact.
- *Risk Explorer, supply view and community access:* both pass with a longer limit, on this branch and on `main`. Each needs 70–130 s here without a graphics card, against a limit of 60 s. The limit was not changed, and both pass on GitHub Actions.
- *Scenario C and D:* "1.8 Mt" matched both the card and the screen-reader message, as in Scenario A. The three tests of this kind are now exact.
- *Key figures at 1366 px, on GitHub Actions:* see the table. The row itself works.

The test for the key-figure row also failed on `main`: it expected five cards, and Stage 10 had made it seven. It now expects this review's seven. After the last full run, only those two tests and documents changed; the tests affected were run again and passed (8 of 8).

**Could not be tested:**
- The map with a real graphics card and Esri's basemaps (B48, B64). The desktop browser was not connected, and the cloud browser has no WebGL2.
- Real UPRN, USRN or flood data.
- Safari, Firefox, a screen reader or a real phone.

## 7. Known limitations

- Registered beds are not occupied beds or vacancies, and neither figure measures need.
- Dormant homes (117) are in the count, as in CQC's own filter.
- CQC says cancelled registrations can take longer than usual to leave the register.
- Four homes have no coordinates and three have no bed number.
- `npm audit` lists three advisories published since October (B87).
- Zooming to a whole county redraws the store clusters slowly without a graphics card (about 30 s here, before and after this review).

## 8. Before the next stage

1. ~~Rerun the UPRN and USRN fetch from the current `main`, then recount three councils (G20).~~ Done after this review, on 30 December 2026: see the Stage 10 report.
2. **Confirm the flood download route** in a browser (G22; a lead is in B88).
3. **Do the live map checks** after this branch is deployed (B48).
4. **Update the three audited packages** in a separate pull request (B87).

Stage 12 has not been started.
