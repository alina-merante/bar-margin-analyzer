import { test, expect } from "../../../../frontend/node_modules/@playwright/test/index.mjs";

const LIMIT = {
  response: 150,
  ready: 300,
  capture: 300,
  confirm: 300,
  close: 150,
  geometry: 1
};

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

    window.cameraProbe = {
      samples: [],
      running: false,
      frame: null
    };

    window.startCameraProbe = () => {
      const probe = window.cameraProbe;
      cancelAnimationFrame(probe.frame);
      probe.samples = [];
      probe.running = true;

      function sample() {
        if (!probe.running) return;

        const dialog = document.querySelector(".camera-capture-dialog");
        const video = dialog?.querySelector("video");
        const img = dialog?.querySelector("img");
        const stage = dialog?.querySelector(".camera-capture-stage");
        const trigger = document.querySelector(
          'button[aria-label="Apri fotocamera test"]'
        );

        const visible = element => {
          if (!element || !element.getClientRects().length) return false;
          for (let node = element; node; node = node.parentElement) {
            const css = getComputedStyle(node);
            if (
              css.display === "none" ||
              css.visibility === "hidden" ||
              Number(css.opacity) === 0
            ) return false;
          }
          return true;
        };

        const rect = element => {
          if (!element) return null;
          const { x, y, width, height } =
            element.getBoundingClientRect();
          return { x, y, width, height };
        };

        probe.samples.push({
          time: performance.now(),
          open: Boolean(dialog?.open),
          visible: visible(dialog),
          video: visible(video) && video.readyState >= 2,
          image: visible(img) && img.complete && img.naturalWidth > 0,
          dialog: rect(dialog),
          stage: rect(stage),
          triggerText: trigger?.textContent.trim(),
          busy: trigger?.disabled,
          scale: window.visualViewport?.scale ?? 1,
          scrollX: window.scrollX,
          scrollY: window.scrollY,
          requests: window.cameraHarness.requests.length,
          captures: window.cameraHarness.captures.length,
          tracks: window.cameraHarness.activeTracks()
        });

        probe.frame = requestAnimationFrame(sample);
      }

      sample();
    };

    window.stopCameraProbe = () => {
      window.cameraProbe.running = false;
      cancelAnimationFrame(window.cameraProbe.frame);
      return window.cameraProbe.samples;
    };
  });

  await expect(trigger(page)).toBeEnabled();
});

function trigger(page) {
  return page.getByRole("button", {
    name: "Apri fotocamera test"
  });
}

function dialog(page) {
  return page.locator(".camera-capture-dialog");
}

function shutter(page) {
  return dialog(page).getByRole("button", {
    name: "Scatta foto", exact: true
  });
}

function retry(page) {
  return dialog(page).getByRole("button", {
    name: "Ripeti foto", exact: true
  });
}

function confirm(page) {
  return dialog(page).getByRole("button", {
    name: "Usa foto", exact: true
  });
}

function close(page) {
  return dialog(page).getByRole("button", {
    name: "Chiudi fotocamera"
  });
}

async function requests(page, count) {
  await expect.poll(() =>
    page.evaluate(() => window.cameraHarness.requests.length)
  ).toBe(count);
}

async function tracks(page, count) {
  await expect.poll(() =>
    page.evaluate(() => window.cameraHarness.activeTracks())
  ).toBe(count);
}

async function captures(page, count) {
  await expect.poll(() =>
    page.evaluate(() => window.cameraHarness.captures.length)
  ).toBe(count);
}

async function resolve(page, index, width = 640, height = 480) {
  return page.evaluate(({ index, width, height }) => {
    const time = performance.now();
    window.cameraHarness.resolve(index, width, height);
    return time;
  }, { index, width, height });
}

