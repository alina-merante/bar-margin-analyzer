import {
  test, expect
} from "../../../../frontend/node_modules/@playwright/test/index.mjs";

const entries = [
  {
    name: "Caricamenti - Chiusure di cassa",
    path: "/upload",
    label: "Scatta foto chiusura di cassa"
  },
  {
    name: "Caricamenti - Fatture fornitori",
    path: "/upload",
    label: "Scatta foto fattura"
  },
  {
    name: "Fatture - Scatta foto",
    path: "/invoices",
    label: "Scatta foto fattura"
  }
];

const LIMIT = {
  geometry: 1,
  ready: 300,
  coldReady: 500,
  webkitColdDecode: 750,
  webkitWarmDecode: 300,
  capture: 300,
  response: 150
};

async function login(page, path) {
  await page.goto("/");

  await page.getByLabel("Email").fill(process.env.BMA_TEST_EMAIL);
  await page.getByLabel("Password").fill(process.env.BMA_TEST_PASSWORD);

  await page.getByRole("button", {
    name: "Accedi", exact: true
  }).click();

  const selection = page.getByRole("heading", {
    name: "Seleziona un bar"
  });

  await expect(
    selection.or(page.locator('nav a[href="/dashboard"]'))
  ).toBeVisible();

  if (await selection.isVisible()) {
    await page.getByRole("button", {
      name: process.env.BMA_TEST_BAR,
      exact: true
    }).click();
  }

  await expect(page).toHaveURL(/\/dashboard$/);
  await page.goto(path);
  await expect(page.locator("main")).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
}

