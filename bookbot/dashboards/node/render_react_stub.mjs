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
  // As React does: what the effect of before gave back runs first (it stops a subscription or a late answer).
  inst.effects.push(() => {
    const clean = (inst.cleanups ??= {});
    if (typeof clean[i] === "function") clean[i]();
    return (clean[i] = fn());
  });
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
const useReducer = (reducer, initial, init) => {
  const [state, set] = useState(() => (init ? init(initial) : initial));
  const latest = useRef(reducer);
  latest.current = reducer;
  const dispatch = useCallback((action) => set((s) => latest.current(s, action)), []);
  return [state, dispatch];
};
let ids = 0;
const useId = () => useState(() => `:r${(ids++).toString(36)}:`)[0];
// The snapshot is read at each render. A store that changes makes the component render again. As React does, it refuses
// a getSnapshot that gives another value each time: such a component would render for ever.
const useSyncExternalStore = (subscribe, getSnapshot) => {
  const value = getSnapshot();
  if (!Object.is(value, getSnapshot())) throw new Error("the result of getSnapshot should be cached");
  const [inst] = slot();
  const shown = useRef(value);
  shown.current = value;
  const read = useRef(getSnapshot);
  read.current = getSnapshot;
  useEffect(() => {
    const check = () => {
      if (!Object.is(read.current(), shown.current)) inst.dirty = true;
    };
    check(); // The store may have changed between the render and this effect.
    return subscribe(check);
  }, [subscribe]);
  return value;
};
const hooks = { useState, useEffect, useMemo, useRef, useCallback, useReducer, useId, useSyncExternalStore };
export default { createElement, Fragment, ...hooks };
export { useState, useEffect, useMemo, useRef, useCallback, useReducer, useId, useSyncExternalStore };
