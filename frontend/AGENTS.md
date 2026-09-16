# Frontend design and performance

Apply the [optimized architecture design principle](../docs/design-principles.md) to frontend changes.

- Prefer plain React components, native HTML controls, and local CSS. Extract stateless shared components when useful.
- Do not add UI frameworks, runtime styling libraries, or client providers for styling. Preserve server rendering for static pages and isolated state for live feeds.
- Keep quant logic in core Python packages. Keep charts out of the root layout and primitive components.
- Run the production build and affected browser tests for UI changes. Measure latency claims; do not promise zero latency based on functional tests.