async function installCamera(page, webkit) {
  await page.evaluate(webkit => {
    const requests = [];
    const streams = [];
  const framePumps = new WeakMap();
    const checks = [];

    const mediaDevices = navigator.mediaDevices;

    const mockGetUserMedia = () =>
      new Promise(resolve => {
        requests.push({ resolve });
      });

    Object.defineProperty(
      Object.getPrototypeOf(mediaDevices),
      "getUserMedia",
      {
        configurable: true,
        writable: true,
        value: mockGetUserMedia
      }
    );

    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      get: () => mediaDevices
    });

    if (navigator.mediaDevices.getUserMedia !== mockGetUserMedia) {
      throw new Error("Simulatore fotocamera non installato");
    }

    // Adattamento esclusivamente per lo stream sintetico WebKit.
    // Nessuna modifica alle dimensioni o all'opacità applicative.
    if (webkit) {
      const style = document.createElement("style");

      style.textContent = `
        video.camera-video-starting[data-test-playback="true"] {
          visibility: visible !important;
        }
      `;

      document.head.appendChild(style);

      let proto = HTMLVideoElement.prototype;

      while (
        proto &&
        !Object.getOwnPropertyDescriptor(proto, "srcObject")
      ) {
        proto = Object.getPrototypeOf(proto);
      }

      const original = Object.getOwnPropertyDescriptor(
        proto, "srcObject"
      );

      Object.defineProperty(proto, "srcObject", {
        ...original,
        set(value) {
          if (
            value &&
            this.matches("video.camera-video-starting") &&
            !this.dataset.testPlayback
          ) {
            const css = getComputedStyle(this);

            checks.push({
              opacity: css.opacity,
              visibility: css.visibility
            });

            this.dataset.testPlayback = "true";
            void getComputedStyle(this).visibility;
          }

          original.set.call(this, value);

        if (value) {
          framePumps.get(value)?.();
        }

          if (!value) {
            delete this.dataset.testPlayback;
          }
        }
      });
    }

    function resolve(index, width, height) {
      const canvas = document.createElement("canvas");
      canvas.width = width;
      canvas.height = height;

      canvas.style.cssText =
        "position:fixed;left:0;top:0;width:1px;height:1px;" +
        "pointer-events:none";

      document.body.appendChild(canvas);

      const ctx = canvas.getContext("2d");
      let frame = 0;

      function draw() {
        ctx.fillStyle = frame++ % 2 ? "#ff3030" : "#20ff70";
        ctx.fillRect(0, 0, width, height);
      }

      draw();

      const stream = canvas.captureStream(30);
      const track = stream.getVideoTracks()[0];

      function pumpFrame() {
        if (track.readyState !== "live") return;
        track.requestFrame?.();
        draw();
      }

      framePumps.set(stream, pumpFrame);
      pumpFrame();

      const timer = setInterval(() => {
        if (track.readyState === "ended") {
          clearInterval(timer);
          framePumps.delete(stream);
          canvas.remove();
          return;
        }

        pumpFrame();
      }, 33);

      streams.push(stream);
      requests[index].resolve(stream);

      return performance.now();
    }

    window.cameraIntegration = {
      requests,
      checks,
      resolve,
      activeTracks: () => streams.flatMap(
        s => s.getTracks()
      ).filter(t => t.readyState === "live").length
    };

    function rect(element) {
      if (!element) return null;
      const r = element.getBoundingClientRect();

      return {
        x: r.x, y: r.y,
        width: r.width, height: r.height,
        right: r.right, bottom: r.bottom
      };
    }

    function visible(element) {
      if (!element) return false;

      const r = element.getBoundingClientRect();
      if (!r.width || !r.height) return false;

      for (let e = element; e; e = e.parentElement) {
        const css = getComputedStyle(e);

        if (
          css.display === "none" ||
          css.visibility === "hidden" ||
          Number(css.opacity) < 0.99
        ) return false;
      }

      return true;
    }

    const probe = {
      samples: [],
      running: false
    };

    function sample() {
      if (!probe.running) return;

      const d = document.querySelector(
        "dialog.camera-capture-dialog[open]"
      );

      const stage = d?.querySelector(".camera-capture-stage");
      const video = stage?.querySelector("video");
      const image = stage?.querySelector("img");

      const videoVisible = visible(video);
      const imageVisible = visible(image);

      const usableVideo =
        videoVisible &&
        video.readyState >= 2 &&
        video.videoWidth > 0 &&
        video.videoHeight > 0;

      const usableImage =
        imageVisible &&
        image.complete &&
        image.naturalWidth > 0;

      const media = usableVideo
        ? video : usableImage ? image : null;

      probe.samples.push({
        time: performance.now(),
        open: Boolean(d),
        visible: visible(d),
        video: Boolean(usableVideo),
        rawVideoReady: Boolean(
          video && video.readyState >= 2 &&
          video.videoWidth > 0 && video.videoHeight > 0
        ),
        streamAttached: Boolean(video?.srcObject),
        image: Boolean(usableImage),
        dialog: rect(d),
        stage: rect(stage),
        header: rect(d?.querySelector(".camera-capture-header")),
        actions: rect(d?.querySelector(".camera-capture-actions")),
        media: rect(media),
        sourceWidth: media?.videoWidth || media?.naturalWidth || 0,
        sourceHeight: media?.videoHeight || media?.naturalHeight || 0,
        objectFit: media ? getComputedStyle(media).objectFit : null,
        viewportWidth: document.documentElement.clientWidth,
        viewportHeight: visualViewport?.height ?? innerHeight,
        scale: visualViewport?.scale ?? 1
      });

      probe.frame = requestAnimationFrame(sample);
    }

    window.cameraIntegration.start = () => {
      cancelAnimationFrame(probe.frame);
      probe.samples = [];
      probe.running = true;
      sample();
    };

    window.cameraIntegration.stop = () => {
      probe.running = false;
      cancelAnimationFrame(probe.frame);
      return probe.samples;
    };
  }, webkit);
}

function near(a, b, message) {
  expect.soft(
    Math.abs(a - b), message
  ).toBeLessThanOrEqual(LIMIT.geometry);
}

function geometry(g, label) {
  if (
    !g.dialog || !g.stage || !g.media ||
    !g.sourceWidth || !g.sourceHeight
  ) {
    expect.soft(false, `${label}: media non disponibile`).toBe(true);
    return;
  }

  const fit = Math.min(
    g.stage.width / g.sourceWidth,
    g.stage.height / g.sourceHeight
  );

  near(
    g.stage.width, g.sourceWidth * fit,
    `${label}: bande laterali`
  );

  near(
    g.stage.height, g.sourceHeight * fit,
    `${label}: bande verticali`
  );

  for (const key of ["x", "y", "width", "height"]) {
    near(
      g.media[key], g.stage[key],
      `${label}: allineamento media ${key}`
    );
  }

  near(g.header.x, g.stage.x, `${label}: header`);
  near(g.header.width, g.stage.width, `${label}: larghezza header`);
  near(g.actions.x, g.stage.x, `${label}: pulsanti`);
  near(g.actions.width, g.stage.width, `${label}: larghezza pulsanti`);

  near(
    g.stage.x - g.dialog.x,
    g.dialog.right - g.stage.right,
    `${label}: simmetria laterale`
  );

  expect.soft(g.objectFit).toBe("contain");
  expect.soft(g.dialog.x).toBeGreaterThanOrEqual(-1);
  expect.soft(g.dialog.y).toBeGreaterThanOrEqual(-1);

  expect.soft(g.dialog.right).toBeLessThanOrEqual(
    g.viewportWidth + 1
  );

  expect.soft(g.dialog.bottom).toBeLessThanOrEqual(
    g.viewportHeight + 1
  );

  expect.soft(g.scale, `${label}: zoom`).toBeCloseTo(1, 2);
}

