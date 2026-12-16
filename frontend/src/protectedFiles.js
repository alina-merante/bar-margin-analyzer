const pendingProtectedFiles = new WeakMap();

export function fetchProtectedBlob(api, path) {
  let pending = pendingProtectedFiles.get(api);

  if (!pending) {
    pending = new Map();
    pendingProtectedFiles.set(api, pending);
  }

  if (pending.has(path)) {
    return pending.get(path);
  }

  const request = (async () => {
    const response = await api.fetch(path);

    if (!response.ok) {
      throw new Error(
        `Documento non disponibile (${response.status})`
      );
    }

    return response.blob();
  })().finally(() => {
    pending.delete(path);
  });

  pending.set(path, request);
  return request;
}
