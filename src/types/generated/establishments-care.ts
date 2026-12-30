/* Generated from schemas/establishments-care.schema.json by scripts/gen-types.mjs — do not edit by hand. */

/**
 * Registered care homes and beds per English council from the CQC care directory (S44), located by the directory's own coordinates and assigned point-in-polygon on the BFE council boundaries (ADR-0020, ADR-0029). Register facts, not occupancy. Scotland, Wales and Northern Ireland are listed as not covered. Written by `foodscope-pipeline build-establishments`.
 */
export interface EstablishmentsCare {
  schemaVersion: 1;
  snapshot: string;
  register: string;
  edition: string;
  totals: {
    careHomes: number;
    located: number;
    /**
     * Care homes without usable coordinates: rejects with reasons in the QA report, never dropped silently.
     */
    unlocated: number;
    outsideEngland: number;
    beds: number;
  };
  /**
   * @minItems 1
   */
  councils: [
    {
      code: string;
      careHomes: number;
      beds: number;
    },
    ...{
      code: string;
      careHomes: number;
      beds: number;
    }[]
  ];
  notCovered: {
    nations: string[];
    reason: string;
  };
}
