
const testProfile = process.env.BMA_TEST_PROFILE ?? "bank";
const isolatedUrls = {
  bank: "http://127.0.0.1:5175",
  integration: "http://127.0.0.1:5176",
};
if (!Object.hasOwn(isolatedUrls, testProfile)) {
  throw new Error("Profilo acceptance non consentito");
}
const isolatedBaseURL = isolatedUrls[testProfile];

import { test, expect } from "../../../../frontend/node_modules/@playwright/test/index.mjs";

test("AT-PDF-SEC-01: protected files context lifecycle", async ({
  page,
  baseURL
}) => {
  test.skip(baseURL !== isolatedBaseURL,
    "Richiede ambiente Vite isolato");

  await page.route("**/__protected-files-test__", route =>
    route.fulfill({
      contentType: "text/html",
      body: '<html><body><div id="test-root"></div></body></html>'
    })
  );

  await page.goto("/__protected-files-test__");

  await page.evaluate(async () => {
    const RefreshRuntime = (
      await import("/@react-refresh")
    ).default;

    RefreshRuntime.injectIntoGlobalHook(window);
    window.$RefreshReg$ = () => {};
    window.$RefreshSig$ = () => type => type;
    window.__vite_plugin_react_preamble_installed__ = true;

    const {
      React,
      createRoot,
      ApiContext,
      useProtectedFiles
    } = await import("/tests/browser/protectedFilesHarness.js");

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

    function client(name) {
      return {
        fetch(path) {
          return new Promise(resolve => {
            requests.push({ name, path, resolve });
          });
        }
      };
    }

    const clients = {
      A: client("A"),
      B: client("B")
    };

    const root = createRoot(document.getElementById("test-root"));

    function Probe({ paths }) {
      const result = useProtectedFiles(paths);

      return React.createElement(
        "output",
        { id: "result" },
        JSON.stringify(result.urls)
      );
    }

    window.harness = {
      requests,
      created,
      revoked,

      show(name, paths) {
        root.render(
          React.createElement(
            ApiContext.Provider,
            { value: clients[name] },
            React.createElement(Probe, { paths })
          )
        );
      },

      resolve(index, content) {
        requests[index].resolve(
          new Response(content, {
            headers: {
              "Content-Type": "application/pdf"
            }
          })
        );
      },

      close() {
        root.unmount();
      }
    };
  });

  const documentPath = "/uploads/documents/test.pdf";
  const result = page.locator("#result");

  const requestCount = () =>
    page.evaluate(() => window.harness.requests.length);

  const urls = () =>
    page.evaluate(() =>
      JSON.parse(document.getElementById("result").textContent)
    );

  await test.step("Old response cannot appear in new context", async () => {
    await page.evaluate(path => {
      window.harness.show("A", [path]);
    }, documentPath);

    await expect.poll(requestCount).toBe(1);

    await page.evaluate(path => {
      window.harness.show("B", [path]);
    }, documentPath);

    await expect.poll(requestCount).toBe(2);
    await expect(result).toHaveText("[]");

    await page.evaluate(() => {
      window.harness.resolve(1, "document B");
    });

    await expect.poll(async () => (await urls()).length).toBe(1);

    const currentUrl = (await urls())[0];

    expect(await page.evaluate(async url =>
      (await fetch(url)).text(), currentUrl
    )).toBe("document B");

    await page.evaluate(() => {
      window.harness.resolve(0, "document A");
    });

    await expect.poll(async () =>
      page.evaluate(() => window.harness.created.length)
    ).toBe(1);

    expect(await urls()).toEqual([currentUrl]);
  });

  await test.step("Changing context revokes previous object URL", async () => {
    const previousUrl = (await urls())[0];

    await page.evaluate(path => {
      window.harness.show("A", [path]);
    }, documentPath);

    await expect(result).toHaveText("[]");
    await expect.poll(requestCount).toBe(3);

    await expect.poll(() =>
      page.evaluate(url =>
        window.harness.revoked.includes(url), previousUrl
      )
    ).toBe(true);

    await page.evaluate(() => {
      window.harness.resolve(2, "new document A");
    });

    await expect.poll(async () => (await urls()).length).toBe(1);
  });

  await test.step("Changing document revokes previous URL", async () => {
    const previousUrl = (await urls())[0];

    await page.evaluate(() => {
      window.harness.show("A", [
        "/uploads/documents/another.pdf"
      ]);
    });

    await expect(result).toHaveText("[]");
    await expect.poll(requestCount).toBe(4);

    await expect.poll(() =>
      page.evaluate(url =>
        window.harness.revoked.includes(url), previousUrl
      )
    ).toBe(true);

    await page.evaluate(() => {
      window.harness.resolve(3, "another document");
    });

    await expect.poll(async () => (await urls()).length).toBe(1);
  });

  await test.step("Closing during download ignores late response", async () => {
    await page.evaluate(() => {
      window.harness.show("A", [
        "/uploads/documents/pending.pdf"
      ]);
    });

    await expect.poll(requestCount).toBe(5);

    await page.evaluate(() => {
      window.harness.show("A", []);
    });

    await expect(result).toHaveText("[]");

    const before = await page.evaluate(() =>
      window.harness.created.length
    );

    await page.evaluate(async () => {
      window.harness.resolve(4, "late document");
      await new Promise(resolve => setTimeout(resolve, 100));
    });

    expect(await page.evaluate(() =>
      window.harness.created.length
    )).toBe(before);

    await expect(result).toHaveText("[]");

    await page.evaluate(path => {
      window.harness.show("A", [path]);
    }, documentPath);

    await expect.poll(requestCount).toBe(6);

    await page.evaluate(() => {
      window.harness.resolve(5, "final document");
    });

    await expect.poll(async () => (await urls()).length).toBe(1);
  });

  await test.step("Unmount revokes active object URL", async () => {
    const previousUrl = (await urls())[0];

    await page.evaluate(() => window.harness.close());

    await expect.poll(() =>
      page.evaluate(url =>
        window.harness.revoked.includes(url), previousUrl
      )
    ).toBe(true);

    await expect(result).toHaveCount(0);
  });
});
