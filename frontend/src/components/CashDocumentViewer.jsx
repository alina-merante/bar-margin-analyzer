import { useDelayedLoading } from "./useDelayedLoading";
import { useCallback, useEffect, useRef, useState } from "react";
import PdfDocumentPreview from "./PdfDocumentPreview";
import { preparePdfWorker } from "../pdfEngine";
import { useProtectedFiles, useTenantApi } from "../ApiContext";

export default function CashDocumentViewer({ fileUrl, autoOpen = false, onDismiss }) {
  const [requestedUrl, setRequestedUrl] = useState(autoOpen ? fileUrl : null);
  const [zoomed, setZoomed] = useState(false);
  const api = useTenantApi();
  const dialogRef = useRef(null);
  const [paginationHost, setPaginationHost] = useState(null);
  const triggerRef = useRef(null);
  const [imageError, setImageError] = useState(false);
  const [decodedImageUrl, setDecodedImageUrl] = useState(null);
  const isImage = /[.](png|jpe?g|webp)$/i.test(fileUrl || "");

  const isPdf = /[.]pdf($|[?#])/i.test(fileUrl || "");
  const [pdfReady, setPdfReady] = useState(false);
  const [pdfError, setPdfError] = useState(false);


  const handlePdfReady = useCallback(() => {
    setPdfReady(true);
  }, []);
  const handlePdfError = useCallback(() => setPdfError(true), []);

  useEffect(() => {
    if (!api || !isPdf || !requestedUrl || requestedUrl !== fileUrl) {
      return;
    }

    preparePdfWorker(api).catch(() => {});
  }, [api, isPdf, requestedUrl, fileUrl]);

  const original = useProtectedFiles([
    requestedUrl === fileUrl ? fileUrl : null
  ]);
  const url = requestedUrl === fileUrl
    && !original.loading
    && !original.error
    ? original.urls[0]
    : null;

  const imageReady = Boolean(url && decodedImageUrl === url);

  const showImageLoading = useDelayedLoading(
    !isPdf &&
    Boolean(requestedUrl) &&
    requestedUrl === fileUrl &&
    !original.error &&
    !imageError &&
    (!url || (isImage && !imageReady)),
    api,
    requestedUrl
  );

  useEffect(() => {
    const dialog = dialogRef.current;
    if (showImageLoading && dialog?.isConnected && !dialog.open) {
      dialog.showModal();
    }
  }, [showImageLoading]);

  const showPdfLoading = useDelayedLoading(
    isPdf &&
    Boolean(requestedUrl) &&
    requestedUrl === fileUrl &&
    !pdfReady &&
    !pdfError &&
    !original.error,
    api,
    requestedUrl
  );


  useEffect(() => {
    if (!requestedUrl || requestedUrl !== fileUrl) return;
    if (isPdf) {
      const dialog = dialogRef.current;
      if (dialog?.isConnected && !dialog.open) {
        dialog.showModal();
      }
      return;
    }

    if (original.loading) return;

    let active = true;

    function openDialog() {
      const dialog = dialogRef.current;

      if (active && dialog?.isConnected && !dialog.open) {
        dialog.showModal();
      }
    }

    if (original.error) {
      openDialog();
    } else if (url && isImage) {
      const image = new Image();
      image.src = url;

      image.decode().then(() => {
        if (active) {
          setDecodedImageUrl(url);
          openDialog();
        }
      }).catch(() => {
        if (active) {
          setImageError(true);
          openDialog();
        }
      });
    } else if (url) {
      openDialog();
    }

    return () => {
      active = false;
    };
  }, [requestedUrl, fileUrl, url, original.loading,
      original.error, isImage, isPdf]);

  if (!fileUrl) return null;

  return (
    <div className="cash-history-document-viewer">
      {!autoOpen && (
      <button
        type="button"
        className="cash-review-document-link"
        ref={triggerRef}
        disabled={requestedUrl === fileUrl}
        aria-busy={requestedUrl === fileUrl && !url && !original.error}
        onClick={() => {
          setImageError(false);
          setRequestedUrl(fileUrl);
        }}
      >
        <svg width="17" height="17" viewBox="0 0 24 24"
             fill="none" stroke="currentColor"
             strokeWidth="1.7" aria-hidden="true">
          <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/>
          <circle cx="12" cy="12" r="3"/>
        </svg>
        Visualizza documento
      </button>
      )}

      <dialog
        ref={dialogRef}
        className={`cash-history-document-dialog${zoomed ? " is-zoomed" : ""}${isPdf ? " is-pdf" : ""}`}
        aria-label="Documento originale"
        onClick={(event) => {
          if (event.target !== event.currentTarget) return;
          const rect = event.currentTarget.getBoundingClientRect();
          if (
            event.clientX < rect.left ||
            event.clientX > rect.right ||
            event.clientY < rect.top ||
            event.clientY > rect.bottom
          ) {
            event.currentTarget.close();
          }
        }}
        onClose={() => {
          setRequestedUrl(null);
          setDecodedImageUrl(null);
          onDismiss?.();
          setZoomed(false);
          setImageError(false);
          setPdfReady(false);
          setPdfError(false);
          requestAnimationFrame(() => {
            triggerRef.current?.focus({ preventScroll: true });
          });
        }}
      >
        <header>

        {(isPdf || (isImage && imageReady)) && (
          <div className="cash-document-zoom-controls">
            <button type="button"
              aria-label="Riduci documento"
              disabled={!zoomed || !url || pdfError || imageError || (isPdf && !pdfReady)}
              onClick={() => setZoomed(false)}>
      <svg width="20" height="20"
           viewBox="0 0 24 24"
           fill="none"
           stroke="currentColor"
           strokeWidth="1.8"
           strokeLinecap="round"
           aria-hidden="true">
        <circle cx="11" cy="11" r="7"/>
        <path d="m16 16 4 4"/>
        <path d="M8 11h6"/>
      </svg>
    </button>
            <button type="button"
              aria-label="Ingrandisci documento"
              disabled={zoomed || !url || pdfError || imageError || (isPdf && !pdfReady)}
              onClick={() => setZoomed(true)}>
      <svg width="20" height="20"
           viewBox="0 0 24 24"
           fill="none"
           stroke="currentColor"
           strokeWidth="1.8"
           strokeLinecap="round"
           aria-hidden="true">
        <circle cx="11" cy="11" r="7"/>
        <path d="m16 16 4 4"/>
        <path d="M8 11h6m-3-3v6"/>
      </svg>
    </button>
          </div>
        )}
          <button
            type="button"
            className="cash-document-close"
          aria-label="Chiudi documento"
            onClick={(event) =>
              event.currentTarget.closest("dialog").close()
            }
          >
            ×
          </button>
        </header>

        <div className="cash-document-scroll">
      {(original.error || imageError || pdfError) ? (
          <p className="cash-history-document-error" role="status">
            Documento originale non disponibile.
          </p>
        ) : isPdf ? (
            <>
              {!pdfReady && showPdfLoading && (
                <p role="status">Caricamento documento...</p>
              )}
              {url && (
              <PdfDocumentPreview
              key={url}
              url={url}
              zoomed={zoomed}
              paginationHost={paginationHost}
              onReady={handlePdfReady}
              onError={handlePdfError}
              />
              )}
            </>
        ) : url && (!isImage || imageReady) ? (
          /[.](png|jpe?g|webp)$/i.test(fileUrl) ? (
            <button
              type="button"
              className="cash-document-image"
              aria-label={zoomed ? "Riduci documento" : "Ingrandisci documento"}
              aria-pressed={zoomed}
              onClick={() => setZoomed(previous => !previous)}
            >
              <img
                src={url}
                alt="Documento originale"
              />
            </button>
          ) : (
            <a href={url} download>Scarica documento</a>
          )
        ) : (
          showImageLoading
            ? <p role="status">Caricamento documento...</p>
            : null
        )}
      </div>
        {isPdf && <div className="pdf-pagination-host" ref={setPaginationHost} />}
      </dialog>
    </div>
  );
}
