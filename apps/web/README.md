# SPHEREx Explorer web app

React with JavaScript, built with Vite. Node version: see `.nvmrc`.

```bash
npm ci              # install the locked dependencies
npm run dev         # local dev server with hot reload
npm run lint        # ESLint
npm run format:check  # Prettier, check only (npm run format fixes)
npm run build       # production build into dist/
```

The sky map queries `/v1/observations` on the same origin. Route that path
to the configured API when serving the app. The map draws observation
centres from the pages loaded so far. Load more to append the next page
without clearing the current selection. Select a marker or use the result
list to select an observation with the keyboard.
