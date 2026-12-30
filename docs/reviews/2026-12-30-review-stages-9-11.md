# Review of Stages 9, 10 and 11: completion report

- Date: 30 December 2026
- Branch: `review/stages-9-11`, from `main` (bc98b39, with PRs #28, #29 and #30 merged). Committed locally; not pushed or deployed (John's instruction).
- Brief (John): verify Stages 9–11 and their data; implement the five highest-impact improvements without breaking anything; validate spatial operations, statistics, field mappings and attribution; check mobile, tablet, loading, accessibility and map response; run every check; update the documentation and the roadmap; commit; do not begin the next stage. John attached the CQC data.

## 1. Where the three stages stood

| Stage | On `main` | Real data before this review | After it |
|---|---|---|---|
| 9 Hardening, Release 1 | `v1.0` tagged; most of its checklist has no evidence | — | Some evidence added; the rest is listed in B89 |
| 10 UPRN and USRN counts | Code merged | **None.** The one fetch stopped at a byte order mark (fixed since in PR #30) | **Still none** (gate G20) |
| 11 Care homes | Code merged | **None** | **Real:** 14,430 homes in England |
| 11 Flood exposure | Code merged | **None** | **Still none** (gate G22) |

The live site showed four "Data unavailable" cards on every profile, one of them saying "gate G22". At 1366 px they were off the right-hand edge.

**The attached file is not the one Stage 11 expected.** It is the *CQC directory*, not the *care directory with filters*. It has no coordinates, beds or care-home flag, and in two-tier areas it names the county. The merged code would have refused it.

## 2. Faults found and fixed

1. **Care homes:** the build could not read CQC's directory. It also added a blank bed count as zero, and counted a home registered by two providers twice.
2. **Flood files over 80 MB** were deleted without keeping what the figures need. The Stage 11 report described this route as working. The national file will be over the limit, so Stage 11 could never have produced a flood figure.
3. **Flood exposure counted the Very Low band** (under 0.1 % a year) as "in flood-risk areas", and had no total to compare with.
4. **"Addressable properties"** overstated what a UPRN is; it is now "Addressable locations".
5. **Sources S39–S41** were marked verified although no data had been read.
6. **Two browser tests were failing on `main`** (section 6). Stages 10 and 11 had not run them.

## 3. The five improvements

1. **Analytical integrity: real care homes, at the level the register supports.** 132 councils have their own figure. The 164 shire districts show their county's, named as the county's. Dual registrations count once, and missing beds are said to be missing.
2. **Usability: "Places, streets and care".** A profile section gives each figure with its source, or a plain reason why it is missing. Unpublished figures share one card instead of four. The council comparison gains care homes per 10,000 residents.
3. **Cartography: the area a county figure covers.** The county's other districts have a dotted outline and faint tint, with a legend entry and a "Show Norfolk on the map" button.
4. **Performance and loading: the profile no longer waits for the 8.5 MB store file.** Figures and the council outline come first and the stores join them. If the store file fails, the rest of the profile stays. Median of five loads:

   | | First figures | Council outline | Stores |
   |---|---|---|---|
   | 20 Mbit/s, before → after | 4.5 → 3.1 s | 4.5 → 3.7 s | 4.5 → 4.5 s |
   | 8 Mbit/s, CPU slowed 4×, before → after | 9.9 → 6.6 s | 9.9 → 7.8 s | 9.9 → 10.3 s |

5. **Accessibility: every key figure can be reached and read.** Paging buttons serve a mouse without a sideways wheel. Card labels are shorter, with the full label as the accessible name. The tablet date button's name now matches what it shows (a serious axe finding that was already on `main`). Long dates no longer push the panel 6 px too wide on tablets.

![Before: the new cards are off screen](2026-12-30/before-1366-stage-10-11-hidden.jpg)
![After: care homes at 1366 px](2026-12-30/after-1366-care-homes.jpg)
![After: Norfolk's figure and the area it covers](2026-12-30/after-1920-norfolk.jpg)

## 4. Validation

| Check | Method | Result |
|---|---|---|
| Care homes and nursing homes, all 153 authorities | Recounted from John's original file with a separate script (no pipeline code) | 0 differences; 14,430 homes, 9 without an authority |
| Authority placement | Register's authority against the council of a mapped store at the same postcode (point-in-polygon, S11 and S14) | 304 of 306 agree. The two that differ are homes at one Bolton postcode whose store falls in Bury |
| Council → county | ONS MYE2; district populations summed | All 21 counties equal the published county total; 164 districts, each in one county; England 58,834,812 |
| Rates | By hand | Norfolk 310 ÷ 945,427 = 3.28 per 10,000; Manchester 86 ÷ 588,256 = 1.46; England 2.45 |
| Flood exposure | Synthetic extents only | The most severe band wins; the committed derivation gives the same bytes as the full file; batch size does not matter |
| Field mappings | The reader refuses a changed title, header, date line or repeated ID | Tested; verified fields are listed under S44 |
| Attribution | Published record and Evidence page | CQC and ONS credited, OGL v3.0; the boundaries keep their ONS credit on the map |

## 5. Data sources used

- **New:** CQC directory of registered locations, 23 December 2026 (S44, OGL v3.0).
- **Reused:** ONS mid-2025 population (S18) and council boundaries (S14).
- **Not in use yet:** OS Open UPRN and USRN (S39, S40), Environment Agency RoFRS (S43).

Only care-home rows and eight columns of the CQC file are in the repository, with the original's checksum.

## 6. Checks

| Check | Result |
|---|---|
| TypeScript, ESLint, Prettier, banned imports | Pass |
| Unit and component tests | 713 pass (697 before) |
| Pipeline tests | 352 pass, 1 skipped by design |
| Production build | Pass; start-up script +2.7 kB before compression |
| Browser tests, full run of 94 | 90 passed at first. Two of the four failures are fixed and pass; the other two exceed their time limit here (below) |
| axe | No serious or critical issue on Profiles at 1920, 1366, 820 and 390 px, or in the comparison |
| Sideways scrolling at 820 and 390 px | None |

**The four failures:**
- *Other modules hide the Origins layers:* the test read the new label "Over 1 km away" as a figure. Test updated.
- *Scenario A:* also fails on `main`; "6.8 kt" matched both the card and the screen-reader message. Test made exact.
- *Risk Explorer, supply view and community access:* both pass with a longer limit, on this branch and on `main`. Each needs 70–130 s here without a graphics card, against a limit of 60 s. The limit was not changed.

The test for the key-figure row also failed on `main`: it expected five cards, and Stage 10 had made it seven. It now expects this review's seven. After the full run, a layout fault seen in a screenshot was fixed, with a test; the profile, places and review tests were then run again and passed (25 of 25).

**Could not be tested:**
- The map with a real graphics card and Esri's basemaps (B48, B64). The desktop browser was not connected, and the cloud browser has no WebGL2.
- Real UPRN, USRN or flood data.
- Safari, Firefox, a screen reader or a real phone.
- GitHub's own CI on this branch: it runs once the branch is pushed.

## 7. Known limitations

- Shire districts, Great Yarmouth included, have no care home figure of their own, and no council has beds.
- Dual registrations are recognised by name and postcode; a home registered under two different names would count twice.
- Care homes per resident says nothing about size, places or need.
- `npm audit` lists three advisories published since October (B87).
- Zooming to a whole county redraws the store clusters slowly without a graphics card (about 30 s here, before and after this review).

## 8. Before the next stage

1. **Get CQC's care directory with filters** (B86). Scenario E needs beds and district locations, and the Great Yarmouth pilot depends on it.
2. **Rerun the UPRN and USRN fetch** from the current `main`, then recount three councils (G20).
3. **Confirm the flood download route** in a browser (G22; a lead is in B88).
4. **Do the live map checks** after this branch is deployed (B48).
5. **Update the three audited packages** in a separate pull request (B87).

Stage 12 has not been started.
