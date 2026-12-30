/* Generated from schemas/establishments-care.schema.json by scripts/gen-types.mjs — do not edit by hand. */

/**
 * Registered care homes in England from a CQC register file (S44): by council from CQC's coordinates (care directory with filters), or by the local authority the register names, which is the county in two-tier areas (CQC directory) (ADR-0029, amended 30 December 2026). A home registered by two providers counts once. Beds, nursing and dormancy are null when the file does not record them, never zero. Register facts, not occupancy. Scotland, Wales and Northern Ireland are listed as not covered. Written by `foodscope-pipeline build-establishments`.
 */
export interface EstablishmentsCare {
  schemaVersion: 1;
  snapshot: string;
  register: string;
  edition: string;
  /**
   * How homes are placed: the authority the register names, or point-in-polygon from the file's coordinates.
   */
  basis: "register_authority" | "coordinates";
  totals: {
    /**
     * Care-home rows in the register.
     */
    registrations: number;
    /**
     * Registrations merged into another because CQC lists the two as a dual registration.
     */
    dualRegistrations: number;
    /**
     * Registrations merged by name: same name and postcode, different provider, not on CQC's list.
     */
    repeatedRegistrations: number;
    /**
     * Homes after merging dual registrations.
     */
    careHomes: number;
    assigned: number;
    /**
     * Homes the file gives no authority or usable location for: reported, in no council's figure.
     */
    unassigned: number;
    outsideEngland: number;
    nursing: number | null;
    beds: number | null;
    /**
     * Homes with a blank or zero bed number.
     */
    bedsUnknown: number | null;
    /**
     * Homes registered but not in use (included in careHomes).
     */
    dormant: number | null;
    population: number;
  };
  /**
   * @minItems 1
   */
  authorities: [
    {
      code: string;
      name: string;
      tier: "council" | "county";
      /**
       * The councils the figure covers: one, or a county's districts.
       *
       * @minItems 1
       */
      councils: [string, ...string[]];
      /**
       * Residents, ONS mid-2025.
       */
      population: number | null;
      careHomes: number;
      registrations: number;
      /**
       * Homes registered to provide nursing care.
       */
      nursing: number | null;
      beds: number | null;
      /**
       * Homes registered but not in use (included in careHomes).
       */
      dormant: number | null;
    },
    ...{
      code: string;
      name: string;
      tier: "council" | "county";
      /**
       * The councils the figure covers: one, or a county's districts.
       *
       * @minItems 1
       */
      councils: [string, ...string[]];
      /**
       * Residents, ONS mid-2025.
       */
      population: number | null;
      careHomes: number;
      registrations: number;
      /**
       * Homes registered to provide nursing care.
       */
      nursing: number | null;
      beds: number | null;
      /**
       * Homes registered but not in use (included in careHomes).
       */
      dormant: number | null;
    }[]
  ];
  notCovered: {
    nations: string[];
    reason: string;
  };
}
