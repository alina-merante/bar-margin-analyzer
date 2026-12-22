import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { preparePdfWorker, invalidatePdfWorker } from "../pdfEngine";
import { useTenantApi } from "../ApiContext";

export default function PdfDocumentPreview({
  url,
  zoomed,
  paginationHost,
  onReady,
  onError,
}) {
  const api = useTenantApi();
  const canvasRef = useRef(null);
  const [document, setDocument] = useState(null);
  const [pageNumber, setPageNumber] = useState(1);

  useEffect(() => {
    let active = true;
    let loadingTask;
    let activeWorker;
    let initialized = false;

    async function load() {
      try {
        const { pdfjs, worker } = await preparePdfWorker(api);

        if (!active) return;

        activeWorker = worker;

        loadingTask = pdfjs.getDocument({
          url,
          worker,
          isEvalSupported: false,
          enableXfa: false,
        });

        const pdf = await loadingTask.promise;
        initialized = true;


        if (active) {
          setPageNumber(1);
          setDocument(pdf);
        }
      } catch (error) {
        if (active) {
          console.error("[PDF] Errore caricamento:", error);
          onError();
        }
      }
    }

    load();

    return () => {
      active = false;
      if (!loadingTask) return;

      if (!initialized) {
        loadingTask.destroy().catch(() => {});
        invalidatePdfWorker(api, activeWorker);
        return;
      }

      loadingTask.destroy().catch(() => {
        invalidatePdfWorker(api, activeWorker);
      });
    };
  }, [api, url, onError]);

  useEffect(() => {
    if (!document) return;

    let active = true;
    let renderTask;

    async function render() {
      try {
        if (canvasRef.current) {
          canvasRef.current.dataset.renderState = "rendering";
        }

        const page = await document.getPage(pageNumber);

        if (!active || !canvasRef.current) return;

        const canvas = canvasRef.current;
        const viewport = page.getViewport({ scale: 1 });
        const width = Math.min(720, window.innerWidth - 52);
        const displayWidth = width * (zoomed ? 1.8 : 1);
        const ratio = Math.min(window.devicePixelRatio || 1, 2);

        const scaledViewport = page.getViewport({
          scale: displayWidth * ratio / viewport.width,
        });

        canvas.width = Math.ceil(scaledViewport.width);
        canvas.height = Math.ceil(scaledViewport.height);
        canvas.style.width = `${displayWidth}px`;
        canvas.style.height = `${scaledViewport.height / ratio}px`;

        renderTask = page.render({
          canvasContext: canvas.getContext("2d"),
          viewport: scaledViewport,
        });

        await renderTask.promise;

        if (active) {
          canvas.dataset.renderState = "ready";
          onReady();
        }
      } catch (error) {
        if (active && error.name !== "RenderingCancelledException") {
          console.error("[PDF] Errore rendering:", error);
          onError();
        }
      }
    }

    render();

    return () => {
      active = false;
      renderTask?.cancel();
    };
  }, [document, pageNumber, zoomed, onReady, onError]);

  return (
    <div className="pdf-document-preview">
      {document && document.numPages > 1 && paginationHost && createPortal(
        <nav className="pdf-document-pagination"
             aria-label="Pagine documento">
          <button
            type="button"
            disabled={pageNumber === 1}
            onClick={() => setPageNumber(n => n - 1)}
          >
            ‹
          </button>

          <span>{pageNumber} di {document.numPages}</span>

          <button
            type="button"
            disabled={pageNumber === document.numPages}
            onClick={() => setPageNumber(n => n + 1)}
          >
            ›
          </button>
        </nav>, paginationHost
      )}

      <canvas
        key={`${pageNumber}-${zoomed}`}
        ref={canvasRef}
        data-render-state="loading"
        aria-label={`Pagina ${pageNumber}`}
      />
    </div>
  );
}
