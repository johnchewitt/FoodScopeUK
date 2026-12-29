/* Generated from schemas/identifiers-council-counts.schema.json by scripts/gen-types.mjs — do not edit by hand. */

/**
 * Addressable locations (OS Open UPRN, S39) and streets (OS Open USRN, S40) per Great Britain council, assigned point-in-polygon on the full-resolution BFE council boundaries in EPSG:27700 (ADR-0020, ADR-0028). Counts are of identifiers, not dwellings or households. Northern Ireland's councils are listed under notCovered: the products cover Great Britain only. Written by `foodscope-pipeline build-identifiers`.
 */
export interface IdentifiersCouncilCounts {
  schemaVersion: 1;
  snapshot: string;
  totals: {
    /**
     * Rows in the OS Open UPRN edition (assigned + unassigned).
     */
    uprns: number;
    uprnsAssigned: number;
    /**
     * Points in no council polygon (at sea, outside the boundary edition); never redistributed.
     */
    uprnsUnassigned: number;
    usrnsAssigned: number;
  };
  /**
   * @minItems 1
   */
  councils: [
    {
      /**
       * ONS council code (England, Scotland, Wales; the products cover GB only).
       */
      code: string;
      uprns: number;
      usrns: number;
    },
    ...{
      /**
       * ONS council code (England, Scotland, Wales; the products cover GB only).
       */
      code: string;
      uprns: number;
      usrns: number;
    }[]
  ];
  notCovered: {
    /**
     * Northern Ireland council codes, listed as not covered rather than padded with zeros.
     */
    codes: string[];
    reason: string;
  };
}