function sameRect(a, b, label) {
  for (const key of ["x", "y", "width", "height"]) {
    near(a[key], b[key], `${label}: ${key}`);
  }
}

async function frames(page, count = 8) {
  await page.evaluate(count => new Promise(resolve => {
    function tick() {
      if (--count <= 0) resolve();
      else requestAnimationFrame(tick);
    }

    requestAnimationFrame(tick);
  }), count);
}

async function startProbe(page) {
  await page.evaluate(() => window.cameraIntegration.start());
}

async function stopProbe(page, info, name) {
  const samples = await page.evaluate(
    () => window.cameraIntegration.stop()
  );

  await info.attach(name, {
    body: JSON.stringify(samples, null, 2),
    contentType: "application/json"
  });

  return samples;
}

function checkTransition(samples, label, reference = null) {
  const visible = samples.filter(s => s.open && s.visible);
  const ready = visible.filter(s => s.video || s.image);

  expect.soft(ready.length, `${label}: fotogrammi`).toBeGreaterThan(2);

  const blackFrames = visible.filter(s => !s.video && !s.image);

  expect.soft(
    blackFrames.length,
    `${label}: finestra visibile senza video o foto`
  ).toBe(0);

  if (!ready.length) return null;

  const final = ready.at(-1);
  geometry(final, label);

  for (const sample of ready) {
    sameRect(
      sample.dialog,
      reference || final.dialog,
      `${label}: stabilità finestra`
    );

    sameRect(
      sample.stage,
      final.stage,
      `${label}: stabilità anteprima`
    );
  }

  return final;
}

async function checkPixels(page, info, label) {
  const stage = page.locator(
    "dialog.camera-capture-dialog[open] .camera-capture-stage"
  );

  const box = await stage.boundingBox();
  expect(box).not.toBeNull();

  const screenshot = await page.screenshot({
    scale: "css"
  });

  const pixels = await page.evaluate(async ({ data, box }) => {
    const image = new Image();
    image.src = `data:image/png;base64,${data}`;

    await image.decode();

    const canvas = document.createElement("canvas");
    canvas.width = image.naturalWidth;
    canvas.height = image.naturalHeight;

    const ctx = canvas.getContext("2d");
    ctx.drawImage(image, 0, 0);

    const points = [];

    // Controlla bordi, angoli e centro dell'anteprima.
    for (const x of [0.02, 0.05, 0.5, 0.95, 0.98]) {
      for (const y of [0.02, 0.05, 0.5, 0.95, 0.98]) {
        const px = Math.floor(box.x + x * box.width);
        const py = Math.floor(box.y + y * box.height);

        const [r, g, b] = ctx.getImageData(px, py, 1, 1).data;

        points.push({
          x, y, r, g, b,
          black: Math.max(r, g, b) < 45,
          coloured: Math.max(r, g, b) > 90 &&
            Math.max(r, g, b) - Math.min(r, g, b) > 60
        });
      }
    }

    return points;
  }, {
    data: screenshot.toString("base64"),
    box
  });

  await info.attach(`${label}-screenshot`, {
    body: screenshot,
    contentType: "image/png"
  });

  await info.attach(`${label}-pixels`, {
    body: JSON.stringify(pixels),
    contentType: "application/json"
  });

  expect.soft(
    pixels.filter(p => p.black),
    `${label}: pixel neri nell'anteprima`
  ).toEqual([]);

  expect.soft(
    pixels.filter(p => !p.coloured),
    `${label}: zone senza immagine sintetica`
  ).toEqual([]);
}

