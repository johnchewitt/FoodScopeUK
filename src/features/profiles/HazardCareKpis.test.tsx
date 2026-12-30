import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "@/app/App";
import { AppProviders } from "@/app/AppProviders";
import { createQueryClient } from "@/app/queryClient";
import { resetAppStore, useAppStore } from "@/state/store";
import { readRepoFile } from "@/test/files";

// The real MapHost loads the ArcGIS SDK (WebGL); the map side is covered by Playwright.
vi.mock("@/components/maps/MapHost", () => ({ default: () => <div data-testid="map-stub" /> }));

const manifestText = readRepoFile("public/data/manifest.json");
const baseFiles: Record<string, string> = {
  "config.json": readRepoFile("public/config.json"),
  ...Object.fromEntries(
    (JSON.parse(manifestText) as { datasets: { path: string }[] }).datasets.map((d) => [
      `data/${d.path}`,
      readRepoFile(`public/data/${d.path}`),
    ]),
  ),
};

// The care homes are the committed CQC data. The flood figures are an obviously synthetic fixture
// for Manchester (E08000003): no Environment Agency data has been fetched yet (gate G22).
const FLOOD_PATH = "snapshots/2026-12-29/hazard/flood-exposure.json";
const floodDoc = {
  schemaVersion: 1,
  snapshot: "2026-12-29",
  product: "Risk of Flooding from Rivers and Sea (RoFRS)",
  bandField: "prob_4band",
  bands: ["High", "Low", "Very Low"],
  method: "synthetic fixture",
  totals: { smallAreas: 10, population: 40000, flagged: 8, multiBand: 1, outsideEngland: 0 },
  councils: [
    {
      code: "E08000003",
      areas: 10,
      population: 40000,
      bands: {
        High: { areas: 2, population: 3400 },
        Low: { areas: 1, population: 600 },
        "Very Low": { areas: 5, population: 9000 },
      },
    },
  ],
  notCovered: { nations: ["Scotland", "Wales", "Northern Ireland"], reason: "RoFRS covers England." },
};

function dataset(id: string, path: string, schemaId: string, title: string, bytes: number) {
  return {
    id,
    title,
    role: "statistical",
    path,
    format: "json",
    schemaId,
    sha256: "0".repeat(64),
    bytes,
    sourceIds: ["S43"],
    referencePeriod: "synthetic fixture",
    coverage: "England",
    provenance: "derived",
    licence: "Open Government Licence v3.0",
    attribution: "Synthetic fixture.",
    expectedCadence: "quarterly",
    retrieval: {
      method: "test fixture",
      source: "synthetic",
      retrievedAt: "2026-12-29T12:00:00Z",
      notes: "Obviously synthetic unit-test fixture.",
    },
  };
}

function manifestWithFlood(): string {
  const manifest = JSON.parse(manifestText) as {
    snapshots: Record<string, string>;
    datasets: unknown[];
  };
  manifest.snapshots.hazard = "2026-12-29";
  manifest.datasets.push(
    dataset(
      "hazard.flood_exposure",
      FLOOD_PATH,
      "hazard-flood-exposure",
      "Flood exposure (synthetic)",
      JSON.stringify(floodDoc).length,
    ),
  );
  return JSON.stringify(manifest);
}

/** Serves `files`; a file named in `hold` waits until `release()` and one in `fail` answers 503. */
function stubFetch(files: Record<string, string>, { hold = "", fail = "" } = {}) {
  let release = () => {};
  const held = new Promise<void>((r) => (release = r));
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const key = Object.keys(files).find((k) => url.endsWith(k));
      if (hold && url.endsWith(hold)) await held;
      if (fail && url.endsWith(fail)) return new Response("down", { status: 503 });
      return key ? new Response(files[key], { status: 200 }) : new Response("not found", { status: 404 });
    }),
  );
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:stores") }));
  return { release: () => release() };
}

