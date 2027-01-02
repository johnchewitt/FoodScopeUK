"""The Environment Agency's own counts at risk by council: registry for `fetch-reference --set flood-counts`.

S46, "Risk of Flooding from Rivers and Sea - Key Summary Information" (OGL v3.0): spreadsheets of
people, properties and land in areas at risk, by local authority among other areas. They check the
estimates this project makes from small-area centroids (B93, ADR-0029). The URL is the one on the
data.gov.uk record, read on 2 January 2027. What the ZIP holds is verified from the cached file
before anything is built from it.
"""

from __future__ import annotations

from foodscope_pipeline.sources.ons_files import OGL, OnsFile

PAGE = "https://www.data.gov.uk/dataset/risk-of-flooding-from-rivers-and-sea-key-summary-information1"

EA_FILES: tuple[OnsFile, ...] = (
    OnsFile(
        id="ea.rofrs_key_summary",
        filename="RoFRS_KeySummaryInfo.zip",
        url=("https://environment.data.gov.uk/api/file/download"
             "?fileDataSetId=03068e80-a88b-418d-bd3d-8d8caf4f3c62&fileName=RoFRS_KeySummaryInfo.zip"),
        source_id="S46",
        licence=OGL,
        description="Risk of Flooding from Rivers and Sea - Key Summary Information, Environment Agency",
    ),
)