for (const entry of entries) {
  test(`CAM-INT: ${entry.name}`, async ({ page, browserName }, info) => {
    test.setTimeout(180000);

    expect(
      process.env.BMA_TEST_PROFILE
    ).toBe("integration");

    expect(new URL(info.project.use.baseURL).port).toBe("5176");

    await login(page, entry.path);

    // Misura la prima apertura della fotocamera
    // dopo il completamento del caricamento della pagina.
    await page.waitForLoadState("networkidle", {
      timeout: 10000
    });


    const trigger = page.getByRole("button", {
      name: entry.label, exact: true
    });

    await expect(trigger).toBeVisible();
    await expect(trigger).toBeEnabled();

    const originalText = await trigger.textContent();
    const viewport = page.viewportSize();

    await installCamera(page, browserName === "webkit");

    const dialog = page.locator(
      "dialog.camera-capture-dialog[open]"
    );

    const shutter = dialog.getByRole("button", {
      name: "Scatta foto", exact: true
    });

    const retry = dialog.getByRole("button", {
      name: "Ripeti foto", exact: true
    });

    const close = dialog.getByRole("button", {
      name: "Chiudi fotocamera"
    });

    let requestIndex = 0;

    async function release(width, height) {
      await expect.poll(() => page.evaluate(
        () => window.cameraIntegration.requests.length
      )).toBe(requestIndex + 1);

      return page.evaluate(({ index, width, height }) =>
        window.cameraIntegration.resolve(index, width, height),
        { index: requestIndex++, width, height }
      );
    }

    async function waitReady() {
      try {
        await expect(shutter).toBeEnabled();
      } catch (error) {
        const diagnostic = await page.evaluate(() => {
          const d = document.querySelector(
            "dialog.camera-capture-dialog[open]"
          );

          const v = d?.querySelector("video");

          return {
            dialogClass: d?.className,
            videoReadyState: v?.readyState,
            videoPaused: v?.paused,
            videoWidth: v?.videoWidth,
            videoHeight: v?.videoHeight,
            videoVisibility: v ? getComputedStyle(v).visibility : null,
            hasStream: Boolean(v?.srcObject),
            tracks: v?.srcObject?.getTracks().map(t => ({
              readyState: t.readyState,
              enabled: t.enabled,
              muted: t.muted
            }))
          };
        });

        console.log("[CAMERA DIAGNOSTICA]", JSON.stringify(diagnostic));
        throw error;
      }

      await expect(dialog.locator(
        "video.camera-video-ready"
      )).toBeVisible();

      await frames(page);
    }

    async function rotateAndCheck(target, label, attachment) {
      await startProbe(page);
      await frames(page, 2);

      await page.setViewportSize(target);

      const expected = await page.evaluate(() => {
        const d = document.querySelector(
          "dialog.camera-capture-dialog[open]"
        );

        const media = d.querySelector("img, video");
        const css = getComputedStyle(d);

        const padding = parseFloat(css.paddingLeft);
        const margin = parseFloat(
          css.getPropertyValue("--camera-margin")
        ) || 16;

        const overhead = parseFloat(
          css.getPropertyValue("--camera-overhead")
        ) || 118;

        const vw = document.documentElement.clientWidth;
        const vh = visualViewport?.height ?? innerHeight;

        const sw = media.videoWidth || media.naturalWidth;
        const sh = media.videoHeight || media.naturalHeight;

        const scale = Math.min(
          (Math.min(680, vw - 2 * margin) - 2 * padding - 2) / sw,
          (vh - 2 * margin - overhead - 2 * padding) / sh
        );

        return {
          width: sw * scale,
          height: sh * scale,
          vw, vh
        };
      });

      await page.waitForFunction(expected => {
        const stage = document.querySelector(
          "dialog.camera-capture-dialog[open] .camera-capture-stage"
        );

        if (!stage) return false;

        const r = stage.getBoundingClientRect();

        return Math.abs(r.width - expected.width) <= 1 &&
               Math.abs(r.height - expected.height) <= 1;
      }, expected, { polling: "raf", timeout: 500 });

      await frames(page, 12);

      const samples = await stopProbe(page, info, attachment);

      for (const sample of samples) {
        expect.soft(
          sample.open && sample.visible &&
          (sample.video || sample.image),
          `${label}: continuita durante rotazione`
        ).toBeTruthy();
      }

      const settled = samples.findIndex(sample =>
        Math.abs(sample.viewportWidth - expected.vw) <= 1 &&
        Math.abs(sample.viewportHeight - expected.vh) <= 1 &&
        sample.stage &&
        Math.abs(sample.stage.width - expected.width) <= 1 &&
        Math.abs(sample.stage.height - expected.height) <= 1
      );

      expect(settled).toBeGreaterThanOrEqual(0);

      checkTransition(samples.slice(settled), label);
    }

    function logPreviewTiming(samples, started, label) {
      const current = samples.filter(s => s.time >= started);

      const attached = current.find(s => s.streamAttached);
      const decoded = current.find(s => s.rawVideoReady);
      const visible = current.find(s => s.visible && s.video);

      console.log("[CAMERA TIMING]", JSON.stringify({
        label,
        streamAttachedMs: attached ? attached.time - started : null,
        decodedMs: decoded ? decoded.time - started : null,
        visibleMs: visible ? visible.time - started : null
      }));
    }

    for (const [width, height] of [
      [960, 540],
      [540, 960]
    ]) {
      const id = `${width}x${height}`;

      await test.step(`Apertura ${id}`, async () => {
        await startProbe(page);
        await trigger.click();
        await expect(trigger).toHaveText(originalText);

        const started = await release(width, height);
        await waitReady();

        const samples = await stopProbe(
          page, info, `${id}-apertura`
        );

        const firstReady = samples.find(
          s => s.visible && s.video
        );

        expect(firstReady).toBeTruthy();
        logPreviewTiming(samples, started, `${id} apertura`);


        const coldStart = requestIndex === 1;

        if (browserName !== "webkit") {
          expect.soft(
            firstReady.time - started,
            `${id}: tempo anteprima ${coldStart ? "fredda" : "calda"}`
          ).toBeLessThanOrEqual(
            coldStart ? LIMIT.coldReady : LIMIT.ready
          );
        }

        const firstDecoded = samples.find(sample =>
          sample.time >= started && sample.rawVideoReady
        );

        expect(firstDecoded).toBeTruthy();

        if (browserName === "webkit") {
          expect.soft(
            firstDecoded.time - started,
            `${id}: produzione stream sintetico WebKit`
          ).toBeLessThanOrEqual(
            coldStart ? LIMIT.webkitColdDecode : LIMIT.webkitWarmDecode
          );
        }

        expect.soft(
          firstReady.time - firstDecoded.time,
          `${id}: fotogramma disponibile -> anteprima`
        ).toBeLessThanOrEqual(LIMIT.ready);

        const reference = checkTransition(samples, `${id} apertura`);

        await checkPixels(page, info, `${id}-live`);

        for (let i = 0; i < 3; i++) {
          await startProbe(page);
          await shutter.click();

          await expect(dialog.getByRole("button", {
            name: "Usa foto", exact: true
          })).toBeEnabled();

          await expect(dialog.locator(
            'img[alt="Anteprima foto acquisita"]'
          )).toBeVisible();

          await frames(page);

          checkTransition(
            await stopProbe(page, info, `${id}-scatto-${i}`),
            `${id} scatto ${i}`,
            reference?.dialog
          );

          await checkPixels(page, info, `${id}-foto-${i}`);

          if (i === 2) break;

          await startProbe(page);
          await retry.click();

          const retryStarted = await release(width, height);

          await waitReady();

          const retrySamples = await stopProbe(
            page, info, `${id}-ripeti-${i}`
          );

          const ready = retrySamples.find(
            s => s.visible && s.video &&
                 s.time >= retryStarted
          );

          expect(ready).toBeTruthy();
          logPreviewTiming(
            retrySamples, retryStarted,
            `${id} ripetizione ${i}`
          );


          const decoded = retrySamples.find(sample =>
            sample.time >= retryStarted && sample.rawVideoReady
          );

          expect(decoded).toBeTruthy();

          if (browserName === "webkit") {
            expect.soft(
              decoded.time - retryStarted,
              `${id}: produzione stream ripetizione`
            ).toBeLessThanOrEqual(LIMIT.webkitWarmDecode);
          } else {
            expect.soft(
              ready.time - retryStarted,
              `${id}: tempo ripetizione`
            ).toBeLessThanOrEqual(LIMIT.ready);
          }

          expect.soft(
            ready.time - decoded.time,
            `${id}: fotogramma -> anteprima ripetizione`
          ).toBeLessThanOrEqual(LIMIT.ready);

          checkTransition(
            retrySamples,
            `${id} ripetizione ${i}`,
            reference?.dialog
          );
        }
      });

      await test.step(`Rotazione foto ${id}`, async () => {
        await rotateAndCheck(
          { width: viewport.height, height: viewport.width },
          `${id} rotazione foto`,
          `${id}-rotazione-foto`
        );

        await checkPixels(page, info, `${id}-foto-ruotata`);

        await retry.click();
        await release(width, height);
        await waitReady();

        await startProbe(page);
        await frames(page);

        checkTransition(
          await stopProbe(page, info, `${id}-live-ruotato`),
          `${id} live ruotato`
        );

        await checkPixels(page, info, `${id}-video-ruotato`);
      });

      await test.step(`Rotazione live ${id}`, async () => {
        await rotateAndCheck(
          viewport,
          `${id} rotazione live`,
          `${id}-rotazione-live`
        );

        await checkPixels(page, info, `${id}-video-originale`);
      });

      await test.step(`Chiusura ${id}`, async () => {
        await close.click();
        await expect(dialog).toHaveCount(0);
        await expect(trigger).toBeEnabled();
        await expect(trigger).toHaveText(originalText);

        await expect.poll(() => page.evaluate(
          () => window.cameraIntegration.activeTracks()
        )).toBe(0);
      });
    }

    if (browserName === "webkit") {
      const checks = await page.evaluate(
        () => window.cameraIntegration.checks
      );

      expect(checks.length).toBeGreaterThan(0);

      for (const css of checks) {
        expect.soft(css.visibility).toBe("hidden");
        expect.soft(css.opacity).toBe("0");
      }
    }
  });
}