function renderAt(search: string) {
  window.history.replaceState(null, "", `/FoodScopeUK/${search}`);
  return render(
    <AppProviders client={createQueryClient()}>
      <App />
    </AppProviders>,
  );
}

const kpis = () => screen.getByRole("region", { name: /Local Authority Profiles key figures/ });
const kpi = (name: string) => within(kpis()).getByRole("article", { name });

beforeEach(() => {
  resetAppStore();
  Object.defineProperty(window, "innerWidth", { configurable: true, value: 1920 });
});
afterEach(() => vi.unstubAllGlobals());

const places = () =>
  screen.getByText("Places, streets and care", { selector: "h3" }).closest("details")! as HTMLElement;
// The fallback: the committed build of CQC's weekly directory, which names counties and has no beds.
const byCounty = {
  ...baseFiles,
  "data/manifest.json": manifestText,
  "data/snapshots/2026-12-30/establishments/care-homes.json": readRepoFile(
    "tests/fixtures/care-homes-cqc-directory-2026-12-23.json",
  ),
};
const real = { ...baseFiles, "data/manifest.json": manifestText };
const withFlood = {
  ...baseFiles,
  "data/manifest.json": manifestWithFlood(),
  [`data/${FLOOD_PATH}`]: JSON.stringify(floodDoc),
};

describe("Profile care homes (CQC, real data) and flood exposure (Stage 11)", { timeout: 40_000 }, () => {
  it("Manchester: the council's own care homes, with the rate and England's beside it", async () => {
    stubFetch(real);
    renderAt("?m=profiles&lad=E08000003");
    await within(kpis()).findByText("588,300", {}, { timeout: 20_000 });
    const card = await within(kpis()).findByRole("article", { name: "Registered care homes (CQC)" });
    expect(await within(card).findByText("86", {}, { timeout: 20_000 })).toBeInTheDocument();
    expect(card).toHaveTextContent(/2,219 registered beds/);
    expect(places()).toHaveTextContent(/40 of them provide nursing care/);
    expect(places()).toHaveTextContent(/England: 2\.45/);
    expect(places()).toHaveTextContent(
      /37\.7 per 10,000 residents; England 77\.7\. Registered, not occupied/,
    );
    expect(places().querySelector("[data-care-tier]")).toBeNull();
  });

  it("Great Yarmouth: the district's own homes and beds", async () => {
    stubFetch(real);
    renderAt("?m=profiles&lad=E07000145");
    expect(await within(kpis()).findByText("34", {}, { timeout: 20_000 })).toBeInTheDocument();
    expect(kpi("Registered care homes (CQC)")).toHaveTextContent(/1,009 registered beds/);
    expect(places()).toHaveTextContent(/99\.9 per 10,000 residents/);
    expect(places().querySelector("[data-care-tier]")).toBeNull();
    expect(useAppStore.getState().accessMap!.countyCouncils).toEqual([]);
  });

  it("CQC's weekly directory: Great Yarmouth shows Norfolk's figure, named as the county's", async () => {
    stubFetch(byCounty);
    renderAt("?m=profiles&lad=E07000145");
    expect(await within(kpis()).findByText("310", {}, { timeout: 20_000 })).toBeInTheDocument();
    const card = kpi("Registered care homes (CQC)");
    expect(card).toHaveTextContent(/Norfolk county · 3\.28 per 10,000 residents/);
    expect(places()).toHaveTextContent(/there is no separate figure for Great Yarmouth/);
    // Beds are not in that file: said so, never a zero.
    expect(places()).toHaveTextContent(/Registered beds\. The CQC file in use does not record them/);
    // The map outlines the other six districts the figure covers; one button frames the county.
    const map = useAppStore.getState().accessMap!;
    expect(map.countyCouncils).toHaveLength(6);
    expect(map.countyCouncils).not.toContain("E07000145");
    await userEvent.click(within(places()).getByRole("button", { name: "Show Norfolk on the map" }));
    const command = useAppStore.getState().mapCommand!;
    expect(command.type).toBe("fitBox");
    if (command.type === "fitBox") {
      const [w, s, e, n] = command.bbox;
      expect(w).toBeLessThan(0.3); // King's Lynn and West Norfolk
      expect(e).toBeGreaterThan(1.7); // Great Yarmouth
      expect(s).toBeLessThan(52.5);
      expect(n).toBeGreaterThan(52.9);
    }
  });

  it("flood exposure leaves out the Very Low band and is read as a share of residents", async () => {
    stubFetch(withFlood);
    renderAt("?m=profiles&lad=E08000003");
    const card = await within(kpis()).findByRole(
      "article",
      { name: "Residents exposed to flooding (RoFRS)" },
      { timeout: 20_000 },
    );
    // 3,400 (High) + 600 (Low) of 40,000; the 9,000 in Very Low are not counted.
    expect(await within(card).findByText("4,000", {}, { timeout: 20_000 })).toBeInTheDocument();
    expect(card).toHaveTextContent(/10\.0 % of residents · estimated exposure/);
    expect(places()).toHaveTextContent(/3,400 where the chance is 1 % or more/);
  });

  it("says flood exposure is not published yet, in plain words", async () => {
    stubFetch(real);
    renderAt("?m=profiles&lad=E08000003");
    await within(kpis()).findByText("588,300", {}, { timeout: 20_000 });
    expect(places()).toHaveTextContent(/The flood exposure figures have not been published yet/);
    expect(document.body).not.toHaveTextContent(/gate G22/);
  });

  it("states the England-only coverage for the other nations, never zeros (P11)", async () => {
    stubFetch(withFlood);
    renderAt("?m=profiles&lad=S12000036");
    await within(kpis()).findByText("531,400", {}, { timeout: 20_000 });
    expect(within(kpis()).queryByRole("article", { name: "Registered care homes (CQC)" })).toBeNull();
    expect(places()).toHaveTextContent(/CQC registers care homes in England only/);
    expect(places()).toHaveTextContent(/This flood data covers England only/);
  });
});

