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

/** The data index as it was before the flood figures were published. */
function manifestWithoutFlood(): string {
  const manifest = JSON.parse(manifestText) as {
    snapshots: Record<string, string>;
    datasets: { id: string }[];
  };
  delete manifest.snapshots.hazard;
  manifest.datasets = manifest.datasets.filter((d) => d.id !== "hazard.flood_exposure");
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
const withoutFlood = { ...baseFiles, "data/manifest.json": manifestWithoutFlood() };

describe("Profile care homes (CQC) and flood risk (S45, S46), real data", { timeout: 40_000 }, () => {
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

  it("Great Yarmouth: the Agency's count first, then our estimates in both states", async () => {
    stubFetch(real);
    renderAt("?m=profiles&lad=E07000145");
    const card = await within(kpis()).findByRole(
      "article",
      { name: "People at risk of flooding (Environment Agency)" },
      { timeout: 20_000 },
    );
    expect(await within(card).findByText("17,700", {}, { timeout: 20_000 })).toBeInTheDocument();
    expect(card).toHaveTextContent(/14\.7 % of people · Dec 2026/);
    expect(places()).toHaveTextContent(
      /14\.7 % of people, in 7,419 homes\. 2,200 where .* Another 2,700 live where/,
    );
    expect(places()).toHaveTextContent(/so quote that one/);
    expect(places()).toHaveTextContent(/Do not read this as the worst case/);
    expect(places()).toHaveTextContent(/13\.2 % of residents\. None of them where the yearly chance/);
    expect(places()).toHaveTextContent(/without defences.*8,600.*8\.7 % of residents\. All of them/);
    expect(places()).toHaveTextContent(/more residents are exposed with defences than without/);
    // Never a difference between the two, which would read as people protected (or put at risk).
    expect(places()).not.toHaveTextContent("4,500");
  });

  it("Boston: the Agency counts 21,500 at risk where our estimate with defences is nobody", async () => {
    stubFetch(real);
    renderAt("?m=profiles&lad=E07000136");
    const card = await within(kpis()).findByRole(
      "article",
      { name: "People at risk of flooding (Environment Agency)" },
      { timeout: 20_000 },
    );
    await within(card).findByText("21,500", {}, { timeout: 20_000 });
    expect(card).toHaveTextContent(/27\.6 % of people/);
    expect(places()).toHaveTextContent(/failing or being overtopped/);
    expect(places()).toHaveTextContent(/That does not mean no risk/);
    expect(places()).toHaveTextContent(/64,700/);
    expect(places()).not.toHaveTextContent(/more residents are exposed with defences than without/);
  });

  it("the comparison gives the Agency's count and both estimates with shares, and the gap for another nation", async () => {
    stubFetch(real);
    renderAt("?m=profiles&lad=E08000003&cmp=S12000036");
    await within(kpis()).findByText("53,800", {}, { timeout: 20_000 });
    await userEvent.click(screen.getAllByRole("button", { name: /compar/i })[0]!);
    const row = (name: RegExp) => screen.getByRole("rowheader", { name }).closest("tr")!;
    expect(await screen.findByRole("rowheader", { name: /^People at risk of flooding/ })).toBeInTheDocument();
    expect(row(/^People at risk of flooding/)).toHaveTextContent(
      /53,800.*8\.2 % of people.*Data unavailable/,
    );
    expect(row(/our estimate\), defences working/)).toHaveTextContent(/49,200.*8\.9 % of residents/);
    expect(row(/our estimate\), without defences/)).toHaveTextContent(/49,200.*8\.9 % of residents/);
    expect(row(/our estimate\), without defences/)).toHaveTextContent(/Data unavailable/);
  });

  it("says when flood exposure is not published, in plain words", async () => {
    stubFetch(withoutFlood);
    renderAt("?m=profiles&lad=E08000003");
    await within(kpis()).findByText("588,300", {}, { timeout: 20_000 });
    expect(places()).toHaveTextContent(/The flood exposure figures have not been published yet/);
    expect(document.body).not.toHaveTextContent(/gate G22/);
  });

  it("states the England-only coverage for the other nations, never zeros (P11)", async () => {
    stubFetch(real);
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
