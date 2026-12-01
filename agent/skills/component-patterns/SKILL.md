---
name: component-patterns
description: Modern React component architecture patterns for reusable, accessible, and maintainable UI code. Use when building design system primitives, shared components, complex stateful widgets, or refactoring prop-heavy components into clean, composable APIs.
---

# React Component Patterns

Choose the simplest pattern that solves the problem. Prefer composition and colocation over premature abstraction—only introduce reusable patterns when a component is shared across multiple contexts or its prop API becomes hard to maintain.

## 1. Composition Over Configuration (Default First)

Before adding boolean flags or layout props (`hasHeader`, `showFooter`, `isCompact`, `iconPosition`), split the component into composable structural pieces using `children` and named slots.

```tsx
import type { ReactNode } from "react";

interface CardProps {
  children: ReactNode;
  className?: string;
}

export function Card({ children, className = "" }: CardProps) {
  return (
    <section className={`rounded-xl border border-slate-200 bg-white ${className}`}>
      {children}
    </section>
  );
}

export function CardHeader({ children, className = "" }: CardProps) {
  return <div className={`border-b border-slate-100 px-5 py-4 ${className}`}>{children}</div>;
}

export function CardBody({ children, className = "" }: CardProps) {
  return <div className={`p-5 ${className}`}>{children}</div>;
}

export function CardFooter({ children, className = "" }: CardProps) {
  return (
    <div className={`flex items-center justify-end gap-2 border-t border-slate-100 px-5 py-3 ${className}`}>
      {children}
    </div>
  );
}
```

> **Rule of thumb:** If a component accumulates more than 3–4 boolean/layout props, refactor it into composable subcomponents.

## 2. Compound Components (Shared Implicit State)

Use when multiple subcomponents coordinate shared state (Tabs, Accordion, Dropdown, Dialog).

**Best practices:**
- Support **both controlled and uncontrolled** usage (`value` + `onValueChange` OR `defaultValue`).
- Export **named subcomponents** (`Tabs`, `TabsList`, `TabsTrigger`, `TabsContent`) rather than attaching properties (`Tabs.List`). Property assignment breaks across React Server Component (RSC) boundaries and hurts tree-shaking.
- Memoize context values and link interactive parts with `useId()` for accessibility.

```tsx
import {
  createContext,
  useContext,
  useId,
  useMemo,
  useState,
  useCallback,
  type ReactNode,
} from "react";

interface TabsContextValue {
  activeValue: string;
  selectTab: (value: string) => void;
  baseId: string;
}

const TabsContext = createContext<TabsContextValue null |>(null);

function useTabsContext() {
  const ctx = useContext(TabsContext);
  if (!ctx) {
    throw new Error("Tabs subcomponents must be rendered inside <Tabs>.");
  }
  return ctx;
}

interface TabsProps {
  defaultValue?: string;
  value?: string;
  onValueChange?: (value: string) => void;
  children: ReactNode;
  className?: string;
}

export function Tabs({
  defaultValue = "",
  value: controlledValue,
  onValueChange,
  children,
  className = "",
}: TabsProps) {
  const [uncontrolledValue, setUncontrolledValue] = useState(defaultValue);
  const isControlled = controlledValue !== undefined;
  const activeValue = isControlled ? controlledValue : uncontrolledValue;
  const baseId = useId();

  const selectTab = useCallback(
    (next: string) => {
      if (!isControlled) setUncontrolledValue(next);
      onValueChange?.(next);
    },
    [isControlled, onValueChange]
  );

  const contextValue = useMemo(
    () => ({ activeValue, selectTab, baseId }),
    [activeValue, selectTab, baseId]
  );

  return (
    <TabsContext.Provider value="{contextValue}">
      <div className={`w-full ${className}`}>{children}</div>
    </TabsContext.Provider>
  );
}

export function TabsList({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <div role="tablist" className={`flex gap-1 border-b border-slate-200 ${className}`}>
      {children}
    </div>
  );
}

interface TabsTriggerProps {
  value: string;
  children: ReactNode;
  disabled?: boolean;
  className?: string;
}

export function TabsTrigger({
  value,
  children,
  disabled = false,
  className = "",
}: TabsTriggerProps) {
  const { activeValue, selectTab, baseId } = useTabsContext();
  const isSelected = activeValue === value;

  return (
    <button
      type="button"
      role="tab"
      id={`${baseId}-tab-${value}`}
      aria-selected={isSelected}
      aria-controls={`${baseId}-panel-${value}`}
      data-state={isSelected ? "active" : "inactive"}
      disabled={disabled}
      onClick={() => selectTab(value)}
      className={`-mb-px border-b-2 px-4 py-2 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-400 disabled:opacity-50 ${
        isSelected
          ? "border-slate-900 text-slate-900"
          : "border-transparent text-slate-500 hover:text-slate-800"
      } ${className}`}
    >
      {children}
    </button>
  );
}

interface TabsContentProps {
  value: string;
  children: ReactNode;
  className?: string;
}

export function TabsContent({ value, children, className = "" }: TabsContentProps) {
  const { activeValue, baseId } = useTabsContext();
  if (activeValue !== value) return null;

  return (
    <div
      role="tabpanel"
      id={`${baseId}-panel-${value}`}
      aria-labelledby={`${baseId}-tab-${value}`}
      tabIndex={0}
      className={`py-4 focus-visible:outline-none ${className}`}
    >
      {children}
    </div>
  );
}
```

