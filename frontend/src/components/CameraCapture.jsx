import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useDelayedLoading } from "./useDelayedLoading";

export default function CameraCapture({
  onCapture,
  label,
  className,
  buttonText = "Scatta foto",
}) {
  const inputRef = useRef(null);
  const videoRef = useRef(null);
  const dialogRef = useRef(null);
  const streamRef = useRef(null);
  const requestRef = useRef(0);
  const openingRef = useRef(false);
  const captureRef = useRef(null);

  const [stream, setStream] = useState(null);
  const [photo, setPhoto] = useState(null);
  const [pendingPhoto, setPendingPhoto] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [ready, setReady] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [retryPreview, setRetryPreview] = useState(null);

  const cameraPending =
    !error && (loading || Boolean(stream && !ready && !photo));

  const showLoading = useDelayedLoading(
    cameraPending,
    null,
    requestRef.current
  );

  useEffect(() => {
    if (!loading && !(stream && !ready && !photo)) return;

    const requestId = requestRef.current;
    const timer = setTimeout(() => {
      if (requestId !== requestRef.current) return;

      requestRef.current += 1;
      streamRef.current?.getTracks().forEach(track => track.stop());
      streamRef.current = null;

      setStream(null);
      setLoading(false);
      setReady(false);
      openingRef.current = false;
      setError("La fotocamera non si è avviata. Riprova o seleziona un'immagine.");
    }, 15000);

    return () => clearTimeout(timer);
  }, [loading, stream, ready, photo]);

  function stopCamera() {
    openingRef.current = false;
    requestRef.current += 1;
    streamRef.current?.getTracks().forEach(track => track.stop());
    streamRef.current = null;
  }

  useEffect(() => {
    return () => {
      requestRef.current += 1;
      streamRef.current?.getTracks().forEach(track => track.stop());
    };
  }, []);

  function fitMedia(media, sourceWidth, sourceHeight) {
    const stage = media.parentElement;

    if (!stage || !sourceWidth || !sourceHeight) {
      return false;
    }

    const dialog = dialogRef.current;
    if (!dialog) return false;

    const styles = getComputedStyle(dialog);
    const padding = parseFloat(styles.paddingLeft);
    const margin = parseFloat(
      styles.getPropertyValue("--camera-margin")
    ) || 16;

    const overhead = parseFloat(
      styles.getPropertyValue("--camera-overhead")
    ) || 118;

    const viewportWidth = document.documentElement.clientWidth;

    const viewportHeight = window.visualViewport?.height
      ?? window.innerHeight;

    const width = Math.min(680, viewportWidth - 2 * margin)
      - 2 * padding - 2;

    const height = viewportHeight - 2 * margin
      - overhead - 2 * padding;

    if (width <= 0 || height <= 0) return false;

    if (!width || !height) return false;

    const scale = Math.min(
      width / sourceWidth,
      height / sourceHeight
    );

    const fittedWidth = sourceWidth * scale;
    const fittedHeight = sourceHeight * scale;

    dialog.style.setProperty(
      "--camera-available-height",
      `${viewportHeight}px`
    );

    dialog.style.width = `${fittedWidth + 2 * padding + 2}px`;
    dialog.style.height = `${fittedHeight + overhead + 2 * padding}px`;

    stage.style.width = "100%";
    stage.style.height = "100%";

    media.style.width = "100%";
    media.style.height = "100%";

    return true;
  }

  useEffect(() => {
    if (!photo) return;

    const image = dialogRef.current?.querySelector(
      'img[alt="Anteprima foto acquisita"]'
    );

    if (!image) return;

    function fitPhoto() {
      fitMedia(image, image.naturalWidth, image.naturalHeight);
    }

    image.addEventListener("load", fitPhoto);
    window.addEventListener("resize", fitPhoto);
    window.visualViewport?.addEventListener("resize", fitPhoto);

    fitPhoto();

    return () => {
      image.removeEventListener("load", fitPhoto);
      window.removeEventListener("resize", fitPhoto);
      window.visualViewport?.removeEventListener("resize", fitPhoto);
    };
  }, [photo]);

  useEffect(() => {
    const video = videoRef.current;
    if (!video || !stream || photo) return;

    const requestId = requestRef.current;
    let active = true;
    let animationId = null;
    let previousSize = "";
    let stableFrames = 0;

    function fitVideo() {
      return fitMedia(video, video.videoWidth, video.videoHeight);
    }

    window.addEventListener("resize", fitVideo);
    window.visualViewport?.addEventListener("resize", fitVideo);
    function handleVideoResize() {
      if (stableFrames >= 3) fitVideo();
    }

    video.addEventListener("resize", handleVideoResize);

    function scheduleFrame() {
      if (!active) return;

      animationId = requestAnimationFrame(revealVideo);
    }

    function revealVideo() {
      if (
        !active ||
        requestId !== requestRef.current ||
        streamRef.current !== stream ||
        video.srcObject !== stream ||
        !dialogRef.current?.open
      ) return;

      if (
        video.readyState < 2 ||
        !video.videoWidth ||
        !video.videoHeight
      ) {
        previousSize = "";
        stableFrames = 0;
        scheduleFrame();
        return;
      }

      const size = `${video.videoWidth}x${video.videoHeight}`;

      stableFrames = size === previousSize
        ? stableFrames + 1
        : 1;

      previousSize = size;

      if (stableFrames < 3) {
        scheduleFrame();
        return;
      }

      if (!fitVideo()) {
        scheduleFrame();
        return;
      }

      animationId = requestAnimationFrame(() => {
        if (
          !active ||
          requestId !== requestRef.current ||
          !dialogRef.current?.open
        ) return;

        openingRef.current = false;
        setReady(true);
        setRetryPreview(null);
      });
    }

    video.srcObject = stream;

    video.play().then(() => {
      if (!active || requestId !== requestRef.current) return;

      scheduleFrame();
    }).catch(() => {
      // Il timeout gestisce eventuali errori di avvio.
    });

    return () => {
      active = false;

      window.removeEventListener("resize", fitVideo);
      window.visualViewport?.removeEventListener("resize", fitVideo);
      video.removeEventListener("resize", handleVideoResize);

      if (animationId !== null) {
        cancelAnimationFrame(animationId);
      }

      if (video.srcObject === stream) {
        video.pause();
        video.srcObject = null;
      }
    };
  }, [stream, photo]);

  async function startCamera() {
    if (openingRef.current || loading || (stream && !ready)) return;

    setRetrying(Boolean(dialogRef.current?.open));
    setRetryPreview(photo);

    stopCamera();
    openingRef.current = true;

    if (dialogRef.current && !dialogRef.current.open) {
      const stage = dialogRef.current.querySelector(
        ".camera-capture-stage"
      );

      if (stage) {
        stage.style.removeProperty("width");
        stage.style.removeProperty("height");
      }

      dialogRef.current.style.removeProperty("width");
      dialogRef.current.style.removeProperty("height");
      dialogRef.current.style.removeProperty("--camera-available-height");
      dialogRef.current.classList.add("camera-capture-initializing");
      dialogRef.current.showModal();
    }

    const requestId = requestRef.current;

    setPhoto(null);
    setError("");
    setStream(null);
    setReady(false);
    setLoading(true);

    try {
      if (!navigator.mediaDevices?.getUserMedia) {
        throw new Error("Camera unavailable");
      }

      const mediaStream =
        await navigator.mediaDevices.getUserMedia({
          audio: false,
          video: {
            facingMode: { ideal: "environment" },
            width: { ideal: 1920 },
          },
        });

      if (requestId !== requestRef.current) {
        mediaStream.getTracks().forEach(track => track.stop());
        return;
      }

      streamRef.current = mediaStream;
      setStream(mediaStream);

    } catch (err) {
      if (requestId !== requestRef.current) return;
      openingRef.current = false;

      if (dialogRef.current && !dialogRef.current.open) {
        dialogRef.current.showModal();
      }

      setError(
        err.name === "NotAllowedError"
          ? "Accesso alla fotocamera negato. Controlla i permessi del browser."
          : "Fotocamera non disponibile. Puoi selezionare un'immagine dal dispositivo."
      );
    } finally {
      if (requestId === requestRef.current) {
        setLoading(false);
      }
    }
  }

  function closeCamera() {
    captureRef.current = null;
    setPendingPhoto(null);
    setRetrying(false);
    setRetryPreview(null);
    stopCamera();
    setStream(null);
    setPhoto(null);
    setReady(false);
    setLoading(false);
    setError("");
  }

  function takePhoto() {
    if (captureRef.current) return;

    const video = videoRef.current;

    if (!video?.videoWidth || !video?.videoHeight) return;

    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;

    const context = canvas.getContext("2d");
    if (!context) return;

    context.drawImage(video, 0, 0);
    const capturedPhoto = canvas.toDataURL("image/jpeg", 0.95);

    captureRef.current = {
      requestId: requestRef.current,
      src: capturedPhoto
    };

    setPendingPhoto(capturedPhoto);
  }

  function finishCapture(event) {
    const capture = captureRef.current;

    if (
      !capture ||
      capture.requestId !== requestRef.current ||
      !dialogRef.current?.open ||
      event.currentTarget.getAttribute("src") !== capture.src
    ) return;

    captureRef.current = null;

    setPhoto(capture.src);
    setPendingPhoto(null);
    setStream(null);
    setReady(false);
  }

  function cancelPendingCapture() {
    if (!captureRef.current) return;

    captureRef.current = null;
    setPendingPhoto(null);
  }

  useLayoutEffect(() => {
    if (photo) stopCamera();
  }, [photo]);

  async function confirmPhoto() {
    if (!photo) return;

    const requestId = requestRef.current;
    const response = await fetch(photo);
    const blob = await response.blob();

    if (requestId !== requestRef.current) return;

    const file = new File(
      [blob],
      `foto-${Date.now()}.jpg`,
      { type: "image/jpeg" }
    );

    closeCamera();
    dialogRef.current?.close();
    await onCapture(file);
  }

  return (
    <>
      <button
        type="button"
        className={className}
        aria-label={label}
        onPointerDown={(event) => event.stopPropagation()}
        disabled={loading || Boolean(stream && !ready)}
        aria-busy={loading || Boolean(stream && !ready)}
        onClick={startCamera}
      >
        {buttonText}
      </button>

      <dialog
        ref={dialogRef}
        className={`camera-capture-dialog${cameraPending && !retrying ? " camera-capture-initializing" : ""}`}
        aria-label={label || "Acquisizione foto"}
        onClose={closeCamera}
      >
        <header className="camera-capture-header">
          <h3>Scatta foto</h3>

          <button
            type="button"
            className="cash-document-close"
            aria-label="Chiudi fotocamera"
            onClick={() => dialogRef.current?.close()}
          >
            ×
          </button>
        </header>

        <div className="camera-capture-viewport">
        <div className="camera-capture-stage">
          {cameraPending && !retryPreview && (
            <div className="camera-capture-placeholder" aria-busy="true">
              {showLoading && (
                <span role="status" className="camera-loading-status">
                  Apertura fotocamera...
                </span>
              )}
            </div>
          )}

          {error && <p role="alert">{error}</p>}

          {stream && !photo && (
            <video
              ref={videoRef}
              autoPlay
              playsInline
              muted
              className={ready ? "camera-video-ready" : "camera-video-starting"}
            />
          )}

          {(photo || pendingPhoto || (cameraPending && retryPreview)) && (
            <img
              src={photo || pendingPhoto || retryPreview}
              alt="Anteprima foto acquisita"
              style={pendingPhoto && !photo
                ? { visibility: "hidden" }
                : undefined}
              onLoad={finishCapture}
              onError={cancelPendingCapture}
            />
          )}
        </div>

        </div>

        <div className="camera-capture-actions">
          {!photo && !error && (stream || retrying) && (
            <button
              type="button"
              className="upload-button-primary"
              disabled={!ready || Boolean(pendingPhoto)}
              onClick={takePhoto}
            >
              Scatta foto
            </button>
          )}

          {photo && (
            <>
              <button
                type="button"
                className="upload-button-secondary"
                onClick={startCamera}
              >
                Ripeti foto
              </button>

              <button
                type="button"
                className="upload-button-primary"
                onClick={confirmPhoto}
              >
                Usa foto
              </button>
            </>
          )}

          {error && (
            <button
              type="button"
              className="upload-button-primary"
              onClick={() => inputRef.current?.click()}
            >
              Seleziona immagine
            </button>
          )}
        </div>

        <input
          name="camera_document"
          ref={inputRef}
          type="file"
          accept="image/*"
          hidden
          onChange={(event) => {
            const file = event.target.files?.[0];
            event.target.value = "";

            if (file) {
              closeCamera();
              dialogRef.current?.close();
              onCapture(file);
            }
          }}
        />
      </dialog>
    </>
  );
}
