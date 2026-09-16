# Design principle: optimized architecture by default

Prefer plain React components and local CSS for consistent, lightweight design. Every design change must preserve responsiveness and minimize render, network, hydration, and main-thread work. Performance is an acceptance criterion, not a later cleanup task. Zero latency cannot be guaranteed: measure regressions and state the environment and limitations of any performance claim.

## Architecture rules

- Core quant calculations, strategies, data processing, and persistence stay in framework-independent Python packages. Flask is a transport layer; Next.js composes screens and proxies requests.
- Use server components for static documentation and content. Keep client boundaries limited to interactive screens. Shared visual primitives must remain stateless, with no hooks, effects, or additional providers.
- Use local CSS and native HTML elements. Do not add a component framework, runtime styling library, remote font styles, or CDN assets for basic styling.
- Extract reusable plain React components when they reduce duplication. Preserve native semantics, keyboard support, disabled states and existing domain-specific styles. Prefer native HTML controls for forms, tables and disclosure panels.
- Keep live polling state isolated from static content and expensive charts. Reuse data already fetched; avoid polling overlaps and cancel obsolete work. Do not trigger heavy calculations from render functions or rebuild chart instances on unrelated UI updates.
- Keep charts in their owning features. Do not import Highcharts into the root layout or primitive components. Memoize expensive chart options and reserve chart height to prevent layout shifts. Evaluate dynamic loading using measured initial-load and first-chart costs; do not introduce a waterfall without evidence of benefit.
- Keep asynchronous backtests off the request/render path. Bound data sizes, concurrency and history lists. No new render-time requests solely for component styling.

## Verification and budgets

`npm run build` verifies production compilation and TypeScript. Review changes to transferred JavaScript and CSS when adding dependencies or shared components. A successful build is not a claim of zero latency.

For UI changes, verify a production build and affected desktop/mobile browser flows. For changes to routing, polling, chart updates or large data views, compare production measurements using the same browser/device, dataset and cache state before and after the change. Track transferred route JS/CSS, LCP, interaction responsiveness and layout shifts; investigate regressions rather than hiding them with longer timeouts. Target LCP ≤ 2.5 seconds, INP ≤ 200 ms, and CLS ≤ 0.1 at the 75th percentile when representative field measurements exist. Local functional browser tests do not establish those field metrics.