## 3. Custom Hooks (Reusable Stateful Logic)

Extract non-visual logic, subscriptions, and state synchronization into focused hooks. Prefer `useSyncExternalStore` over `useEffect` for browser API subscriptions to prevent SSR hydration mismatches and tearing.

```tsx
import { useState, useEffect, useCallback, useSyncExternalStore } from "react";

// 1. useControllableState - Dual controlled/uncontrolled pattern for reusable inputs
export function useControllableState<T>({
  value,
  defaultValue,
  onChange,
}: {
  value?: T;
  defaultValue: T;
  onChange?: (next: T) => void;
}) {
  const [internal, setInternal] = useState<T>(defaultValue);
  const isControlled = value !== undefined;
  const current = isControlled ? value : internal;

  const setValue = useCallback(
    (next: T | ((prev: T) => T)) => {
      const resolved = typeof next === "function" ? (next as (prev: T) => T)(current) : next;
      if (!isControlled) setInternal(resolved);
      onChange?.(resolved);
    },
    [current, isControlled, onChange]
  );

  return [current, setValue] as const;
}

// 2. useDebounce - Delay rapid updates (search inputs, filters)
export function useDebounce<T>(value: T, delayMs: number): T {
  const [debounced, setDebounced] = useState(value);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), delayMs);
    return () => window.clearTimeout(timer);
  }, [value, delayMs]);

  return debounced;
}

// 3. useMediaQuery - SSR-safe media query subscription via useSyncExternalStore
export function useMediaQuery(query: string, serverFallback = false): boolean {
  const subscribe = useCallback(
    (onStoreChange: () => void) => {
      const media = window.matchMedia(query);
      media.addEventListener("change", onStoreChange);
      return () => media.removeEventListener("change", onStoreChange);
    },
    [query]
  );

  const getSnapshot = () => window.matchMedia(query).matches;
  const getServerSnapshot = () => serverFallback;

  return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
}

// 4. useLocalStorage - Safe persisted state with quota/SSR guards
export function useLocalStorage<T>(key: string, initialValue: T) {
  const [storedValue, setStoredValue] = useState<T>(() => {
    if (typeof window === "undefined") return initialValue;
    try {
      const raw = window.localStorage.getItem(key);
      return raw !== null ? (JSON.parse(raw) as T) : initialValue;
    } catch {
      return initialValue;
    }
  });

  const setValue = useCallback(
    (next: T | ((prev: T) => T)) => {
      setStoredValue((prev) => {
        const resolved = typeof next === "function" ? (next as (prev: T) => T)(prev) : next;
        try {
          window.localStorage.setItem(key, JSON.stringify(resolved));
        } catch {
          // Ignore storage quota / private mode errors
        }
        return resolved;
      });
    },
    [key]
  );

  return [storedValue, setValue] as const;
}
```

## 4. Render Props (Inversion of Rendering Control)

Hooks replaced most legacy render-prop wrappers (like mouse trackers). Use render props today specifically when a **generic container** manages iteration, virtualization, filtering, or state, while the **caller controls item markup**.