for (const entry of entries) {
  test(`CAM-CHROME: ${entry.name} - viewport dinamico`, async ({
    page, browserName
  }, info) => {
    await login(page, entry.path);

    await page.setViewportSize({
      width: 844,
      height: 390
    });

    await installCamera(page, browserName === "webkit");

    const modified = await page.evaluate(() => {
      // Simula un viewport piccolo di 280 px, mentre il
      // viewport visibile è salito a 390 px.
      let count = 0;

      function visit(rules) {
        for (const rule of rules) {
          if (
            rule.selectorText ===
              ".dashboard-shell .camera-capture-dialog" &&
            rule.style?.maxHeight.includes("100svh")
          ) {
            rule.style.maxHeight =
              rule.style.maxHeight.replaceAll("100svh", "280px");

            count++;
          }

          if (rule.cssRules) visit(rule.cssRules);
        }
      }

      for (const sheet of document.styleSheets) {
        visit(sheet.cssRules);
      }

      return count;
    });

    expect(modified).toBeGreaterThan(0);

    const trigger = page.getByRole("button", {
      name: entry.label,
      exact: true
    });

    await startProbe(page);
    await trigger.click();

    await expect.poll(() => page.evaluate(
      () => window.cameraIntegration.requests.length
    )).toBe(1);

    await page.evaluate(() =>
      window.cameraIntegration.resolve(0, 960, 540)
    );

    const dialog = page.locator(
      "dialog.camera-capture-dialog[open]"
    );

    await expect(
      dialog.getByRole("button", {
        name: "Scatta foto",
        exact: true
      })
    ).toBeEnabled();

    await frames(page, 12);

    const samples = await stopProbe(
      page, info, "viewport-svh-diverso"
    );

    checkTransition(samples, "Viewport Safari dinamico");

    await checkPixels(
      page, info, "viewport-safari-dinamico"
    );

    await dialog.getByRole("button", {
      name: "Chiudi fotocamera"
    }).click();

    await expect(dialog).toHaveCount(0);
  });
}

