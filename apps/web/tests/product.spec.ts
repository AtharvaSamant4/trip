import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import path from "node:path";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";

test("open album creates a session automatically and accepts one consented selfie without enrollment", async ({
  page,
}) => {
  let session = false,
    searches = 0,
    submitted = false,
    ready = 10;
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const endpoint = new URL(request.url()).pathname;
    if (endpoint.endsWith("/info"))
      return route.fulfill({
        json: {
          title: "Open trip",
          mode: "real",
          open_access: true,
          recognition_mode: "direct",
          source_visibility: "public_link",
        },
      });
    if (endpoint.endsWith("/session")) {
      if (request.method() === "POST") session = true;
      if (request.method() === "DELETE") {
        session = false;
        return route.fulfill({ status: 204 });
      }
      return route.fulfill({
        status: session ? 200 : 401,
        json: {
          mode: "real",
          album: {
            total: 12,
            ready,
            by_kind: {
              photo: { ready: 9, total: 10 },
              video: { ready: 1, total: 2 },
            },
            failed: 0,
            syncing: ready !== 12,
            indexing: 12 - ready,
            consent_enabled: true,
          },
        },
      });
    }
    if (endpoint.endsWith("/searches")) {
      if (request.method() === "POST") {
        searches++;
        submitted = true;
        const body = request.postDataBuffer()!.toString();
        expect((body.match(/name="references"/g) || []).length).toBe(1);
        expect(body).toContain('name="consent"');
        return route.fulfill({
          status: 202,
          json: { id: "open-selfie", mode: "real", status: "pending" },
        });
      }
      return route.fulfill({ json: { items: [] } });
    }
    if (endpoint.endsWith("/open-selfie"))
      return route.fulfill({
        json: {
          id: "open-selfie",
          mode: "real",
          status: "ready",
          album_complete: false,
          indexed_media_count: 10,
          items: [],
          total: 0,
        },
      });
    throw new Error(`Unexpected visitor route ${endpoint}`);
  });
  await page.goto("/");
  await expect(page.getByLabel("Upload reference photos")).toBeAttached();
  await expect(page.getByLabel("Trip access code")).toHaveCount(0);
  await expect(page.getByText("Upload one clear selfie.")).toBeVisible();
  await expect(
    page.getByRole("status").filter({ hasText: "10 of 12 files ready" }),
  ).toBeVisible();
  const picker = page.getByLabel("Upload reference photos");
  await expect(
    page.getByText("Photos: 9 of 10 · Videos: 1 of 2"),
  ).toBeVisible();
  await expect(picker).not.toHaveAttribute("multiple");
  await picker.setInputFiles(
    path.join(__dirname, "../../api/tests/fixtures/synthetic-pair.png"),
  );
  await expect(
    page.getByRole("button", { name: "Find my photos & videos" }),
  ).toBeDisabled();
  await page.getByRole("checkbox", { name: /I consent/ }).check();
  await page.getByRole("button", { name: "Find my photos & videos" }).click();
  await expect.poll(() => submitted).toBe(true);
  expect(searches).toBe(1);
  ready = 12;
  await expect(
    page.getByText(/This search covers the 10 files ready at search time/),
  ).toBeVisible();
  await page.getByRole("button", { name: "Your face, your choice" }).click();
  await expect(
    page.getByText(/publicly accessible through Google Drive/),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Delete my session & search data" })
    .click();
  await expect(
    page.getByRole("button", { name: "Start a new search", exact: true }),
  ).toBeVisible();
  await expect(page.getByLabel("Trip access code")).toHaveCount(0);
});

test("missing calibration blocks photos before upload and can be checked again", async ({
  page,
}) => {
  let unlocked = false;
  let calibrated = false;
  let uploads = 0;
  const message =
    "Photo search is not ready yet. Ask the trip administrator to finish recognition calibration.";
  await page.route("**/api/v1/**", (route) => {
    const endpoint = new URL(route.request().url()).pathname;
    if (endpoint.endsWith("/info"))
      return route.fulfill({ json: { title: "Private trip", mode: "real" } });
    if (endpoint.endsWith("/access")) {
      unlocked = true;
      return route.fulfill({ status: 201, json: { mode: "real" } });
    }
    if (endpoint.endsWith("/session"))
      return route.fulfill({
        status: unlocked ? 200 : 401,
        json: {
          mode: "real",
          search_setup_message: calibrated ? null : message,
        },
      });
    if (route.request().method() === "POST") uploads++;
    return route.fulfill({ json: { items: [] } });
  });
  await page.goto("/");
  await page.getByLabel("Trip access code").fill("private-test-code");
  await page.getByRole("button", { name: "Open our album" }).click();
  await expect(
    page.getByRole("heading", { name: "Search is being prepared." }),
  ).toBeVisible();
  await expect(page.getByText(message)).toBeVisible();
  await expect(page.getByLabel("Upload reference photos")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Re-enter code" })).toHaveCount(
    0,
  );
  await page.reload();
  await expect(page.getByText(message)).toBeVisible();
  await page.getByRole("button", { name: "Check again" }).click();
  await expect(page.getByLabel("Upload reference photos")).toHaveCount(0);
  calibrated = true;
  await page.getByRole("button", { name: "Check again" }).click();
  await expect(page.getByLabel("Upload reference photos")).toBeAttached();
  expect(uploads).toBe(0);
});