```tsx
import type { Key, ReactNode } from "react";

interface DataListProps<T> {
  items: readonly T[];
  getKey: (item: T, index: number) => Key;
  renderItem: (item: T, index: number) => ReactNode;
  renderEmpty?: () => ReactNode;
  className?: string;
}

export function DataList<T>({
  items,
  getKey,
  renderItem,
  renderEmpty,
  className = "",
}: DataListProps<T>) {
  if (items.length === 0) {
    return <>{renderEmpty ? renderEmpty() : <p className="text-sm text-slate-500">No items found.</p>}</>;
  }

  return (
    <ul className={`divide-y divide-slate-100 ${className}`}>
      {items.map((item, index) => (
        <li key={getKey(item, index)}>{renderItem(item, index)}</li>
      ))}
    </ul>
  );
}
```

## 5. Polymorphic Components & Slot Guidance

Use polymorphic components sparingly for low-level primitives (`Button`, `Text`, `Box`) that legitimately render as different HTML elements or router links.

- **React 19:** `ref` is a standard prop, so `ComponentPropsWithRef<C>` works cleanly without `forwardRef` wrappers.
- **Design-system note:** Heavy `as` generics slow down TypeScript type-checking at scale. If you already use Radix UI or a slot utility, prefer `asChild` composition over polymorphic `as`.

```tsx
import type { ComponentPropsWithRef, ElementType, ReactNode } from "react";

type PolymorphicProps<C ElementType, OwnProps="object" extends> = OwnProps & {
  as?: C;
  children?: ReactNode;
} & Omit<ComponentPropsWithRef<C>, keyof OwnProps | "as">;

interface ButtonOwnProps {
  variant?: "primary" | "secondary" | "ghost";
  size?: "sm" | "md" | "lg";
}

const variantClasses: Record<NonNullable<ButtonOwnProps["variant"]>, string> = {
  primary: "bg-slate-900 text-white hover:bg-slate-800",
  secondary: "border border-slate-300 bg-white text-slate-900 hover:bg-slate-50",
  ghost: "text-slate-700 hover:bg-slate-100",
};

const sizeClasses: Record<NonNullable<ButtonOwnProps["size"]>, string> = {
  sm: "h-8 px-3 text-xs",
  md: "h-10 px-4 text-sm",
  lg: "h-11 px-5 text-base",
};

export function Button<C ElementType="button" extends>({
  as,
  variant = "primary",
  size = "md",
  className = "",
  children,
  ...props
}: PolymorphicProps<C, ButtonOwnProps>) {
  const Component = as ?? "button";
  const defaultType = Component === "button" ? { type: "button" as const } : {};

  return (
    <Component ${className}`} ${sizeClasses[size]}${variantClasses[variant]} className="{`inline-flex" disabled:opacity-50 disabled:pointer-events-none focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-400 font-medium items-center justify-center rounded-lg transition-colors {...defaultType} {...props}>
      {children}
    </Component>
  );
}
```

## Decision Matrix

| Pattern | Best For | Avoid When |
|---------|----------|------------|
| **Composition / Slots** | Flexible layouts (`Card`, `Modal`, `PageShell`) | A single atomic element with fixed markup |
| **Compound Components** | Related controls sharing implicit state (`Tabs`, `Accordion`, `Select`) | Simple parent-child passing 1–2 props |
| **Custom Hooks** | Stateful logic, side effects, browser subscriptions | Pure data transforms (use plain functions instead) |
| **Render Props** | Generic lists, tables, virtualizers, headless item renderers | Sharing non-visual state (use a custom hook) |
| **Polymorphic (`as`)** | Low-level primitives (`Button`, `Text`, `Link`) | Feature components or deep component trees (hurts TS perf) |

## Anti-Patterns to Avoid

- **Premature abstraction:** Don't build a polymorphic compound component for UI used in only one place.
- **Boolean-prop explosion:** Replace `<Modal isLarge hasCloseIcon noPadding stickyFooter />` with composable subcomponents and semantic variants.
- **Dot-notation exports in RSC apps:** Prefer `export { Tabs, TabsList, TabsTrigger }` over `Tabs.List = ...`.
- **Unmemoized Context objects:** Passing `value={{ state, setState }}` directly triggers re-renders across every consumer on every parent render.
- **Effect-synced derived state:** Compute derived values during render instead of storing them in `useState` + `useEffect`.