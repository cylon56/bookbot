"""Build and render-check Fava dashboard files for any repo. This package imports nothing of a book repo.

- `bookbot.dashboards.build`: bundle page sources and a kit folder into one `dashboards.tsx`.
- `bookbot.dashboards.render`: load every panel of `dashboards.tsx` files against a read-only Fava and find error texts.
Both need Node and npx (they run a pinned esbuild with `npx --yes`, or the local esbuild that BOOKBOT_ESBUILD names).
"""
