// A stand-in for "react" in the render check. createElement keeps an element as plain data.
// A small hook runtime lets a component run its effects and its state updates without a browser.
// The harness (render_run.mjs) reaches the runtime through globalThis.__reactRt.
export const createElement = (type, props, ...children) => ({ type, props: props || {}, children: children.flat(Infinity) });
export const Fragment = "Fragment";

const rt = (globalThis.__reactRt = { cur: null });
const same = (a, b) => a && b && a.length === b.length && a.every((v, i) => Object.is(v, b[i]));
const slot = () => {
  const inst = rt.cur;
  if (!inst) throw new Error("hook called outside of a render");
  return [inst, inst.i++];
};
const useState = (init) => {
  const [inst, i] = slot();
  if (!(i in inst.state)) inst.state[i] = typeof init === "function" ? init() : init;
  const set = (v) => {
    const next = typeof v === "function" ? v(inst.state[i]) : v;
    if (!Object.is(next, inst.state[i])) {
      inst.state[i] = next;
      inst.dirty = true;
    }
  };
  return [inst.state[i], set];
};
const useEffect = (fn, deps) => {
  const [inst, i] = slot();
  const old = inst.effectDeps[i];
  if (deps && old && same(deps, old)) return;
  inst.effectDeps[i] = deps;
  inst.effects.push(fn);
};
const useMemo = (fn, deps) => {
  const [inst, i] = slot();
  const old = inst.memo[i];
  if (old && deps && same(deps, old.deps)) return old.value;
  const value = fn();
  inst.memo[i] = { deps, value };
  return value;
};
const useRef = (v) => {
  const [inst, i] = slot();
  return (inst.memo[i] ??= { value: { current: v } }).value;
};
const useCallback = (fn, deps) => useMemo(() => fn, deps);
export default { createElement, Fragment, useState, useEffect, useMemo, useRef, useCallback };
export { useState, useEffect, useMemo, useRef, useCallback };
