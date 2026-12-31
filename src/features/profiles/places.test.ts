import { describe, expect, it } from "vitest";
import { readRepoFile } from "@/test/files";
import type { EstablishmentsCare } from "@/types/generated/establishments-care";
import type { HazardFloodExposure } from "@/types/generated/hazard-flood-exposure";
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
import {
  careBedRateIndicator,
  careBedsIndicator,
  careRateIndicator,
  floodResidentsIndicator,
} from "./indicators";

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
  const n = (areas: number, population: number) => ({ areas, population });
  const row = (population = 1000) => ({
    code: "E08000003",
    areas: 9,
    population,
    defended: { higher: n(1, 100), any: n(3, 175) },
    undefended: { higher: n(4, 400), any: n(6, 650) },
  });
  const doc = (r: ReturnType<typeof row>): HazardFloodExposure => ({
    schemaVersion: 2,
    snapshot: "2026-12-31",
    product: "Synthetic extents",
    layers: [],
    method: "synthetic",
    totals: { ...r, notNested: { defended: 0, undefended: 0 }, outsideEngland: 0 },
    councils: [r],
    notCovered: { nations: [], reason: "synthetic" },
  });
  it("reads each state of the defences on its own", () => {
    expect(floodExposure(row(), "defended")).toEqual({ areas: 3, residents: 175, higher: 100, share: 0.175 });
    expect(floodExposure(row(), "undefended")).toEqual({
      areas: 6,
      residents: 650,
      higher: 400,
      share: 0.65,
    });
  });
  it("handles a council with none exposed and one without residents", () => {
    const dry = { ...row(), defended: { higher: n(0, 0), any: n(0, 0) } };
    expect(floodExposure(dry, "defended")).toEqual({ areas: 0, residents: 0, higher: 0, share: 0 });
    expect(floodExposure(row(0), "defended").share).toBeNull();
  });
  it("leads with defences working, and both figures say what they assume", () => {
    const d = doc(row());
    const f = figure("E08000003", "flood", data({ flood: { listed: true, doc: d, error: null } }));
    if (f.state !== "ready") throw new Error("not ready");
    expect(f.indicator.value).toBe(175);
    const without = floodResidentsIndicator(
      council("E08000003"),
      d,
      floodExposure(row(), "undefended"),
      "undefended",
    );
    for (const i of [f.indicator, without]) {
      expect(provenanceProblems(i)).toEqual([]);
      expect(i.sourceIds).toContain("S45");
      expect(i.referencePeriod).toBe("EA flood extents, present day (fetched 31 December 2026); Census 2021");
    }
    expect(f.indicator.method).toMatch(/assumed to work as designed; a defence that fails is not modelled/);
    expect(without.method).toMatch(/Flood defences are ignored/);
    expect(without.id).not.toBe(f.indicator.id);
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
