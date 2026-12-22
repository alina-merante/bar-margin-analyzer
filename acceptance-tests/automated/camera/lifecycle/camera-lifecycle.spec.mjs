import { test, expect } from "../../../../frontend/node_modules/@playwright/test/index.mjs";

test.beforeEach(async ({ page }) => {
  await page.route("**/__camera-test__", route =>
    route.fulfill({
      contentType: "text/html",
      body: '<html><head><meta name="viewport" content="width=device-width, initial-scale=1"></head><body><div id="test-root"></div></body></html>'
    })
  );

  await page.goto("/__camera-test__");

  await page.evaluate(async () => {
    const runtime = (await import("/@react-refresh")).default;

    runtime.injectIntoGlobalHook(window);
    window.$RefreshReg$ = () => {};
    window.$RefreshSig$ = () => type => type;
    window.__vite_plugin_react_preamble_installed__ = true;

    const harness = await import("/tests/browser/cameraHarness.jsx");
    await harness.setup();
  });
});

test("AT-CAM-01: stabilita geometrica e dieci aperture", async ({ page }) => {
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));

  const trigger = page.getByRole("button", {
    name: "Apri fotocamera test"
  });

  const dialog = page.getByRole("dialog");
  const shutter = dialog.getByRole("button", {
    name: "Scatta foto", exact: true
  });

  for (let i = 0; i < 10; i++) {
    await page.evaluate(() => {
      window.cameraSamples = [];
      window.cameraSampling = true;

      function sample() {
        if (!window.cameraSampling) return;

        const dialog = document.querySelector(".camera-capture-dialog");

        if (dialog?.open) {
          const r = dialog.getBoundingClientRect();
          const css = getComputedStyle(dialog);

          const video = dialog.querySelector(
            "video.camera-video-ready"
          );

          const visible =
            css.visibility !== "hidden" &&
            css.display !== "none" &&
            Number(css.opacity) > 0;

          window.cameraSamples.push({
            x: r.x, y: r.y,
            width: r.width, height: r.height,
            visible,
            ready: Boolean(
              video &&
              video.readyState >= 2 &&
              video.videoWidth &&
              video.videoHeight
            )
          });
        }

        requestAnimationFrame(sample);
      }

      requestAnimationFrame(sample);
    });

    await trigger.click();
    await expect(dialog).toBeVisible();

    await expect.poll(() =>
      page.evaluate(() => window.cameraHarness.requests.length)
    ).toBe(i + 1);

    await expect.poll(() =>
      page.evaluate(() => window.cameraSamples.length)
    ).toBeGreaterThan(0);

    await page.evaluate(index =>
      window.cameraHarness.resolve(index), i
    );

    await expect(shutter).toBeEnabled();

    await expect(dialog.locator(
      "video.camera-video-ready"
    )).toBeVisible();

    await expect.poll(() =>
      page.evaluate(() =>
        window.cameraSamples.filter(s => s.visible).length
      )
    ).toBeGreaterThanOrEqual(3);

    const allSamples = await page.evaluate(() => {
      window.cameraSampling = false;
      return window.cameraSamples;
    });

    const samples = allSamples.filter(s => s.visible);

    expect(samples.length).toBeGreaterThanOrEqual(3);

    expect(
      samples.every(s => s.ready),
      "Finestra visibile prima che la fotocamera sia pronta"
    ).toBe(true);

    for (const key of ["x", "y", "width", "height"]) {
      const values = samples.map(sample => sample[key]);
      const variation = Math.max(...values) - Math.min(...values);

      expect(variation, `Apertura ${i + 1}: ${key}`).toBeLessThanOrEqual(2);
    }

    await dialog.getByRole("button", {
      name: "Chiudi fotocamera"
    }).click();

    await expect(dialog).not.toBeVisible();
    await expect(trigger).toBeEnabled();

    await expect.poll(() =>
      page.evaluate(() => window.cameraHarness.activeTracks())
    ).toBe(0);
  }

  expect(errors).toEqual([]);
});

test("AT-CAM-02: caricamento, annullamento e permessi", async ({ page }) => {
  const trigger = page.getByRole("button", {
    name: "Apri fotocamera test"
  });

  const dialog = page.getByRole("dialog");
  const loading = dialog.getByText("Apertura fotocamera...", {
    exact: true
  });

  await trigger.click();
  await expect(dialog).toBeVisible();
  await expect(loading).toHaveCount(0);
  await expect(loading).toBeVisible();

  await dialog.getByRole("button", {
    name: "Chiudi fotocamera"
  }).click();

  await expect(trigger).toBeEnabled();

  await page.evaluate(() => window.cameraHarness.resolve(0));

  await expect.poll(() =>
    page.evaluate(() => window.cameraHarness.activeTracks())
  ).toBe(0);

  await expect(dialog).not.toBeVisible();

  await trigger.click();

  await expect.poll(() =>
    page.evaluate(() => window.cameraHarness.requests.length)
  ).toBe(2);

  await page.evaluate(() => window.cameraHarness.reject(1));

  await expect(dialog.getByRole("alert")).toContainText(
    "Accesso alla fotocamera negato"
  );

  await expect(dialog.getByRole("button", {
    name: "Seleziona immagine"
  })).toBeVisible();

  await dialog.getByRole("button", {
    name: "Chiudi fotocamera"
  }).click();

  await expect(trigger).toBeEnabled();
});