for (const entry of entries) {
  for (const [width, height] of [
    [960, 540],
    [540, 960]
  ]) {
    test(`CAM-REOPEN: ${entry.name} - ${width}x${height}`, async ({
      page, browserName
    }, info) => {
      test.setTimeout(120000);

      const viewport = page.viewportSize();

      // Nei progetti orizzontali simula la rotazione
      // prima della prima apertura della fotocamera.
      if (viewport.width > viewport.height) {
        await page.setViewportSize({
          width: viewport.height,
          height: viewport.width
        });
      }

      await login(page, entry.path);
      await installCamera(page, browserName === "webkit");

      await page.setViewportSize(viewport);

      const trigger = page.getByRole("button", {
        name: entry.label,
        exact: true
      });

      const dialog = page.locator(
        "dialog.camera-capture-dialog[open]"
      );

      const measurements = [];
      let reference = null;

      for (let i = 0; i < 4; i++) {
        const label = i === 0
          ? "Prima apertura"
          : `Riapertura ${i}`;

        await test.step(label, async () => {
          await startProbe(page);
          await trigger.click();

          await expect.poll(() => page.evaluate(
            () => window.cameraIntegration.requests.length
          )).toBe(i + 1);

          // Simula un avvio iniziale più lento.
          // È un ritardo intenzionale della sorgente di test.
          if (i === 0) {
            await page.evaluate(() =>
              new Promise(resolve => setTimeout(resolve, 750))
            );
          }

          await page.evaluate(({ i, width, height }) =>
            window.cameraIntegration.resolve(i, width, height),
            { i, width, height }
          );

          await expect(
            dialog.getByRole("button", {
              name: "Scatta foto",
              exact: true
            })
          ).toBeEnabled();

          await expect(
            dialog.locator("video.camera-video-ready")
          ).toBeVisible();

          await frames(page, 15);

          const samples = await stopProbe(
            page, info, `${label}-geometria`
          );

          const stableFrame = checkTransition(samples, label);

          expect(stableFrame).not.toBeNull();

          const firstFrame = samples.find(
            s => s.open && s.visible && s.video
          );

          expect(firstFrame).toBeTruthy();

          // Il primo fotogramma deve già avere
          // le dimensioni definitive.
          sameRect(
            firstFrame.dialog,
            stableFrame.dialog,
            `${label}: primo fotogramma finestra`
          );

          sameRect(
            firstFrame.stage,
            stableFrame.stage,
            `${label}: primo fotogramma anteprima`
          );

          expect(stableFrame.sourceWidth).toBe(width);
          expect(stableFrame.sourceHeight).toBe(height);

          if (!reference) {
            reference = stableFrame;
          } else {
            near(
              stableFrame.viewportWidth,
              reference.viewportWidth,
              `${label}: viewport width`
            );

            near(
              stableFrame.viewportHeight,
              reference.viewportHeight,
              `${label}: viewport height`
            );

            sameRect(
              stableFrame.dialog,
              reference.dialog,
              `${label}: confronto finestra prima apertura`
            );

            sameRect(
              stableFrame.stage,
              reference.stage,
              `${label}: confronto anteprima prima apertura`
            );
          }

          measurements.push({
            opening: label,
            dialog: stableFrame.dialog,
            stage: stableFrame.stage,
            sourceWidth: stableFrame.sourceWidth,
            sourceHeight: stableFrame.sourceHeight,
            viewportWidth: stableFrame.viewportWidth,
            viewportHeight: stableFrame.viewportHeight
          });

          console.log(
            "[CAM-REOPEN]",
            entry.name,
            label,
            JSON.stringify(measurements.at(-1))
          );

          await checkPixels(page, info, label);

          await dialog.getByRole("button", {
            name: "Chiudi fotocamera"
          }).click();

          await expect(dialog).toHaveCount(0);
          await expect(trigger).toBeEnabled();

          await expect.poll(() => page.evaluate(
            () => window.cameraIntegration.activeTracks()
          )).toBe(0);
        });
      }

      await info.attach("opening-comparison", {
        body: JSON.stringify(measurements, null, 2),
        contentType: "application/json"
      });
    });
  }
}