async function ready(page) {


  try {
    await expect(shutter(page)).toBeEnabled();
  } catch (error) {
    console.log("[CAMERA DIAGNOSTICA]", JSON.stringify(
      await page.evaluate(() => {
        const d = document.querySelector(".camera-capture-dialog");
        const v = d?.querySelector("video");

        return {
          requests: window.cameraHarness.requests.length,
          activeTracks: window.cameraHarness.activeTracks(),
          dialogOpen: d?.open,
          dialogClass: d?.className,
          dialogOpacity: d ? getComputedStyle(d).opacity : null,
          videoPresent: Boolean(v),
          videoReadyState: v?.readyState,
          videoPaused: v?.paused,
          videoWidth: v?.videoWidth,
          videoHeight: v?.videoHeight,
          videoVisibility: v ? getComputedStyle(v).visibility : null,
          videoOpacity: v ? getComputedStyle(v).opacity : null,
          hasStream: Boolean(v?.srcObject),
          tracks: v?.srcObject?.getTracks().map(t => ({
            readyState: t.readyState,
            enabled: t.enabled,
            muted: t.muted
          }))
        };
      }), null, 2
    ));
    throw error;
  }
  await expect(dialog(page).locator(
    "video.camera-video-ready"
  )).toBeVisible();

  const playback = await page.evaluate(() => ({
    adapted: window.cameraHarness.playbackAdapted,
    checks: window.cameraHarness.playbackChecks
  }));

  if (playback.adapted) {
    expect(playback.checks.length).toBeGreaterThan(0);

    for (const check of playback.checks) {
      expect(check.visibility).toBe("hidden");
      expect(check.opacity).toBe("0");
    }
  }
}

async function openCamera(page, index = 0, width = 640, height = 480) {
  await trigger(page).click();
  await requests(page, index + 1);
  await resolve(page, index, width, height);
  await ready(page);
}

async function takePhoto(page) {
  await shutter(page).click();
  await expect(dialog(page).locator("img")).toBeVisible();
  await expect(retry(page)).toBeEnabled();
  await expect(confirm(page)).toBeEnabled();
}

async function startProbe(page) {
  await page.evaluate(() => window.startCameraProbe());
}

async function stopProbe(page, name) {
  const samples = await page.evaluate(() => window.stopCameraProbe());

  await test.info().attach(name, {
    body: JSON.stringify(samples, null, 2),
    contentType: "application/json"
  });

  return samples;
}

function stable(samples, reference) {
  expect(samples.length).toBeGreaterThan(0);

  for (const sample of samples) {
    for (const key of ["x", "y", "width", "height"]) {
      expect.soft(
        Math.abs(sample.dialog[key] - reference[key]),
        `Geometria ${key}`
      ).toBeLessThanOrEqual(LIMIT.geometry);
    }
  }
}

async function geometry(page) {
  return page.evaluate(() => {
    const d = document.querySelector(".camera-capture-dialog");
    const s = d.querySelector(".camera-capture-stage");
    const h = d.querySelector(".camera-capture-header");
    const a = d.querySelector(".camera-capture-actions");
    const media = s.querySelector("video, img");

    const rect = e => {
      const r = e.getBoundingClientRect();
      return {
        x: r.x, y: r.y, width: r.width,
        height: r.height, right: r.right, bottom: r.bottom
      };
    };

    const width = media.videoWidth || media.naturalWidth;
    const height = media.videoHeight || media.naturalHeight;
    const stage = rect(s);
    const fit = Math.min(stage.width / width, stage.height / height);

    return {
      dialog: rect(d),
      stage,
      header: rect(h),
      actions: rect(a),
      media: rect(media),
      sourceWidth: width,
      sourceHeight: height,
      fittedWidth: width * fit,
      fittedHeight: height * fit,
      viewportWidth: document.documentElement.clientWidth,
      viewportHeight: window.visualViewport?.height ?? innerHeight,
      objectFit: getComputedStyle(media).objectFit
    };
  });
}

function checkGeometry(g) {
  const near = (a, b, label) =>
    expect.soft(Math.abs(a - b), label)
      .toBeLessThanOrEqual(LIMIT.geometry);

  near(g.stage.width, g.fittedWidth, "Bande laterali");
  near(g.stage.height, g.fittedHeight, "Bande verticali");

  near(g.header.x, g.stage.x, "Allineamento header");
  near(g.header.width, g.stage.width, "Larghezza header");

  near(g.actions.x, g.stage.x, "Allineamento pulsanti");
  near(g.actions.width, g.stage.width, "Larghezza pulsanti");

  near(g.media.x, g.stage.x, "Posizione immagine");
  near(g.media.y, g.stage.y, "Posizione immagine verticale");
  near(g.media.width, g.stage.width, "Larghezza immagine");
  near(g.media.height, g.stage.height, "Altezza immagine");

  near(
    g.stage.y - g.header.bottom,
    g.actions.y - g.stage.bottom,
    "Simmetria spazi verticali"
  );

  near(
    g.stage.x - g.dialog.x,
    g.dialog.right - g.stage.right,
    "Simmetria margini laterali"
  );

  expect.soft(g.objectFit).toBe("contain");
  expect.soft(g.dialog.x).toBeGreaterThanOrEqual(0);
  expect.soft(g.dialog.y).toBeGreaterThanOrEqual(0);
  expect.soft(g.dialog.right).toBeLessThanOrEqual(g.viewportWidth + 1);
  expect.soft(g.dialog.bottom).toBeLessThanOrEqual(g.viewportHeight + 1);
}

