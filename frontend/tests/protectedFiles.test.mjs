import test from "node:test";
import assert from "node:assert/strict";
import { fetchProtectedBlob } from "../src/protectedFiles.js";

const PATH = "/api/uploads/documents/test.pdf";

function deferred() {
  let resolve;
  let reject;

  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });

  return { promise, resolve, reject };
}

function pdf(content) {
  return new Response(content, {
    status: 200,
    headers: {
      "Content-Type": "application/pdf"
    }
  });
}

test("concurrent requests share one download", async () => {
  const pending = deferred();
  let calls = 0;

  const api = {
    fetch(path) {
      assert.equal(path, PATH);
      calls++;
      return pending.promise;
    }
  };

  const first = fetchProtectedBlob(api, PATH);
  const second = fetchProtectedBlob(api, PATH);

  assert.equal(first, second);
  assert.equal(calls, 1);

  pending.resolve(pdf("document A"));

  const results = await Promise.all([first, second]);

  assert.equal(await results[0].text(), "document A");
  assert.equal(results[0], results[1]);
});

test("different API clients never share downloads", async () => {
  const a = deferred();
  const b = deferred();

  let callsA = 0;
  let callsB = 0;

  const apiA = {
    fetch() {
      callsA++;
      return a.promise;
    }
  };

  const apiB = {
    fetch() {
      callsB++;
      return b.promise;
    }
  };

  const first = fetchProtectedBlob(apiA, PATH);
  const second = fetchProtectedBlob(apiB, PATH);

  assert.notEqual(first, second);
  assert.equal(callsA, 1);
  assert.equal(callsB, 1);

  b.resolve(pdf("document B"));
  a.resolve(pdf("document A"));

  assert.equal(await (await second).text(), "document B");
  assert.equal(await (await first).text(), "document A");
});

test("different paths never share downloads", async () => {
  const calls = [];

  const api = {
    async fetch(path) {
      calls.push(path);
      return pdf(path);
    }
  };

  const paths = [
    PATH,
    "/api/uploads/documents/other.pdf"
  ];

  const results = await Promise.all(
    paths.map(path => fetchProtectedBlob(api, path))
  );

  assert.deepEqual(calls, paths);

  assert.deepEqual(
    await Promise.all(results.map(blob => blob.text())),
    paths
  );
});

test("completed downloads are not cached", async () => {
  let calls = 0;

  const api = {
    async fetch() {
      calls++;
      return pdf(`version ${calls}`);
    }
  };

  const first = await fetchProtectedBlob(api, PATH);
  const second = await fetchProtectedBlob(api, PATH);

  assert.equal(calls, 2);
  assert.equal(await first.text(), "version 1");
  assert.equal(await second.text(), "version 2");
});

for (const status of [401, 403, 404, 500]) {
  test(`HTTP ${status} does not poison subsequent downloads`, async () => {
    let calls = 0;

    const api = {
      async fetch() {
        calls++;

        return calls === 1
          ? new Response(null, { status })
          : pdf("retry");
      }
    };

    await assert.rejects(
      fetchProtectedBlob(api, PATH),
      new RegExp(String(status))
    );

    const result = await fetchProtectedBlob(api, PATH);

    assert.equal(calls, 2);
    assert.equal(await result.text(), "retry");
  });
}

test("aborted downloads can be retried", async () => {
  let calls = 0;

  const api = {
    async fetch() {
      calls++;

      if (calls === 1) {
        throw new DOMException("Aborted", "AbortError");
      }

      return pdf("retry after abort");
    }
  };

  await assert.rejects(
    fetchProtectedBlob(api, PATH),
    { name: "AbortError" }
  );

  const result = await fetchProtectedBlob(api, PATH);

  assert.equal(calls, 2);
  assert.equal(await result.text(), "retry after abort");
});

test("failed old client cannot invalidate new client", async () => {
  const old = deferred();
  const current = deferred();

  const apiOld = {
    fetch: () => old.promise
  };

  const apiCurrent = {
    fetch: () => current.promise
  };

  const first = fetchProtectedBlob(apiOld, PATH);
  const second = fetchProtectedBlob(apiCurrent, PATH);

  const rejection = assert.rejects(first, {
    name: "AbortError"
  });

  old.reject(new DOMException("Aborted", "AbortError"));

  await rejection;

  assert.equal(
    fetchProtectedBlob(apiCurrent, PATH),
    second
  );

  current.resolve(pdf("current document"));

  assert.equal(
    await (await second).text(),
    "current document"
  );
});
