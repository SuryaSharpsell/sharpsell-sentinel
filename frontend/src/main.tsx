import React from "react";
import ReactDOM from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Link, Route, Routes } from "react-router-dom";
import Home from "./pages/Home";
import NewJob from "./pages/NewJob";
import JobPage from "./pages/JobPage";
import SuitePage from "./pages/Suite";
import "./index.css";

const qc = new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: true } } });

function Shell() {
  return (
    <div className="min-h-screen">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex h-14 max-w-7xl items-center justify-between px-6">
          <Link to="/" className="flex items-center gap-2 font-semibold">
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-indigo-600 text-white">
              <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="2.5">
                <path d="M5 10.5l3.2 3.2L15 7" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </span>
            Test Pilot
            <span className="text-sm font-normal text-slate-400">Sharpsell</span>
          </Link>
          <nav className="flex items-center gap-5 text-sm">
            <Link to="/" className="text-slate-600 hover:text-indigo-600">Jobs</Link>
            <Link to="/suite" className="text-slate-600 hover:text-indigo-600">Test suite</Link>
            <span className="text-xs text-slate-400">v0.4 · M1–M5</span>
          </nav>
        </div>
      </header>
      <main className="mx-auto max-w-7xl px-6 py-8">
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/new" element={<NewJob />} />
          <Route path="/jobs/:id" element={<JobPage />} />
          <Route path="/suite" element={<SuitePage />} />
        </Routes>
      </main>
    </div>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={qc}>
      <BrowserRouter>
        <Shell />
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>,
);