test("CAM-F01/F02/F18: click ripetuti e testo originale", async ({ page }) => {
  await startProbe(page);

  await trigger(page).evaluate(button => {
    for (let i = 0; i < 10; i++) button.click();
  });

  await requests(page, 1);
  await expect(trigger(page)).toBeDisabled();

  await page.waitForTimeout(800);
  await resolve(page, 0);
  await ready(page);

  const samples = await stopProbe(page, "opening");

  for (const sample of samples) {
    expect.soft(sample.triggerText).toBe("Scatta foto");
    expect.soft(sample.requests).toBeLessThanOrEqual(1);
  }

  await close(page).click();
  await tracks(page, 0);
});

test("CAM-F03/F04/F05/F06: dieci ripetizioni e conferma unica", async ({ page }) => {
  await openCamera(page);

  for (let i = 0; i < 10; i++) {
    await takePhoto(page);
    await tracks(page, 0);
    await captures(page, 0);

    const reference = await dialog(page).boundingBox();

    await startProbe(page);
    await retry(page).click();
    await requests(page, i + 2);

    await page.waitForTimeout(750);

    await resolve(page, i + 1);
    await ready(page);

    const samples = await stopProbe(page, `retry-${i + 1}`);

    stable(samples, reference);

    for (const sample of samples) {
      expect.soft(sample.open).toBe(true);
      expect.soft(sample.visible).toBe(true);
      expect.soft(sample.video || sample.image).toBe(true);
      expect.soft(sample.tracks).toBeLessThanOrEqual(1);
    }
  }

  await takePhoto(page);

  await confirm(page).evaluate(button => {
    button.click();
    button.click();
  });

  await captures(page, 1);
  await tracks(page, 0);

  const file = await page.evaluate(() => window.cameraHarness.captures[0]);

  expect(file.type).toBe("image/jpeg");
  expect(file.name).toMatch(/\.jpg$/);
  expect(file.size).toBeGreaterThan(0);
});

for (const method of ["X", "Escape"]) {
  test(`CAM-F07/F08/F10: annullamento tramite ${method}`, async ({ page }) => {
    await openCamera(page);
    await takePhoto(page);

    if (method === "X") await close(page).click();
    else await page.keyboard.press("Escape");

    await expect(dialog(page)).not.toHaveAttribute("open", "");
    await expect(trigger(page)).toBeEnabled();
    await tracks(page, 0);
    await captures(page, 0);
  });
}

test("CAM-F09/F17: annullamento durante avvio e riapertura", async ({ page }) => {
  await trigger(page).click();
  await requests(page, 1);

  await page.keyboard.press("Escape");
  await expect(trigger(page)).toBeEnabled();

  await trigger(page).click();
  await requests(page, 2);

  await resolve(page, 0);
  await tracks(page, 0);

  await resolve(page, 1);
  await ready(page);
  await tracks(page, 1);

  await close(page).click();
  await tracks(page, 0);
});

for (const errorName of ["NotAllowedError", "NotFoundError"]) {
  test(`CAM-F11/F12/F13/F14: fallback ${errorName}`, async ({ page }) => {
    await trigger(page).click();
    await requests(page, 1);

    await page.evaluate(name => {
      window.cameraHarness.reject(0, name);
    }, errorName);

    await expect(dialog(page).getByRole("alert")).toBeVisible();

    const fallback = dialog(page).getByRole("button", {
      name: "Seleziona immagine"
    });

    await expect(fallback).toBeEnabled();

    const chooserPromise = page.waitForEvent("filechooser");
    await fallback.click();
    const chooser = await chooserPromise;

    await chooser.setFiles([]);
    await captures(page, 0);

    const secondChooser = page.waitForEvent("filechooser");
    await fallback.click();
    const selected = await secondChooser;

    await selected.setFiles({
      name: "documento.png",
      mimeType: "image/png",
      buffer: Buffer.from(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a0uQAAAAASUVORK5CYII=",
        "base64"
      )
    });

    await captures(page, 1);
    await tracks(page, 0);
    await expect(trigger(page)).toBeEnabled();
  });
}