describe("Profile loading in stages (review of Stages 9–11)", { timeout: 40_000 }, () => {
  it("shows the council's figures and outline while the 8.5 MB store file is still loading", async () => {
    const net = stubFetch(real, { hold: "local/stores.geojson" });
    renderAt("?m=profiles&lad=E08000003");
    await within(kpis()).findByText("588,300", {}, { timeout: 20_000 });
    expect(kpi("Mapped grocery stores")).toHaveAttribute("data-state", "loading");
    expect(kpi("Supermarkets per 10,000 residents")).toHaveAttribute("data-state", "ready");
    expect(screen.getByRole("heading", { name: "Manchester" })).toBeInTheDocument();
    const early = useAppStore.getState().accessMap!;
    expect(early.storesUrl).toBe("");
    expect(early.selectedCouncil).toBe("E08000003");
    expect(early.frame?.key).toBe("profile:E08000003");

    net.release();
    expect(await within(kpis()).findByText("150", {}, { timeout: 20_000 })).toBeInTheDocument();
    const full = useAppStore.getState().accessMap!;
    expect(full.storesUrl).toBe("blob:stores");
    expect(full.frame).toEqual(early.frame); // the camera does not move a second time
  });

  it("a store file that fails leaves the council's other figures in place", async () => {
    stubFetch(real, { fail: "local/stores.geojson" });
    renderAt("?m=profiles&lad=E08000003");
    await within(kpis()).findByText("588,300", {}, { timeout: 20_000 });
    expect(
      await screen.findByText("The store network could not be loaded", {}, { timeout: 20_000 }),
    ).toBeInTheDocument();
    expect(kpi("Mapped grocery stores")).toHaveAttribute("data-state", "error");
    expect(kpi("Registered care homes (CQC)")).toHaveTextContent("86");
  });
});
