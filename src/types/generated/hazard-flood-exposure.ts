/* Generated from schemas/hazard-flood-exposure.schema.json by scripts/gen-types.mjs — do not edit by hand. */

/**
 * Small areas and Census residents whose population-weighted centroid falls in an EA Risk of Flooding from Rivers and Sea extent, per English council and risk band (S43; ADR-0029). Centroid-in-extent is a stated approximation; not a property-level or depth assessment. Scotland, Wales and Northern Ireland are listed as not covered. Written by `foodscope-pipeline build-hazards`.
 */
export interface HazardFloodExposure {
  schemaVersion: 1;
  snapshot: string;
  product: string;
  /**
   * The band column actually found in the extents file.
   */
  bandField: string;
  /**
   * Band values present in the data, most severe first.
   */
  bands: ("High" | "Medium" | "Low" | "Very Low")[];
  method: string;
  totals: {
    /**
     * England's small areas.
     */
    smallAreas: number;
    /**
     * Census residents of those areas.
     */
    population: number;
    flagged: number;
    /**
     * Centroids in more than one band, counted once under the most severe.
     */
    multiBand: number;
    /**
     * Flags on non-English centroids (border artefacts), reported and excluded.
     */
    outsideEngland: number;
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
      bands: {
        High?: BandCount;
        Medium?: BandCount;
        Low?: BandCount;
        "Very Low"?: BandCount;
      };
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
      bands: {
        High?: BandCount;
        Medium?: BandCount;
        Low?: BandCount;
        "Very Low"?: BandCount;
      };
    }[]
  ];
  notCovered: {
    nations: string[];
    reason: string;
  };
}
export interface BandCount {
  areas: number;
  population: number;
}
