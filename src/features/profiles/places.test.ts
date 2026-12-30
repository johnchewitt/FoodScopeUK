import { describe, expect, it } from "vitest";
import { readRepoFile } from "@/test/files";
import type { EstablishmentsCare } from "@/types/generated/establishments-care";
import type { CouncilIndicators } from "@/types/generated/lad-indicators";
import { provenanceProblems } from "@/types/indicator";
import { councilOutlineMap, councilRows, profileCouncilMap } from "./model";
import {
  careAuthority,
  careHomeRate,
  careHomeRateEngland,
  councilsBBox,
  floodExposure,
  placeFigures,
  type PlaceData,
} from "./places";
import { careBedRateIndicator, careBedsIndicator, careRateIndicator } from "./indicators";

/** Published: CQC's care directory with filters, 1 December 2026, by council. */
const care = JSON.parse(
  readRepoFile("public/data/snapshots/2026-12-30/establishments/care-homes.json"),
) as EstablishmentsCare;
/** The fallback: CQC's weekly directory, 23 December 2026, by council or county, without beds. */
const byCounty = JSON.parse(
  readRepoFile("tests/fixtures/care-homes-cqc-directory-2026-12-23.json"),
) as EstablishmentsCare;
const lad = JSON.parse(
  readRepoFile("public/data/snapshots/2026-10-24/local/lad-indicators.json"),
) as CouncilIndicators;
const councils = councilRows(lad, null, new Set());
const council = (code: string) => councils.find((c) => c.code === code)!;
const none = { listed: false, doc: null, error: null };
const data = (over: Partial<PlaceData> = {}): PlaceData => ({
  identifiers: none,
  care: { listed: true, doc: care, error: null },
  flood: none,
  ...over,
});
const figure = (code: string, key: string, d = data()) =>
  placeFigures(council(code), d).find((f) => f.key === key)!;

describe("care homes per authority (S44)", () => {
  it.each([
    ["published", care],
    ["weekly directory", byCounty],
  ])("gives every English council a figure (%s)", (_, doc) => {
    for (const c of councils) {
      const a = careAuthority(doc, c.code);
      if (c.nation === "England") expect(a?.councils, c.name).toContain(c.code);
      else expect(a, c.name).toBeNull();
    }
  });

  it("the published figures are each council's own, with beds", () => {
    expect(care.basis).toBe("coordinates");
    expect(care.authorities).toHaveLength(296);
    expect(care.authorities.every((a) => a.tier === "council" && a.beds !== null)).toBe(true);
    const gy = careAuthority(care, "E07000145")!;
    // Great Yarmouth, recounted from CQC's file by separate code: 34 homes, 1,009 beds.
    expect([gy.careHomes, gy.beds, gy.registrations]).toEqual([34, 1009, 36]);
    expect(careHomeRate(gy.beds, gy.population)).toBeCloseTo(99.94, 2);
    expect(careHomeRateEngland(care)).toBeCloseTo(2.4513, 4);
  });

  it("computes the rate over the population the figure covers", () => {
    const norfolk = careAuthority(byCounty, "E07000145")!;
    expect(norfolk.name).toBe("Norfolk");
    // 310 homes ÷ 945,427 residents (ONS MYE2 county row), checked by hand.
    expect(careHomeRate(norfolk.careHomes, norfolk.population)).toBeCloseTo(3.279, 3);
    expect(careHomeRate(3, null)).toBeNull();
    expect(careHomeRate(3, 0)).toBeNull();
    expect(careHomeRate(null, 100)).toBeNull();
  });

  it("shows a real zero as zero (City of London) and missing beds as missing", () => {
    const f = figure("E09000001", "care");
    expect(f.state === "ready" && f.indicator.value).toBe(0);
    const beds = careBedsIndicator(council("E09000001"), byCounty, careAuthority(byCounty, "E09000001")!);
    expect(beds.value).toBeNull();
    expect(beds.missingReason).toBe("not_covered");
  });

  it("carries complete provenance and names the area the figure covers", () => {
    const c = council("E07000145");
    for (const [doc, coverage, period] of [
      [care, "Great Yarmouth (England)", "CQC register, 1 December 2026"],
      [byCounty, "Norfolk county, which includes Great Yarmouth", "CQC register, 23 December 2026"],
    ] as const) {
      const a = careAuthority(doc, c.code)!;
      const f = figure(c.code, "care", data({ care: { listed: true, doc, error: null } }));
      if (f.state !== "ready") throw new Error("not ready");
      expect(f.indicator.referencePeriod).toBe(period);
      for (const i of [
        f.indicator,
        careRateIndicator(c, doc, a, 1),
        careBedsIndicator(c, doc, a),
        careBedRateIndicator(c, doc, a, careHomeRate(a.beds, a.population)),
      ]) {
        expect(provenanceProblems(i)).toEqual([]);
        expect(i.coverage).toBe(coverage);
      }
    }
  });
});

describe("placeFigures states", () => {
  it("separates figures to come from figures the source never covers", () => {
    const pending = figure("E08000003", "uprns");
    expect(pending.state === "unavailable" && pending.pending).toBe(true);
    const ni = figure("N09000003", "uprns");
    expect(ni.state === "unavailable" && ni.pending).toBe(false);
    const wales = figure("W06000015", "care");
    expect(wales.state === "unavailable" && wales.pending).toBe(false);
  });

  it("reports loading and errors per dataset", () => {
    expect(figure("E08000003", "care", data({ care: { listed: true, doc: null, error: null } })).state).toBe(
      "loading",
    );
    expect(
      figure("E08000003", "care", data({ care: { listed: true, doc: null, error: new Error("x") } })).state,
    ).toBe("error");
  });
});

describe("floodExposure", () => {
  const row = (bands: object, population = 1000) => ({ code: "E00000000", areas: 9, population, bands });
  it("counts High, Medium and Low, never Very Low", () => {
    expect(
      floodExposure(
        row({
          High: { areas: 1, population: 100 },
          Medium: { areas: 2, population: 50 },
          Low: { areas: 1, population: 25 },
          "Very Low": { areas: 4, population: 700 },
        }),
      ),
    ).toEqual({ areas: 4, residents: 175, higher: 150, share: 0.175 });
  });
  it("handles a council with none and one without residents", () => {
    expect(floodExposure(row({}))).toEqual({ areas: 0, residents: 0, higher: 0, share: 0 });
    expect(floodExposure(row({}, 0)).share).toBeNull();
  });
});

describe("county on the map", () => {
  it("outlines the county's other districts, except those being compared", () => {
    const base = councilOutlineMap("councils.geojson", "ONS");
    const m = profileCouncilMap(base, "A", [0, 0, 1, 1], ["B"], ["A", "B", "C"]);
    expect(m.countyCouncils).toEqual(["C"]);
    expect(m.storesUrl).toBe("");
    expect(profileCouncilMap(base, "A", null, []).countyCouncils).toEqual([]);
  });
  it("frames a list of councils", () => {
    const at = (code: string, bbox: [number, number, number, number] | null) => ({
      ...councils[0]!,
      code,
      bbox,
    });
    const list = [at("A", [0, 1, 2, 3]), at("B", [-1, 2, 1, 5]), at("C", null)];
    expect(councilsBBox(list, ["A", "B", "C"])).toEqual([-1, 1, 2, 5]);
    expect(councilsBBox(list, ["C"])).toBeNull();
  });
});
