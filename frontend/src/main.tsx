import React from "react";
import ReactDOM from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Link, NavLink, Route, Routes } from "react-router-dom";
import { BrandMark, Wordmark } from "./components/Brand";
import Home from "./pages/Home";
import NewJob from "./pages/NewJob";
import JobPage from "./pages/JobPage";
import SuitePage from "./pages/Suite";
import "./index.css";

const qc = new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: true } } });

function Shell() {
  const nav = (active: boolean) =>
    `rounded-full px-3.5 py-1.5 text-[15px] font-semibold transition ${active ? "bg-brand-50 text-brand-700" : "text-slate-700 hover:text-brand-700"}`;
  return (
    <div className="min-h-screen bg-canvas">
      <div className="bg-gradient-to-r from-plum-950 via-plum-800 to-brand-600 text-white">
        <div className="mx-auto flex h-9 max-w-7xl items-center justify-center gap-2 px-6 text-[13px]">
          <span className="h-2 w-2 rounded-full bg-sun-400 ring-4 ring-sun-400/25" />
          <span className="font-semibold">AI test automation</span>
          <span className="text-white/40">|</span>
          <span className="text-white/80">Test cases → Maestro flows → runs on your devices → report</span>
        </div>
      </div>
      <header className="sticky top-0 z-30 border-b border-slate-200/80 bg-white/90 backdrop-blur">
        <div className="mx-auto flex h-16 max-w-7xl items-center justify-between gap-6 px-6">
          <Link to="/" className="flex items-center gap-2.5">
            <BrandMark />
            <Wordmark />
          </Link>
          <nav className="flex items-center gap-1">
            <NavLink to="/" end className={({ isActive }) => nav(isActive)}>Jobs</NavLink>
            <NavLink to="/suite" className={({ isActive }) => nav(isActive)}>Test suite</NavLink>
          </nav>
          <Link to="/new" className="btn-primary px-5 py-2.5">+ New job</Link>
        </div>
      </header>
      <main className="mx-auto max-w-7xl px-6 py-8">
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/new" element={<NewJob />} />
          <Route path="/jobs/:id" element={<JobPage />} />
          <Route path="/jobs/:id/:stage" element={<JobPage />} />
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
