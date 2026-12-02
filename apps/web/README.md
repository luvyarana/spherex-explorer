# SPHEREx Explorer web app

React with JavaScript, built with Vite. Node version: see `.nvmrc`.

```bash
npm ci              # install the locked dependencies
npm run dev         # local dev server with hot reload
npm run lint        # ESLint
npm run format:check  # Prettier, check only (npm run format fixes)
npm run build       # production build into dist/
```

Start the Task 30 API with its observation search adapter on
`http://127.0.0.1:8000` alongside `npm run dev`. Vite forwards
`/v1` requests to that local server. In production, serve the app and
route `/v1` to the configured API on the same origin. The map draws observation
centres from the pages loaded so far. Load more to append the next page
without clearing the current selection. Select a marker or use the result
list to select an observation with the keyboard.

Browser verification used a local fixture with two observation pages.
Search displayed the first observation. Keyboard selection opened its
details, Load more appended the second observation and preserved the
selection, and Clear search reset the results and selection.

The browser also passed a local integration check through Vite, the Task 30
observation adapter and PostgreSQL 17. A D2 cone crossing RA 0° returned the
two allowed seeded observations and excluded a third outside the test access
scope. Keyboard selection displayed the selected row's product and capability.

The source explorer reads the spectrum and light curve routes under
`/v1/sources/{source_id}`. A browser fixture check displayed signed flux,
uncertainty, a D2 passband panel and an upper limit. The downloaded light
curve CSV preserved the fixture's signed flux, uncertainty, passband and
upper-limit value. Persisted source measurements require the Task 30 data
service.

The candidate track viewer reads `/v1/tracks/{track_id}`. A browser fixture
check showed provisional motion, signed rates, an alternate position and a
missing detection. A subsequent 404 preserved the previous track. A live
track data service is needed to verify the workflow with persisted candidates.
