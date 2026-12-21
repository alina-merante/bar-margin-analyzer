import React from "react";
import { createRoot } from "react-dom/client";
import CameraCapture from "../../src/components/CameraCapture";
import "../../src/App.css";
import "../../src/responsive.css";

export async function setup() {
  const requests = [];
  const streams = [];
  const framePumps = new WeakMap();
  const captures = [];

  const mediaDevices = navigator.mediaDevices;

  const mockGetUserMedia = () =>
    new Promise((resolve, reject) => {
      requests.push({ resolve, reject });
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
    throw new Error("Simulazione getUserMedia non installata");
  }

  function resolve(index, width = 640, height = 480) {
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;

    canvas.style.cssText = `
      position: fixed;
      left: 0;
      top: 0;
      width: 1px;
      height: 1px;
      pointer-events: none;
    `;

    document.body.appendChild(canvas);

    const ctx = canvas.getContext("2d");
    let frame = 0;

    function draw() {
      ctx.fillStyle = frame++ % 2 ? "red" : "green";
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

    streams.push({ stream, timer, canvas });
    requests[index].resolve(stream);
  }

  // Workaround esclusivo dell'ambiente di test WebKit.
  // Non modifica il componente applicativo.
  const playbackAdapted =
    navigator.vendor === "Apple Computer, Inc." ||
    (/AppleWebKit/.test(navigator.userAgent) &&
     !/Chrome|Chromium|CriOS/.test(navigator.userAgent));

  const playbackChecks = [];
  let playbackStyle;
  let playbackPrototype;
  let originalSrcObject;

  const root = createRoot(document.getElementById("test-root"));

  window.cameraHarness = {
    playbackAdapted,
    playbackChecks,
    requests,
    streams,
    captures,
    resolve,
    reject(index, name = "NotAllowedError") {
      requests[index].reject(
        new DOMException("Camera error", name)
      );
    },
    activeTracks() {
      return streams.flatMap(({ stream }) =>
        stream.getTracks()
      ).filter(track => track.readyState === "live").length;
    },
    unmount() {
      root.unmount();
      playbackStyle?.remove();
      if (playbackPrototype && originalSrcObject) {
        Object.defineProperty(
          playbackPrototype,
          "srcObject",
          originalSrcObject
        );
      }
      streams.forEach(({ timer, canvas }) => {
        clearInterval(timer);
        canvas.remove();
      });
    }
  };

  root.render(
    <React.StrictMode>
      <main className="dashboard-shell">
        <section className="upload-redesign">
          <CameraCapture
            className="upload-button-secondary"
            label="Apri fotocamera test"
            onCapture={file => {
              captures.push({
                name: file.name,
                type: file.type,
                size: file.size
              });
            }}
          />
        </section>
      </main>
    </React.StrictMode>
  );

  if (playbackAdapted) {
    playbackStyle = document.createElement("style");

    playbackStyle.textContent = `
      video.camera-video-starting[data-test-playback="true"] {
        visibility: visible !important;
      }
    `;

    document.head.appendChild(playbackStyle);

    playbackPrototype = HTMLVideoElement.prototype;

    while (
      playbackPrototype &&
      !Object.getOwnPropertyDescriptor(
        playbackPrototype, "srcObject"
      )
    ) {
      playbackPrototype = Object.getPrototypeOf(
        playbackPrototype
      );
    }

    if (!playbackPrototype) {
      throw new Error("Proprieta srcObject non disponibile");
    }

    originalSrcObject = Object.getOwnPropertyDescriptor(
      playbackPrototype, "srcObject"
    );

    if (!originalSrcObject.set) {
      throw new Error("Setter srcObject non disponibile");
    }

    Object.defineProperty(playbackPrototype, "srcObject", {
      ...originalSrcObject,

      set(value) {
        if (
          value &&
          this.matches?.("video.camera-video-starting") &&
          !this.dataset.testPlayback
        ) {
          const css = getComputedStyle(this);

          playbackChecks.push({
            visibility: css.visibility,
            opacity: css.opacity
          });

          this.dataset.testPlayback = "true";

          // Applica lo stile prima del setter nativo.
          void getComputedStyle(this).visibility;
        }

        originalSrcObject.set.call(this, value);

        if (value) {
          framePumps.get(value)?.();
        }

        if (!value && this.dataset?.testPlayback) {
          delete this.dataset.testPlayback;
        }
      }
    });
  }

  // Attende gli stili applicativi prima dei click.
  const cssStage = document.createElement("div");
  cssStage.className = "camera-capture-stage";
  cssStage.style.cssText = "position:fixed;left:-10000px;top:0";

  const cssProbe = document.createElement("video");
  cssProbe.className = "camera-video-starting";

  cssStage.appendChild(cssProbe);
  document.body.appendChild(cssStage);

  try {
    await new Promise((resolve, reject) => {
      const started = performance.now();

      function check() {
        const css = getComputedStyle(cssProbe);

        if (
          css.visibility === "hidden" &&
          css.opacity === "0"
        ) {
          resolve();
          return;
        }

        if (performance.now() - started > 5000) {
          reject(new Error("CSS fotocamera non disponibile"));
          return;
        }

        requestAnimationFrame(check);
      }

      check();
    });
  } finally {
    cssStage.remove();
  }

}
