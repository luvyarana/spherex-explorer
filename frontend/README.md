# SPHEREx Explorer — Frontend

Directory scaffold for the planned React.js web application.

## Technology Stack

| Technology | Purpose |
|---|---|
| React.js | Component-based UI framework |
| JavaScript (ES6+) | Application language (TypeScript is not used) |
| Vite | Development server and production bundler |
| CSS3 | Styling |
| Fetch API | HTTP communication with the FastAPI backend |
| Aladin Lite | Interactive sky visualisation (future evaluation) |

## Directory Structure

```
frontend/
├── public/          Static assets served as-is (for example, a favicon)
├── src/
│   ├── assets/      Images, icons, and other static resources
│   ├── components/  Reusable UI components
│   ├── pages/       Top-level page components
│   ├── services/    Fetch-based API client modules
│   ├── hooks/       Custom React hooks
│   └── styles/      Global and shared CSS files
└── README.md
```

## Status

> **Not scaffolded yet.** The React application will be initialised with Vite in the next development phase. Do not add `node_modules`, `dist`, or generated Vite files to version control.

## Getting Started (future)

```bash
# From the frontend/ directory
npm install
npm run dev
```

## Notes

- Do not use TypeScript in this project.
- Frontend API base URL configuration is planned.
- Vitest and React Testing Library are planned for frontend testing.
