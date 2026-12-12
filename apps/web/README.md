# TenderScout web app

Next.js (App Router, Cache Components) + Tailwind v4. Screens: dashboard,
tender analysis (live over SSE), company profile.

```bash
make up && make seed     # the API and demo data (repo root)
make web                 # http://localhost:3000 ; /styleguide shows every component
make web-test            # Vitest
make web-check           # types, lint, tests, production build
make web-types           # after changing an API model: regenerate src/lib/api-schema.d.ts
make web-docker          # production build in Docker on :3000 (stop `make web` first)
```

- **Typed API.** `openapi.json` is exported from FastAPI and turned into
  `src/lib/api-schema.d.ts`; `openapi-fetch` checks every call against it. A
  pytest (`tests/test_openapi_contract.py`) fails if the file is stale.
- **Server first.** Pages are Server Components that call the API with
  `API_URL` inside `<Suspense>`, so the shell renders instantly and data streams
  in. Only interactive parts (buttons, forms, the SSE stream) are Client
  Components, using `NEXT_PUBLIC_API_URL`.
- **Design tokens** live in `src/app/globals.css` (`bg-paper`, `text-ink`,
  `text-accent`, status tones). Status → colour mapping is in `src/lib/status.ts`;
  money and dates (lakh / crore, always IST) in `src/lib/format.ts`.
