import { test } from "node:test";
import assert from "node:assert/strict";
import React, { act } from "react";
import { create } from "react-test-renderer";
import {
  useDelayedLoading,
  LOADING_DELAY_MS
} from "../src/components/useDelayedLoading.js";

globalThis.IS_REACT_ACT_ENVIRONMENT = true;

function Probe({ pending, context, operation }) {
  const visible = useDelayedLoading(
    pending, context, operation
  );

  return React.createElement(
    "span",
    null,
    visible ? "loading" : "hidden"
  );
}

function setup(t, initial = {}) {
  t.mock.timers.enable({ apis: ["setTimeout"] });

  let root;

  const render = (props) => React.createElement(
    React.StrictMode,
    null,
    React.createElement(Probe, props)
  );

  act(() => {
    root = create(render(initial));
  });

  t.after(() => {
    act(() => root.unmount());
    t.mock.timers.reset();
  });

  return {
    update(props) {
      act(() => root.update(render(props)));
    },
    tick(ms) {
      act(() => t.mock.timers.tick(ms));
    },
    visible() {
      return root.toJSON().children[0] === "loading";
    }
  };
}

test("Soglia esatta di 600 ms", t => {
  assert.equal(LOADING_DELAY_MS, 600);

  const h = setup(t, { pending: true });

  assert.equal(h.visible(), false);
  h.tick(599);
  assert.equal(h.visible(), false);
  h.tick(1);
  assert.equal(h.visible(), true);
});

test("Operazione rapida: nessun messaggio", t => {
  const h = setup(t, { pending: true });

  h.tick(200);
  h.update({ pending: false });
  h.tick(1000);

  assert.equal(h.visible(), false);
});

test("Completamento: scomparsa immediata", t => {
  const h = setup(t, { pending: true });

  h.tick(600);
  assert.equal(h.visible(), true);

  h.update({ pending: false });
  assert.equal(h.visible(), false);
});

test("Riapertura dello stesso documento", t => {
  const h = setup(t, {
    pending: true, operation: "pdf-1"
  });

  h.tick(600);
  assert.equal(h.visible(), true);

  h.update({ pending: false, operation: "pdf-1" });
  h.update({ pending: true, operation: "pdf-1" });

  assert.equal(h.visible(), false);
  h.tick(599);
  assert.equal(h.visible(), false);
  h.tick(1);
  assert.equal(h.visible(), true);
});

test("Cambio documento: cancellazione timer precedente", t => {
  const h = setup(t, {
    pending: true, operation: "pdf-1"
  });

  h.tick(500);
  h.update({ pending: true, operation: "pdf-2" });

  h.tick(100);
  assert.equal(h.visible(), false);

  h.tick(500);
  assert.equal(h.visible(), true);
});

test("Cambio contesto: nessuno stato residuo", t => {
  const h = setup(t, {
    pending: true, context: "bar-1"
  });

  h.tick(600);
  assert.equal(h.visible(), true);

  h.update({ pending: true, context: "bar-2" });
  assert.equal(h.visible(), false);

  h.tick(600);
  assert.equal(h.visible(), true);

  h.update({ pending: true, context: "bar-1" });
  assert.equal(h.visible(), false);
});