test("CAM-F15/P09: timeout e risposta tardiva", async ({ page }) => {
  await trigger(page).click();
  await requests(page, 1);

  await expect(dialog(page).getByRole("alert"))
    .toContainText("non si è avviata", { timeout: 16500 });

  await resolve(page, 0);
  await tracks(page, 0);
  await captures(page, 0);

  await close(page).click();
  await expect(trigger(page)).toBeEnabled();
});

test("CAM-F16: smontaggio con stream attivo", async ({ page }) => {
  await openCamera(page);
  await tracks(page, 1);

  await page.evaluate(() => window.cameraHarness.unmount());
  await tracks(page, 0);
});

test("CAM-F16: smontaggio durante richiesta pendente", async ({ page }) => {
  await trigger(page).click();
  await requests(page, 1);

  await page.evaluate(() => window.cameraHarness.unmount());
  await resolve(page, 0);
  await tracks(page, 0);
});

test("CAM-G01/G02/G03: apertura senza flash o zoom", async ({ page }) => {
  await startProbe(page);
  await trigger(page).click();
  await requests(page, 1);

  await page.waitForTimeout(850);

  await resolve(page, 0, 960, 540);
  await ready(page);
  await page.waitForTimeout(150);

  const samples = await stopProbe(page, "opening-frames");
  const visible = samples.filter(s => s.visible);
  const reference = await dialog(page).boundingBox();

  stable(visible, reference);

  for (const sample of visible) {
    expect.soft(sample.video || sample.image).toBe(true);
  }

  for (const sample of samples) {
    expect.soft(sample.scale).toBe(samples[0].scale);
    expect.soft(sample.scrollX).toBe(samples[0].scrollX);
    expect.soft(sample.scrollY).toBe(samples[0].scrollY);
  }

  const firstVisible = samples.findIndex(s => s.visible);
  expect(firstVisible).toBeGreaterThanOrEqual(0);

  for (const sample of samples.slice(firstVisible)) {
    expect.soft(sample.visible).toBe(true);
  }

  await close(page).click();
});

for (const [width, height] of [
  [640, 480], [480, 640], [960, 540], [540, 960]
]) {
  test(`CAM-G04/G07-G14: sorgente ${width}x${height}`, async ({ page }) => {
    await openCamera(page, 0, width, height);

    const live = await geometry(page);
    checkGeometry(live);

    await takePhoto(page);

    const photo = await geometry(page);
    checkGeometry(photo);

    for (const key of ["x", "y", "width", "height"]) {
      expect.soft(Math.abs(live.dialog[key] - photo.dialog[key]))
        .toBeLessThanOrEqual(LIMIT.geometry);
    }

    expect(photo.sourceWidth).toBe(width);
    expect(photo.sourceHeight).toBe(height);

    const a = await retry(page).boundingBox();
    const b = await confirm(page).boundingBox();

    expect.soft(Math.abs(a.width - b.width)).toBeLessThanOrEqual(1);
    expect.soft(Math.abs(a.height - b.height)).toBeLessThanOrEqual(1);

    await test.info().attach("geometry", {
      body: JSON.stringify({ live, photo }, null, 2),
      contentType: "application/json"
    });

    await close(page).click();
  });
}

test("CAM-G15/G16: rotazione live e dopo lo scatto", async ({ page }) => {
  const original = page.viewportSize();

  await openCamera(page, 0, 540, 960);

  await page.setViewportSize({
    width: original.height,
    height: original.width
  });

  await page.waitForTimeout(200);
  checkGeometry(await geometry(page));

  await takePhoto(page);

  await page.setViewportSize(original);
  await page.waitForTimeout(200);

  checkGeometry(await geometry(page));

  await close(page).click();
});

