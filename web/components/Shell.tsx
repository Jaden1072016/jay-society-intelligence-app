"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { ensureSession } from "@/lib/api";

const TABS = [
  { href: "/", label: "Today", icon: "M12 3v2m0 14v2m9-9h-2M5 12H3m15.4-6.4-1.4 1.4M7 17l-1.4 1.4m0-12.8L7 7m10 10 1.4 1.4M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z" },
  { href: "/research", label: "Research", icon: "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zm9 16-4.3-4.3" },
  { href: "/watchlist", label: "Watchlist", icon: "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12zm10-3a3 3 0 1 0 0 6 3 3 0 0 0 0-6z" },
  { href: "/stats", label: "Stats", icon: "M4 20V10m6 10V4m6 16v-7m4 7H2" },
  { href: "/more", label: "More", icon: "M4 6h16M4 12h16M4 18h16" },
];

export default function Shell({ children, title }: { children: React.ReactNode; title?: string }) {
  const path = usePathname();
  const [ready, setReady] = useState(false);
  useEffect(() => {
    ensureSession().then((ok) => {
      if (!ok) location.href = "/login";
      else setReady(true);
    });
  }, []);
  return (
    <div className="app">
      {title && (
        <header className="top">
          <h1>{title}</h1>
        </header>
      )}
      <main className="content">{ready ? children : <div className="skeleton" />}</main>
      <nav className="tabs" aria-label="Main">
        {TABS.map((t) => {
          const active = t.href === "/" ? path === "/" : path?.startsWith(t.href);
          return (
            <Link key={t.href} href={t.href} className={active ? "tab active" : "tab"} aria-current={active ? "page" : undefined}>
              <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">
                <path d={t.icon} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              <span>{t.label}</span>
            </Link>
          );
        })}
      </nav>
    </div>
  );
}
