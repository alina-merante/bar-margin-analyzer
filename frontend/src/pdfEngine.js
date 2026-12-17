let pdfEnginePromise;

export function preparePdfEngine() {
  if (!pdfEnginePromise) {
    pdfEnginePromise = Promise.all([
      import("pdfjs-dist/legacy/build/pdf.mjs"),
      import("pdfjs-dist/legacy/build/pdf.worker.min.mjs?url"),
    ]).then(([pdfjs, worker]) => {
      pdfjs.GlobalWorkerOptions.workerSrc = worker.default;
      return pdfjs;
    }).catch(error => {
      pdfEnginePromise = undefined;
      throw error;
    });
  }

  return pdfEnginePromise;
}


const workers = new WeakMap();
const closedContexts = new WeakSet();

export function preparePdfWorker(api) {
  if (!api) {
    return Promise.reject(new Error("Contesto API non disponibile"));
  }

  if (closedContexts.has(api)) {
    return Promise.reject(new Error("Contesto PDF chiuso"));
  }

  const existing = workers.get(api);
  if (existing) return existing.promise;

  const entry = {
    worker: null,
    closed: false,
    promise: null,
  };

  workers.set(api, entry);

  entry.promise = (async () => {
    const pdfjs = await preparePdfEngine();

    if (entry.closed) {
      throw new Error("Contesto PDF chiuso");
    }


    entry.worker = pdfjs.PDFWorker.create({});
    await entry.worker.promise;

    if (entry.closed) {
      throw new Error("Contesto PDF chiuso");
    }


    return { pdfjs, worker: entry.worker };
  })().catch(error => {
    if (workers.get(api) === entry) {
      workers.delete(api);
    }

    if (entry.worker && !entry.worker.destroyed) {
      entry.worker.destroy();
    }

    throw error;
  });

  return entry.promise;
}

export function invalidatePdfWorker(api, worker) {
  const entry = workers.get(api);

  if (!entry || entry.worker !== worker) return;

  workers.delete(api);
  entry.closed = true;

  if (!worker.destroyed) {
    worker.destroy();
  }
}

export function releasePdfWorker(api) {
  if (!api) return;

  closedContexts.add(api);

  const entry = workers.get(api);
  if (!entry) return;

  workers.delete(api);
  entry.closed = true;

  if (entry.worker && !entry.worker.destroyed) {
    entry.worker.destroy();
  }
}
