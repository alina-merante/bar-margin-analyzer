import { useEffect, useRef, useState } from "react";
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

  const [stream, setStream] = useState(null);
  const [photo, setPhoto] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [ready, setReady] = useState(false);

  const showLoading = useDelayedLoading(
    !error && (loading || Boolean(stream && !ready && !photo))
  );

  useEffect(() => {
    if (showLoading && dialogRef.current && !dialogRef.current.open) {
      dialogRef.current.showModal();
    }
  }, [showLoading]);

  function stopCamera() {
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

  useEffect(() => {
    if (videoRef.current && stream && !photo) {
      videoRef.current.srcObject = stream;
    }
  }, [stream, photo]);

  async function startCamera() {
    stopCamera();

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
            height: { ideal: 1080 },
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
    stopCamera();
    setStream(null);
    setPhoto(null);
    setReady(false);
    setLoading(false);
    setError("");
  }

  function takePhoto() {
    const video = videoRef.current;

    if (!video?.videoWidth || !video?.videoHeight) return;

    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;

    const context = canvas.getContext("2d");
    if (!context) return;

    context.drawImage(video, 0, 0);
    const capturedPhoto = canvas.toDataURL("image/jpeg", 0.95);

    stopCamera();
    setStream(null);
    setReady(false);
    setPhoto(capturedPhoto);
  }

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
        className="camera-capture-dialog"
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

        {(loading || (stream && !ready && !photo)) && (
          <div className="camera-capture-placeholder" aria-busy="true">
            {showLoading && (
              <span role="status">Apertura fotocamera...</span>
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
            onLoadedData={() => {
              setReady(true);
              if (dialogRef.current && !dialogRef.current.open) {
                dialogRef.current.showModal();
              }
            }}
          />
        )}

        {photo && (
          <img src={photo} alt="Anteprima foto acquisita" />
        )}

        <div className="camera-capture-actions">
          {stream && !photo && (
            <button
              type="button"
              className="upload-button-primary"
              disabled={!ready}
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