test("AT-CAM-03: scatto, ripetizione e conferma", async ({ page }) => {
  const trigger = page.getByRole("button", {
    name: "Apri fotocamera test"
  });

  const dialog = page.getByRole("dialog");
  const shutter = dialog.getByRole("button", {
    name: "Scatta foto", exact: true
  });

  await trigger.click();

  await expect.poll(() =>
    page.evaluate(() => window.cameraHarness.requests.length)
  ).toBe(1);

  await page.evaluate(() => window.cameraHarness.resolve(0));
  await expect(shutter).toBeEnabled();

  const initial = await dialog.boundingBox();

  await shutter.click();

  await expect(dialog.getByAltText(
    "Anteprima foto acquisita"
  )).toBeVisible();

  const preview = await dialog.boundingBox();

  for (const key of ["x", "y", "width", "height"]) {
    expect(Math.abs(initial[key] - preview[key])).toBeLessThanOrEqual(2);
  }

  const retry = dialog.getByRole("button", { name: "Ripeti foto" });
  const confirm = dialog.getByRole("button", { name: "Usa foto" });

  const retryBox = await retry.boundingBox();
  const confirmBox = await confirm.boundingBox();

  expect(Math.abs(retryBox.width - confirmBox.width)).toBeLessThanOrEqual(2);
  expect(Math.abs(retryBox.height - confirmBox.height)).toBeLessThanOrEqual(2);

  await retry.click();

  await expect.poll(() =>
    page.evaluate(() => window.cameraHarness.requests.length)
  ).toBe(2);

  await page.evaluate(() => window.cameraHarness.resolve(1));

  await expect(shutter).toBeEnabled();
  await shutter.click();
  await confirm.click();

  await expect(dialog).not.toBeVisible();

  await expect.poll(() =>
    page.evaluate(() => window.cameraHarness.captures.length)
  ).toBe(1);

  const capture = await page.evaluate(() =>
    window.cameraHarness.captures[0]
  );

  expect(capture.type).toBe("image/jpeg");
  expect(capture.size).toBeGreaterThan(0);

  await expect.poll(() =>
    page.evaluate(() => window.cameraHarness.activeTracks())
  ).toBe(0);
});


test("AT-CAM-04: proporzioni anteprima e assenza zoom", async ({ page }) => {
  const trigger = page.getByRole("button", {
    name: "Apri fotocamera test"
  });

  const dialog = page.getByRole("dialog");
  const video = dialog.locator("video.camera-video-ready");

  const baseline = await page.evaluate(() => ({
    scale: window.visualViewport.scale,
    scrollX: window.scrollX,
    scrollY: window.scrollY
  }));

  const resolutions = [
    [480, 640],
    [640, 480],
    [540, 960],
    [960, 540]
  ];

  for (const [index, [width, height]] of resolutions.entries()) {
    await trigger.click();
    await expect(dialog).toBeVisible();

    await expect.poll(() =>
      page.evaluate(() => window.cameraHarness.requests.length)
    ).toBe(index + 1);

    await page.evaluate(({ index, width, height }) =>
      window.cameraHarness.resolve(index, width, height),
      { index, width, height }
    );

    await expect(video).toBeVisible();

    const samples = await page.evaluate(async () => {
      const result = [];

      for (let i = 0; i < 30; i++) {
        await new Promise(resolve => requestAnimationFrame(resolve));

        const stage = document.querySelector(".camera-capture-stage");
        const video = stage.querySelector("video");
        const v = video.getBoundingClientRect();
        const s = stage.getBoundingClientRect();

        const fit = Math.min(
          stage.clientWidth / video.videoWidth,
          stage.clientHeight / video.videoHeight
        );

        result.push({
          width: v.width,
          height: v.height,
          expectedWidth: video.videoWidth * fit,
          expectedHeight: video.videoHeight * fit,
          centerX: v.x + v.width / 2 - s.x - s.width / 2,
          centerY: v.y + v.height / 2 - s.y - s.height / 2,
          scale: window.visualViewport.scale,
          overflow: document.documentElement.scrollWidth -
                    document.documentElement.clientWidth,
          opacity: Number(getComputedStyle(video).opacity)
        });
      }

      return result;
    });

    for (const sample of samples) {
      expect(Math.abs(
        sample.width - sample.expectedWidth
      )).toBeLessThanOrEqual(2);

      expect(Math.abs(
        sample.height - sample.expectedHeight
      )).toBeLessThanOrEqual(2);

      expect(Math.abs(sample.centerX)).toBeLessThanOrEqual(2);
      expect(Math.abs(sample.centerY)).toBeLessThanOrEqual(2);
      expect(Math.abs(sample.scale - baseline.scale)).toBeLessThan(0.01);
      expect(sample.overflow).toBeLessThanOrEqual(2);
      expect(sample.opacity).toBe(1);
    }

    for (const key of ["width", "height"]) {
      const values = samples.map(sample => sample[key]);

      expect(
        Math.max(...values) - Math.min(...values)
      ).toBeLessThanOrEqual(2);
    }

    await dialog.getByRole("button", {
      name: "Chiudi fotocamera"
    }).click();

    await expect(dialog).not.toBeVisible();
    await expect(trigger).toBeEnabled();

    await expect.poll(() =>
      page.evaluate(() => window.cameraHarness.activeTracks())
    ).toBe(0);

    const after = await page.evaluate(() => ({
      scale: window.visualViewport.scale,
      scrollX: window.scrollX,
      scrollY: window.scrollY
    }));

    expect(after).toEqual(baseline);
  }
});
