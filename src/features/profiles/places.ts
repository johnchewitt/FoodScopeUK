/**
 * Place figures of a council profile (Release 2, Stages 10 and 11): addressable locations and
 * streets (OS open identifiers), registered care homes (CQC) and residents exposed to flooding (EA
 * flood extents). Pure functions: the key figures, the insights section, the comparison and the map all
 * read `placeFigures`, so a figure and the reason it is missing are stated once.
 *
 * - A dataset that is not published yet, or that does not cover the nation, gives a reason in plain
 *   words, never a zero (P11).
 * - Care homes come from CQC's care directory with filters, which locates each home, so every English
 *   council has its own figure. When only the CQC directory is available it names the authority
 *   responsible for social care, in two-tier areas the county: a district then shows its county's
 *   figure, named as the county's (ADR-0029 amendments).
 */
import { formatCount, formatPer10k, formatShare } from "@/analysis/format";
import { formatMonth } from "@/analysis/trade";
import type { EstablishmentsCare } from "@/types/generated/establishments-care";
import type { HazardFloodExposure } from "@/types/generated/hazard-flood-exposure";
import type { IdentifiersCouncilCounts } from "@/types/generated/identifiers-council-counts";
import type { Indicator } from "@/types/indicator";
import {
  careHomesIndicator,
  floodResidentsIndicator,
  identifierRow,
  uprnsIndicator,
  usrnsIndicator,
} from "./indicators";
import type { CouncilRow } from "./model";

/** One optional dataset: whether the data index lists it, its document and its load error. */
export interface Optional<T> {
  listed: boolean;
  doc: T | null;
  error: Error | null;
}

export interface PlaceData {
  identifiers: Optional<IdentifiersCouncilCounts>;
  care: Optional<EstablishmentsCare>;
  flood: Optional<HazardFloodExposure>;
}

export type PlaceKey = "uprns" | "usrns" | "care" | "flood";

interface Base {
  key: PlaceKey;
  label: string;
  /** Visible label of the key-figure card; the full label stays its accessible name. */
  shortLabel: string;
}

export type PlaceFigure = Base &
  (
    | { state: "ready"; indicator: Indicator<number>; detail: string }
    | { state: "loading" }
    | { state: "error"; error: Error }
    /** `pending`: will be published; otherwise the source does not cover this council. */
    | { state: "unavailable"; reason: string; pending: boolean }
  );

export type CareAuthority = EstablishmentsCare["authorities"][number];

/** The register authority whose figure covers a council: itself, or its county. */
export function careAuthority(doc: EstablishmentsCare | null, code: string | null): CareAuthority | null {
  if (!doc || !code) return null;
  return doc.authorities.find((a) => a.councils.includes(code)) ?? null;
}

/** Care homes (or beds) per 10,000 residents of all ages; null without a count or a population. */
export function careHomeRate(count: number | null, population: number | null): number | null {
  return population && count !== null ? (count / population) * 10_000 : null;
}

/** England's rate: every home placed in an authority, over England's residents. */
export function careHomeRateEngland(doc: EstablishmentsCare): number | null {
  return careHomeRate(doc.totals.assigned, doc.totals.population);
}

export interface FloodExposure {
  /** Areas and residents in the 1 in 1,000 a year extent or the likelier one. */
  areas: number;
  residents: number;
  /** Residents in the 1 in 100 a year (rivers) or 1 in 200 (sea) extent. */
  higher: number;
  /** Residents exposed as a share of the council's small-area residents. */
  share: number | null;
}

/** Whether defences are taken to work as designed, or not to be there at all. */
export type Defences = "defended" | "undefended";

/**
 * Exposure of a council's residents in one state of the defences. The two states are shown side by
 * side and never subtracted: a defence can also send water elsewhere, so the difference is not a
 * count of people protected.
 */
export function floodExposure(
  row: HazardFloodExposure["councils"][number],
  defences: Defences,
): FloodExposure {
  const { any, higher } = row[defences];
  return {
    areas: any.areas,
    residents: any.population,
    higher: higher.population,
    share: row.population > 0 ? any.population / row.population : null,
  };
}

/** Why a council can have more residents exposed with defences than without (36 do, December 2026). */
export function moreExposedWithDefences(row: HazardFloodExposure["councils"][number]): boolean {
  return (["any", "higher"] as const).some((k) => row.defended[k].population > row.undefended[k].population);
}

