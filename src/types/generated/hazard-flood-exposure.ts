/* Generated from schemas/hazard-flood-exposure.schema.json by scripts/gen-types.mjs — do not edit by hand. */

/**
 * Small areas and Census residents whose population-weighted centroid falls in the Environment Agency's present-day flood extents for rivers and the sea, per English council, with defences working as designed and with no defences (S45; ADR-0029 and its amendment of 31 December 2026). Centroid-in-extent is a stated approximation; not a property-level or depth assessment. Each council also carries the Agency's own counts of homes and people at risk (S46), which the app leads with. The two states of the defences are not subtracted from each other. Scotland, Wales and Northern Ireland are listed as not covered. Written by `foodscope-pipeline build-hazards`.
 */
export interface HazardFloodExposure {
  schemaVersion: 3;
  snapshot: string;
  product: string;
  /**
   * The day the extents were fetched.
   */
  extentsRetrieved: string;
  official: {
    product: string;
    edition: string;
    householdSize: number;
  };
  /**
   * The extent layers read, as named in the file.
   */
  layers: {
    defences: "defended" | "undefended";
    likelihood: "higher" | "lower";
    layer: string;
    features: number;
  }[];
  method: string;
  totals: {
    /**
     * England's small areas.
     */
    areas: number;
    /**
     * Census residents of those areas.
     */
    population: number;
    defended: Exposure;
    undefended: Exposure;
    /**
     * Areas in the likelier extent but not in the rarer one, which should contain it.
     */
    notNested: {
      defended: number;
      undefended: number;
    };
    /**
     * Centroids outside England that fall in an extent (artefacts of the product's edge), reported and excluded.
     */
    outsideEngland: number;
    official: Official;
  };
  /**
   * @minItems 1
   */
  councils: [
    {
      code: string;
      /**
       * All the council's small areas.
       */
      areas: number;
      /**
       * Census residents of all the council's small areas (the denominator).
       */
      population: number;
      defended: Exposure;
      undefended: Exposure;
      official: Official;
    },
    ...{
      code: string;
      /**
       * All the council's small areas.
       */
      areas: number;
      /**
       * Census residents of all the council's small areas (the denominator).
       */
      population: number;
      defended: Exposure;
      undefended: Exposure;
      official: Official;
    }[]
  ];
  notCovered: {
    nations: string[];
    reason: string;
  };
}
export interface Exposure {
  higher: Count;
  any: Count1;
}
/**
 * In the 1 in 100 a year (rivers) or 1 in 200 (sea) extent.
 */
export interface Count {
  areas: number;
  population: number;
}
/**
 * In that extent or the 1 in 1,000 a year extent; each area once.
 */
export interface Count1 {
  areas: number;
  population: number;
}
/**
 * The Environment Agency's own counts (S46) by chance in any year, allowing for defences and for their failure: high 1 in 30 or more, medium 1 in 100 to 1 in 30, low 1 in 1,000 to 1 in 100, veryLow less than 1 in 1,000.
 */
export interface Official {
  /**
   * Residential properties at risk.
   */
  homes: {
    high: number;
    medium: number;
    low: number;
    veryLow: number;
  };
  /**
   * Homes at risk times the average household size, as published.
   */
  people: {
    high: number;
    medium: number;
    low: number;
    veryLow: number;
  };
  /**
   * Per cent of all people in the council, on the Agency's own base.
   */
  sharePercent: {
    high: number;
    medium: number;
    low: number;
    veryLow: number;
  };
}