test("expired upload session offers code entry", async ({ page }) => {
  await page.route("**/api/v1/**", (route) => {
    const endpoint = new URL(route.request().url()).pathname;
    if (endpoint.endsWith("/info"))
      return route.fulfill({ json: { title: "Private trip", mode: "real" } });
    if (endpoint.endsWith("/session"))
      return route.fulfill({ json: { mode: "real" } });
    if (route.request().method() === "POST")
      return route.fulfill({
        status: 401,
        json: { detail: "Your session expired." },
      });
    return route.fulfill({ json: { items: [] } });
  });
  await page.goto("/");
  await page
    .getByLabel("Upload reference photos")
    .setInputFiles(
      path.join(__dirname, "../../api/tests/fixtures/synthetic-pair.png"),
    );
  await page.getByRole("checkbox", { name: /I consent/ }).check();
  await page.getByRole("button", { name: "Find my photos & videos" }).click();
  await expect(
    page.getByRole("alert").filter({ hasText: "Your session expired." }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Re-enter code" }).click();
  await expect(page.getByLabel("Trip access code")).toBeVisible();
});

test("real-mode upload, measured progress, photo/video results, seek, selection and export", async ({
  page,
}) => {
  test.setTimeout(90_000);
  const server = createServer((request, response) => {
    response.writeHead(200, {
      "Content-Type": "application/zip",
      "Content-Disposition": "attachment; filename=trip-memories.zip",
    });
    response.end(
      Buffer.from("504b0506000000000000000000000000000000000000", "hex"),
    );
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const downloadUrl = `http://127.0.0.1:${(server.address() as AddressInfo).port}/trip-memories.zip`;
  try {
    let unlocked = false,
      searches = 0,
      exports = 0,
      submitted = false;
    const video = readFileSync(path.join(__dirname, "fixtures/player.mp4"));
    await page.route("**/test-player.mp4", (route) =>
      route.fulfill({
        contentType: "video/mp4",
        headers: { "Accept-Ranges": "bytes" },
        body: video,
      }),
    );
    await page.route("**/api/v1/**", async (route) => {
      const url = new URL(route.request().url());
      const endpoint = url.pathname;
      const json = (data: unknown, status = 200) =>
        route.fulfill({ status, json: data });
      if (endpoint.endsWith("/info"))
        return json({ title: "Our mountain trip", mode: "real" });
      if (endpoint.endsWith("/access")) {
        unlocked = true;
        return json({ mode: "real" }, 201);
      }
      if (endpoint.endsWith("/session"))
        return json({ mode: "real" }, unlocked ? 200 : 401);
      if (endpoint.endsWith("/searches")) {
        if (route.request().method() === "POST") {
          submitted = true;
          return json(
            { id: "real-search", mode: "real", status: "pending" },
            202,
          );
        }
        return json({
          items: submitted
            ? [
                {
                  id: "real-search",
                  created_at: new Date().toISOString(),
                  status: "ready",
                },
              ]
            : [],
        });
      }
      if (endpoint.endsWith("/downloads")) {
        return json({ id: "real-export", status: "pending" }, 202);
      }
      if (endpoint.endsWith("/downloads/real-export")) {
        exports++;
        return json(
          exports < 2
            ? {
                id: "real-export",
                status: "running",
                progress: { completed: 1, total: 2, status: "running" },
              }
            : {
                id: "real-export",
                status: "ready",
                download_url: downloadUrl,
              },
        );
      }
      if (endpoint.endsWith("/ready-file"))
        return route.fulfill({
          contentType: "application/zip",
          headers: {
            "Content-Disposition": "attachment; filename=trip-memories.zip",
          },
          body: "fixture archive",
        });
      searches++;
      if (searches === 1)
        return json({
          id: "real-search",
          mode: "real",
          status: "pending",
          progress: { completed: 0, total: 1, status: "running" },
          items: [],
        });
      return json({
        id: "real-search",
        mode: "real",
        status: "ready",
        total: 2,
        photos: 1,
        videos: 1,
        items: [
          {
            id: "photo",
            kind: "photo",
            filename: "original-coast.jpg",
            title: "original-coast.jpg",
            timestamps: [],
            preview_url: "/coast.svg",
            original_url: "/coast.svg",
            download_url: "/coast.svg",
          },
          {
            id: "video",
            kind: "video",
            filename: "evening.mp4",
            title: "evening.mp4",
            timestamps: [0, 4000],
            duration_seconds: 8,
            preview_url: "/coast.svg",
            original_url: "/test-player.mp4",
            playback_url: "/test-player.mp4",
            download_url: "/test-player.mp4",
          },
        ],
      });
    });
    await page.goto("/");
    await page.getByLabel("Trip access code").fill("our-private-code");
    await page.getByRole("button", { name: "Open our album" }).click();
    await expect(page.getByLabel("Take a selfie")).toHaveAttribute(
      "capture",
      "user",
    );
    await page
      .getByLabel("Upload reference photos")
      .setInputFiles(
        path.join(__dirname, "../../api/tests/fixtures/synthetic-pair.png"),
      );
    await expect(page.getByAltText("Reference photo 1")).toBeVisible();
    await page.getByRole("checkbox", { name: /I consent/ }).check();
    await page.getByRole("button", { name: "Find my photos & videos" }).click();
    await expect(
      page.getByText("Finding your memories", { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("heading", { name: /Your memories/, level: 2 }),
    ).toBeVisible({ timeout: 15000 });
    await expect(
      page.getByText("1 photograph · 1 video · Complete originals"),
    ).toBeVisible();
    await expect(
      page.getByRole("link", { name: "Download original-coast.jpg" }),
    ).toHaveAttribute("href", "/coast.svg");
    await page
      .getByRole("button", { name: "Jump to 00:04 in evening.mp4" })
      .click();
    await expect(
      page.getByRole("dialog", { name: "evening.mp4" }),
    ).toBeVisible();
    await expect
      .poll(() =>
        page
          .locator("video")
          .evaluate((element: HTMLVideoElement) => element.currentTime),
      )
      .toBeGreaterThanOrEqual(3.8);
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Videos", exact: true }).click();
    await expect(
      page.getByRole("button", { name: "View original-coast.jpg" }),
    ).toHaveCount(0);
    await page
      .getByRole("button", { name: "Select all videos", exact: true })
      .click();
    await expect(page.getByText("1 selected", { exact: true })).toBeVisible();
    await page
      .getByRole("button", { name: "Download selected", exact: true })
      .click();
    await expect(
      page.getByRole("link", { name: "Download ready file" }),
    ).toBeVisible({ timeout: 15000 });
    const saving = page.waitForEvent("download");
    await page.getByRole("link", { name: "Download ready file" }).click();
    expect((await saving).suggestedFilename()).toBe("trip-memories.zip");
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
  } finally {
    await new Promise<void>((resolve, reject) =>
      server.close((error) => (error ? reject(error) : resolve())),
    );
  }
});

test("real-mode empty and failed searches provide recovery controls", async ({
  page,
}) => {
  let searches = 0;
  await page.route("**/api/v1/**", (route) => {
    const endpoint = new URL(route.request().url()).pathname;
    if (endpoint.endsWith("/session"))
      return route.fulfill({ json: { mode: "real" } });
    if (endpoint.endsWith("/info"))
      return route.fulfill({ json: { title: "Private trip", mode: "real" } });
    if (endpoint.endsWith("/searches"))
      return route.fulfill({
        json: {
          items: [
            {
              id: "empty",
              status: "ready",
              created_at: new Date().toISOString(),
            },
            {
              id: "failed",
              status: "failed",
              created_at: new Date().toISOString(),
            },
          ],
        },
      });
    if (endpoint.endsWith("/failed"))
      return route.fulfill({
        json: {
          id: "failed",
          mode: "real",
          status: "failed",
          items: [],
          message: "Use a sharper reference with exactly one face.",
        },
      });
    searches++;
    return route.fulfill({
      json: {
        id: "empty",
        mode: "real",
        status: "ready",
        total: 0,
        photos: 0,
        videos: 0,
        items: [],
      },
    });
  });
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "No matching memories yet" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Try another photo" }),
  ).toBeEnabled();
  await page
    .getByLabel("Previous searches in this session")
    .selectOption("failed");
  await expect(
    page.getByRole("heading", { name: /Your memories/, level: 2 }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("alert").filter({ hasText: "Use a sharper reference" }),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Re-enter code" })).toHaveCount(
    0,
  );
  expect(searches).toBeGreaterThan(0);
});