for (const entry of entries) {
  test(`CAM-COMPACT: ${entry.name} - barre Safari`, async ({
    page, browserName
  }, info) => {
    test.setTimeout(120000);

    await login(page, entry.path);
    await page.setViewportSize({ width: 750, height: 280 });

    await installCamera(page, browserName === "webkit");

    // Riproduce il clientHeight stabile rilevato su iPhone.
    await page.evaluate(() => {
      Object.defineProperty(
        document.documentElement,
        "clientHeight",
        {
          configurable: true,
          get: () => 280
        }
      );
    });

    const trigger = page.getByRole("button", {
      name: entry.label, exact: true
    });

    const dialog = page.locator(
      "dialog.camera-capture-dialog[open]"
    );

    const references = new Map();
    const measurements = [];

    function compare(frame, label, expectedViewportHeight) {
      near(
        frame.viewportHeight,
        expectedViewportHeight,
        `${label}: altezza viewport`
      );

      const expectedHeight = expectedViewportHeight - 130;
      const expectedWidth = expectedHeight * 1920 / 1080;

      near(frame.stage.height, expectedHeight,
        `${label}: altezza massima anteprima`);

      near(frame.stage.width, expectedWidth,
        `${label}: larghezza massima anteprima`);

      near(frame.dialog.height, expectedHeight + 114,
        `${label}: altezza finestra`);

      near(frame.dialog.width, expectedWidth + 18,
        `${label}: larghezza finestra`);

      if (!references.has(expectedViewportHeight)) {
        references.set(expectedViewportHeight, frame);
      }

      const reference = references.get(expectedViewportHeight);

      for (const key of ["width", "height"]) {
        near(
          frame.dialog[key],
          reference.dialog[key],
          `${label}: dimensione finestra ${key}`
        );

        near(
          frame.stage[key],
          reference.stage[key],
          `${label}: dimensione anteprima ${key}`
        );
      }

      measurements.push({
        label,
        viewportHeight: frame.viewportHeight,
        dialog: frame.dialog,
        stage: frame.stage
      });
    }

    for (const [i, height] of [280, 390, 280, 390].entries()) {
      await page.setViewportSize({ width: 750, height });

      await startProbe(page);
      await trigger.click();

      await expect.poll(() => page.evaluate(
        () => window.cameraIntegration.requests.length
      )).toBe(i + 1);

      await page.evaluate(i =>
        window.cameraIntegration.resolve(i, 1920, 1080),
        i
      );

      const shutter = dialog.getByRole("button", {
        name: "Scatta foto", exact: true
      });

      await expect(shutter).toBeEnabled();

      await frames(page, 15);

      const label = `Apertura ${i + 1} - ${height}px`;

      const frame = checkTransition(
        await stopProbe(page, info, label),
        label
      );

      expect(frame).not.toBeNull();

      compare(frame, label, height);

      const shutterBox = await shutter.boundingBox();

      expect(shutterBox.height).toBeGreaterThanOrEqual(44);

      await checkPixels(page, info, label);

      // Comparsa/scomparsa barre con fotocamera già aperta.
      const nextHeight = height === 280 ? 390 : 280;

      await startProbe(page);
      await frames(page, 2);

      await page.setViewportSize({
        width: 750,
        height: nextHeight
      });

      const targetHeight = nextHeight - 130;
      const targetWidth = targetHeight * 1920 / 1080;

      await page.waitForFunction(
        ({ width, height }) => {
          const stage = document.querySelector(
            "dialog.camera-capture-dialog[open] .camera-capture-stage"
          );

          if (!stage) return false;

          const r = stage.getBoundingClientRect();

          return Math.abs(r.width - width) <= 1 &&
                 Math.abs(r.height - height) <= 1;
        },
        { width: targetWidth, height: targetHeight },
        { polling: "raf", timeout: 500 }
      );

      await frames(page, 15);

      const samples = await stopProbe(
        page, info, `${label}-resize`
      );

      expect(samples.length).toBeGreaterThan(2);

      // Nessuna interruzione durante il ridimensionamento.
      for (const sample of samples) {
        expect.soft(
          sample.open && sample.visible &&
          (sample.video || sample.image),
          `${label}: continuita anteprima durante resize`
        ).toBeTruthy();
      }

      // Stabilita rigorosa dal primo frame a dimensione corretta.
      const settledIndex = samples.findIndex(sample =>
        Math.abs(sample.viewportHeight - nextHeight) <= 1 &&
        Math.abs(sample.stage.width - targetWidth) <= 1 &&
        Math.abs(sample.stage.height - targetHeight) <= 1
      );

      expect(settledIndex).toBeGreaterThanOrEqual(0);

      const resized = checkTransition(
        samples.slice(settledIndex),
        `${label}: viewport dinamico stabilizzato`
      );

      expect(resized).not.toBeNull();

      compare(resized, `${label}: resize`, nextHeight);

      await checkPixels(page, info, `${label}-resize`);

      await dialog.getByRole("button", {
        name: "Chiudi fotocamera"
      }).click();

      await expect(dialog).toHaveCount(0);

      await expect.poll(() => page.evaluate(
        () => window.cameraIntegration.activeTracks()
      )).toBe(0);
    }

    console.log(
      "[CAM-COMPACT]",
      entry.name,
      JSON.stringify(measurements)
    );

    await info.attach("compact-measurements", {
      body: JSON.stringify(measurements, null, 2),
      contentType: "application/json"
    });
  });
}