const LABELS: Record<PlaceKey, Base> = {
  uprns: { key: "uprns", label: "Addressable locations (UPRN)", shortLabel: "Addressable locations" },
  usrns: { key: "usrns", label: "Streets (USRN)", shortLabel: "Streets (USRN)" },
  care: { key: "care", label: "Registered care homes (CQC)", shortLabel: "Care homes" },
  flood: {
    key: "flood",
    label: "Residents exposed to flooding, defences working",
    shortLabel: "Flooding, defended",
  },
};

const NI_IDENTIFIERS =
  "OS open identifiers cover Great Britain. Northern Ireland's equivalent, Pointer, is not open data.";
const ENGLAND_CARE =
  "CQC registers care homes in England only. The registers of the other nations are not included yet.";
const ENGLAND_FLOOD =
  "This flood data covers England only. The other nations publish their own, not included yet.";

function pick<T>(
  key: PlaceKey,
  data: Optional<T>,
  gap: string | null,
  pending: string,
  ready: (doc: T) => PlaceFigure,
): PlaceFigure {
  const base = LABELS[key];
  // A nation the source never covers is not "pending": publishing the data will not fill it.
  if (gap) return { ...base, state: "unavailable", reason: gap, pending: false };
  if (!data.listed) return { ...base, state: "unavailable", reason: pending, pending: true };
  if (data.error) return { ...base, state: "error", error: data.error };
  if (!data.doc) return { ...base, state: "loading" };
  return ready(data.doc);
}

const absent = (key: PlaceKey, reason: string): PlaceFigure => ({
  ...LABELS[key],
  state: "unavailable",
  reason,
  pending: false,
});

/** The four place figures of a council, in display order. */
export function placeFigures(c: CouncilRow, data: PlaceData): PlaceFigure[] {
  const niGap = c.nation === "Northern Ireland" ? NI_IDENTIFIERS : null;
  const english = c.nation === "England";
  const identifiers = (key: "uprns" | "usrns", product: string, make: typeof uprnsIndicator) =>
    pick(key, data.identifiers, niGap, `The counts from ${product} have not been published yet.`, (doc) => {
      const row = identifierRow(doc, c.code);
      if (!row || row.kind !== "counts") return absent(key, "Not in this edition of the data.");
      return {
        ...LABELS[key],
        state: "ready",
        indicator: make(c, doc, row[key]),
        detail: `${product} · ${formatMonth(doc.editions[key])}`,
      };
    });
  return [
    pick(
      "care",
      data.care,
      english ? null : ENGLAND_CARE,
      "The care home counts have not been published yet.",
      (doc) => {
        const a = careAuthority(doc, c.code);
        if (!a) return absent("care", "Not in this edition of the register.");
        const rate = careHomeRate(a.careHomes, a.population);
        const per =
          a.beds !== null
            ? `${formatCount(a.beds)} registered beds`
            : rate === null
              ? ""
              : `${formatPer10k(rate)} per 10,000 residents`;
        return {
          ...LABELS.care,
          state: "ready",
          indicator: careHomesIndicator(c, doc, a),
          // The county comes first, so that it is the part a narrow card keeps.
          detail: a.tier === "county" ? `${a.name} county · ${per}` : per,
        };
      },
    ),
    identifiers("uprns", "OS Open UPRN", uprnsIndicator),
    identifiers("usrns", "OS Open USRN", usrnsIndicator),
    pick(
      "flood",
      data.flood,
      english ? null : ENGLAND_FLOOD,
      "The flood exposure figures have not been published yet.",
      (doc) => {
        const row = doc.councils.find((r) => r.code === c.code);
        if (!row) return absent("flood", "Not in this edition of the data.");
        const e = floodExposure(row, "defended");
        const without = floodExposure(row, "undefended");
        return {
          ...LABELS.flood,
          state: "ready",
          indicator: floodResidentsIndicator(c, doc, e, "defended"),
          detail:
            e.share === null
              ? `${formatCount(e.areas)} small areas`
              : // The second state first: Boston has nobody exposed with defences and 92 % without.
                `${formatShare(without.share)} if no defences · ${formatShare(e.share)} with them`,
        };
      },
    ),
  ];
}

/** The box around a list of councils [west, south, east, north], or null when none has one. */
export function councilsBBox(
  councils: readonly CouncilRow[],
  codes: readonly string[],
): [number, number, number, number] | null {
  const wanted = new Set(codes);
  const boxes = councils.filter((c) => wanted.has(c.code) && c.bbox).map((c) => c.bbox!);
  if (boxes.length === 0) return null;
  return [
    Math.min(...boxes.map((b) => b[0])),
    Math.min(...boxes.map((b) => b[1])),
    Math.max(...boxes.map((b) => b[2])),
    Math.max(...boxes.map((b) => b[3])),
  ];
}