test("CAM-P01-P07/P10/P11: tempi operativi e stabilita", async ({ page }) => {
  const metrics = [];

  await page.evaluate(() => {
    window.measureCameraState = (start, predicate) =>
      new Promise((resolve, reject) => {
        let frame;

        const timeout = setTimeout(() => {
          cancelAnimationFrame(frame);
          reject(new Error("Stato fotocamera non raggiunto"));
        }, 5000);

        function sample() {
          if (predicate()) {
            const elapsed = performance.now() - start;
            clearTimeout(timeout);
            resolve(elapsed);
            return;
          }

          frame = requestAnimationFrame(sample);
        }

        sample();
      });
  });

  async function measurePreview(index) {
    const elapsed = await page.evaluate(async index => {
      const start = performance.now();

      window.cameraHarness.resolve(index);

      return window.measureCameraState(start, () => {
        const dialog = document.querySelector(
          ".camera-capture-dialog[open]"
        );

        const video = dialog?.querySelector(
          "video.camera-video-ready"
        );

        if (!video || video.readyState < 2) return false;

        if (!video.videoWidth || !video.videoHeight) return false;

        const shutter = dialog.querySelector(
          ".camera-capture-actions button"
        );

        if (!shutter || shutter.disabled) return false;

        for (let node = video; node; node = node.parentElement) {
          const css = getComputedStyle(node);

          if (
            css.display === "none" ||
            css.visibility === "hidden" ||
            Number(css.opacity) === 0
          ) return false;
        }

        return true;
      });
    }, index);

    // Le asserzioni rimangono, ma fuori dalla misurazione.
    await ready(page);

    return elapsed;
  }


  async function measureClick(button, action, predicate, limit) {
    const start = await button.evaluate(element => {
      const time = performance.now();
      element.click();
      return time;
    });

    await page.waitForFunction(predicate, null, {
      polling: "raf",
      timeout: 5000
    });

    const elapsed = await page.evaluate(
      time => performance.now() - time, start
    );

    metrics.push({ action, elapsed, limit });
    expect.soft(elapsed, action).toBeLessThanOrEqual(limit);
  }

  for (let i = 0; i < 10; i++) {
    await measureClick(
      trigger(page),
      "Risposta apertura",
      () => document.querySelector(
        'button[aria-label="Apri fotocamera test"]'
      ).disabled,
      LIMIT.response
    );

    await requests(page, i * 2 + 1);

    const elapsed = await measurePreview(i * 2);

    metrics.push({
      action: "Stream disponibile -> anteprima",
      elapsed,
      limit: LIMIT.ready
    });

    expect.soft(elapsed).toBeLessThanOrEqual(LIMIT.ready);

    await measureClick(
      shutter(page),
      "Scatto",
      () => {
        const img = document.querySelector(".camera-capture-stage img");
        return img?.complete && img.naturalWidth > 0;
      },
      LIMIT.capture
    );

    await measureClick(
      retry(page),
      "Risposta ripetizione",
      () => window.cameraHarness.requests.length % 2 === 0,
      LIMIT.response
    );

    const retryElapsed = await measurePreview(i * 2 + 1);

    metrics.push({
      action: "Ripetizione -> anteprima",
      elapsed: retryElapsed,
      limit: LIMIT.ready
    });

    expect.soft(retryElapsed).toBeLessThanOrEqual(LIMIT.ready);

    await takePhoto(page);

    if (i % 2 === 0) {
      await measureClick(
        confirm(page),
        "Conferma foto",
        () => !document.querySelector(".camera-capture-dialog").open,
        LIMIT.confirm
      );

      await captures(page, Math.floor(i / 2) + 1);
    } else {
      await measureClick(
        close(page),
        "Chiusura",
        () => !document.querySelector(".camera-capture-dialog").open,
        LIMIT.close
      );
    }

    await tracks(page, 0);
    await expect(trigger(page)).toBeEnabled();
  }

  console.log("CAMERA PERFORMANCE", JSON.stringify(metrics));

  await test.info().attach("performance", {
    body: JSON.stringify(metrics, null, 2),
    contentType: "application/json"
  });
});

test("CAM-P08: nessun messaggio prima di 600ms", async ({ page }) => {
  await trigger(page).click();
  await requests(page, 1);

  await page.waitForTimeout(300);

  await expect(dialog(page).getByText(
    "Apertura fotocamera...", { exact: true }
  )).toHaveCount(0);

  await resolve(page, 0);
  await ready(page);

  await expect(dialog(page).getByText(
    "Apertura fotocamera...", { exact: true }
  )).toHaveCount(0);

  await close(page).click();
});
