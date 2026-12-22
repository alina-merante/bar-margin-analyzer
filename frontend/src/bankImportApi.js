const BASE = "/api/bank-imports/drafts";

export class BankImportError extends Error {
  constructor(status, detail) {
    super(
      typeof detail === "string"
        ? detail
        : detail?.message || `Operazione non riuscita (${status}).`
    );
    this.name = "BankImportError";
    this.status = status;
    this.detail = detail;
    this.code = detail?.code ?? null;
  }
}

export function createBankImportApi(fetch) {
  async function request(path = "", options = {}) {
    const response = await fetch(`${BASE}${path}`, options);
    const body = await response.json().catch(() => null);

    if (!response.ok) {
      throw new BankImportError(response.status, body?.detail);
    }

    if (!body || typeof body !== "object") {
      throw new Error("Risposta del server non valida.");
    }

    return body;
  }

  function jsonRequest(path, method, payload) {
    return request(path, {
      method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  }

  return {
    upload(file, month) {
      const body = new FormData();
      body.append("file", file);
      body.append("month", month);
      body.append("auto_import", "true");
      return request("", { method: "POST", body });
    },

    list({ status = "pending", offset = 0, limit = 50 } = {}) {
      const query = new URLSearchParams({ status, offset, limit });
      return request(`?${query}`);
    },

    detail(id) {
      return request(`/${id}`);
    },

    updateRow(id, rowId, payload) {
      return jsonRequest(`/${id}/rows/${rowId}`, "PATCH", payload);
    },

    addRow(id, payload) {
      return jsonRequest(`/${id}/rows`, "POST", payload);
    },

    deleteRow(id, rowId, version) {
      return jsonRequest(`/${id}/rows/${rowId}/delete`, "POST", {
        version,
      });
    },

    confirm(id, payload) {
      return jsonRequest(`/${id}/confirm`, "POST", payload);
    },

    discard(id, version, reason) {
      return jsonRequest(`/${id}/discard`, "POST", {
        version,
        reason,
      });
    },
  };
}
