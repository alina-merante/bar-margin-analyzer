import * as React from "react";
import { createRoot } from "react-dom/client";
import { PDFDocument } from "pdf-lib";
import { ApiContext } from "../../src/ApiContext.jsx";
import CashDocumentViewer from "../../src/components/CashDocumentViewer.jsx";

export async function setup() {
  const pdf = await PDFDocument.create();

  for (let i = 1; i <= 3; i++) {
    const page = pdf.addPage([595, 842]);

    page.drawText(`Test document - page ${i}`, {
      x: 50,
      y: 780,
      size: 20
    });
  }

  const bytes = await pdf.save();
  const requests = [];
  const created = [];
  const revoked = [];

  const originalCreate = URL.createObjectURL.bind(URL);
  const originalRevoke = URL.revokeObjectURL.bind(URL);

  URL.createObjectURL = blob => {
    const url = originalCreate(blob);
    created.push(url);
    return url;
  };

  URL.revokeObjectURL = url => {
    revoked.push(url);
    originalRevoke(url);
  };

  const api = {
    fetch(path) {
      return new Promise(resolve => {
        requests.push({ path, resolve });
      });
    }
  };

  const root = createRoot(document.getElementById("test-root"));

  root.render(
    React.createElement(
      ApiContext.Provider,
      { value: api },
      React.createElement(
        "div",
        { className: "dashboard-shell" },
        React.createElement(CashDocumentViewer, {
          fileUrl: "/uploads/documents/test.pdf"
        })
      )
    )
  );

  window.viewerHarness = {
    requests,
    created,
    revoked,

    resolve(index, mode) {
      const headers = {
        "Content-Type": "application/pdf"
      };

      let response;

      if (mode === "missing") {
        response = new Response(null, { status: 404 });
      } else if (mode === "invalid") {
        response = new Response("Invalid PDF content", {
          headers
        });
      } else {
        response = new Response(bytes, { headers });
      }

      requests[index].resolve(response);
    }
  };
}
