---
name: frontend-design
description: Create distinctive, production-grade frontend interfaces with high design craft and engineering rigor. Use when building web components, landing pages, dashboards, or full applications to deliver polished, accessible, responsive code that avoids generic AI aesthetics.
license: Complete terms in LICENSE.txt
---

This skill guides the creation of distinctive, production-ready frontend interfaces that combine bold aesthetic direction with solid engineering. Every build should look intentionally art-directed and work flawlessly across devices.

## 1. Design Direction (Before Writing Code)

Commit to a clear conceptual direction before generating markup or styles:

- **Purpose & Audience:** Define what the user needs to accomplish and whether the interface is **expressive** (landing page, portfolio, editorial) or **functional** (dashboard, form, tool, SaaS app).
- **Aesthetic Tone:** Choose one cohesive visual identity and commit to it—such as editorial/magazine, utilitarian/industrial, Swiss typographic, warm organic, luxury minimalist, retro-futuristic, brutalist, or tactile craft.
- **Visual Anchor:** Define one signature detail that makes the interface memorable (e.g., a sharp typographic scale, an asymmetric hero grid, a textured surface, or a crisp interactive transition).
- **Mode Calibration:**
  - *Marketing / Editorial:* Prioritize bold typography, asymmetry, dramatic negative space, and choreographed entrance reveals.
  - *Apps / Dashboards / Forms:* Prioritize visual hierarchy, effortless scannability, crisp alignment, restrained accents, and tactile interactive states (hover, focus, active, disabled, loading, empty).

## 2. Core Aesthetic Guidelines

### Typography
- Pair a characterful **display font** with a clean, highly readable **body font** (and a dedicated **monospace font** for metrics, codes, or labels when relevant).
- Load fonts cleanly (e.g., Google Fonts with `display=swap` and intentional fallback stacks).
- Establish a clear type scale using fluid sizing (`clamp()`) for headings, tight tracking on large display type, and comfortable line height (`1.5`–`1.7`) for body copy.
- **Avoid:** Defaulting to Inter, Roboto, Arial, system UI stacks, or repeating Space Grotesk across projects.

### Color & Surface System
- Define all colors as semantic CSS custom properties (`--bg-canvas`, `--bg-surface`, `--text-primary`, `--text-muted`, `--border-subtle`, `--accent`, `--accent-contrast`).
- Follow a disciplined **60 / 30 / 10** hierarchy: a strong base canvas, subtle surface separation, and one sharp accent color.
- Vary naturally between light and dark themes based on context—never default blindly to dark neon or generic white-with-purple-gradient palettes.
- Create depth with intentional details: hairline borders, subtle noise/grain textures, layered tonal surfaces, or soft directional shadows instead of heavy blur or glowing drop shadows.

### Layout & Spatial Composition
- Use CSS Grid and Flexbox deliberately; break monotony with asymmetry, varied column spans, generous breathing room, or crisp proportions when justified.
- Align everything to a consistent spacing scale (4px / 8px rhythm).
- Avoid centering every section; use strong left-aligned typographic grids for readability and structure.

### Motion & Micro-Interactions
- Focus motion on high-impact moments: staggered page-load reveals, crisp hover/press feedback, and smooth state transitions.
- Animate **only GPU-composited properties** (`transform`, `opacity`, `clip-path`). Never animate layout-thrashing properties (`width`, `height`, `top`, `left`).
- Prefer lightweight CSS transitions/keyframes for HTML builds; use Motion/Framer Motion in React when available.
- Always respect `@media (prefers-reduced-motion: reduce)`.

## 3. Strict Anti-Patterns ("AI Slop" Guardrails)

Never produce:
- Purple/indigo-to-cyan gradients on generic white or dark navy backgrounds.
- Repetitive 3-column feature cards with circular pastel icon badges and identical shadows.
- Overused glassmorphism (`backdrop-filter: blur`) or neon glow effects without conceptual reason.
- Cliché placeholder copy ("Revolutionize your workflow", "Acme Corp", "John Doe", fake "99.9% uptime" badges). Write realistic, domain-authentic copy instead.
- Broken external image URLs. Use crisp inline SVGs, CSS geometric/procedural visuals, or clean geometric placeholders when real assets are unavailable.

## 4. Production Engineering Standards

Every implementation must be genuinely usable, not just a static mockup:

- **Responsive First:** Works cleanly from mobile (`360px`) to desktop (`1440px+`) with zero unintended horizontal overflow.
- **Accessibility (WCAG AA):**
  - Semantic HTML (`<header>`, `<main>`, `<nav>`, `<section>`, `<button>`, proper heading hierarchy).
  - Minimum `4.5:1` contrast for normal text and `3:1` for large text and UI controls.
  - Visible keyboard focus states (`:focus-visible`) on all interactive elements.
  - Meaningful `aria-label` attributes on icon-only buttons and proper `<label>` associations on form inputs.
- **Interactive Completeness:** Wire up real client-side interactions (tabs, toggles, drawers, modals, form validation, filters) cleanly with zero console errors.
- **Clean Architecture:** Keep styling modular with CSS variables and clean utility/component structure; match complexity to the design vision (restraint for minimal UIs, rich orchestration for expressive builds).

## 5. Pre-Delivery Checklist

Before finalizing code, verify:
1. **Distinctive Identity:** Does it look custom-designed for this specific domain rather than a generic template?
2. **Visual Hierarchy:** Is the primary action or message immediately clear within 2 seconds?
3. **Typography & Contrast:** Are fonts loaded, sizes well-proportioned, and text contrast crisp across all states?
4. **Responsiveness & States:** Do mobile layouts, hover/focus/active states, and interactive behaviors work without overflow or broken assets?
5. **Motion Discipline:** Are animations smooth, purposeful, and wrapped with `prefers-reduced-motion` support?