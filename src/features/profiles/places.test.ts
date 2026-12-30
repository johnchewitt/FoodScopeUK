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
import { careBedsIndicator, careRateIndicator } from "./indicators";

const care = JSON.parse(
  readRepoFile("public/data/snapshots/2026-12-30/establishments/care-homes.json"),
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
  it("gives every English council a figure, its own or its county's", () => {
    for (const c of councils) {
      const a = careAuthority(care, c.code);
      if (c.nation === "England") expect(a?.councils, c.name).toContain(c.code);
      else expect(a, c.name).toBeNull();
    }
  });

  it("computes the rate over the population the figure covers", () => {
    const norfolk = careAuthority(care, "E07000145")!;
    expect(norfolk.name).toBe("Norfolk");
    // 310 homes ÷ 945,427 residents (ONS MYE2 county row), checked by hand.
    expect(careHomeRate(norfolk.careHomes, norfolk.population)).toBeCloseTo(3.279, 3);
    expect(careHomeRateEngland(care)).toBeCloseTo(2.4511, 4);
    expect(careHomeRate(3, null)).toBeNull();
    expect(careHomeRate(3, 0)).toBeNull();
  });

  it("shows a real zero as zero (City of London) and missing beds as missing", () => {
    const f = figure("E09000001", "care");
    expect(f.state === "ready" && f.indicator.value).toBe(0);
    const a = careAuthority(care, "E09000001")!;
    const beds = careBedsIndicator(council("E09000001"), care, a);
    expect(beds.value).toBeNull();
    expect(beds.missingReason).toBe("not_covered");
  });

  it("carries complete provenance and names the county in its coverage", () => {
    const c = council("E07000145");
    const a = careAuthority(care, c.code)!;
    const f = figure(c.code, "care");
    if (f.state !== "ready") throw new Error("not ready");
    for (const i of [f.indicator, careRateIndicator(c, care, a, 1), careBedsIndicator(c, care, a)]) {
      expect(provenanceProblems(i)).toEqual([]);
      expect(i.coverage).toBe("Norfolk county, which includes Great Yarmouth");
    }
    expect(f.indicator.referencePeriod).toBe("CQC register, 23 December 2026");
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
