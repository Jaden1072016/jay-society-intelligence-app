"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { ensureSession } from "@/lib/api";

// mobile: 5 bottom tabs; desktop: every section in a side rail
const NAV = [
  { href: "/", label: "Today", mobile: true, icon: "M12 3v2m0 14v2m9-9h-2M5 12H3m15.4-6.4-1.4 1.4M7 17l-1.4 1.4m0-12.8L7 7m10 10 1.4 1.4M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z" },
  { href: "/research", label: "Research", mobile: true, icon: "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zm9 16-4.3-4.3" },
  { href: "/watchlist", label: "Watchlist", mobile: false, icon: "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12zm10-3a3 3 0 1 0 0 6 3 3 0 0 0 0-6z" },
  { href: "/studio", label: "Studio", mobile: true, icon: "M4 5h11a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1zm12 5 5-3v10l-5-3" },
  { href: "/stats", label: "Stats", mobile: true, icon: "M4 20V10m6 10V4m6 16v-7m4 7H2" },
  { href: "/lab", label: "Lab", mobile: false, icon: "M9 3h6M10 3v6l-5 9a2 2 0 0 0 1.7 3h10.6a2 2 0 0 0 1.7-3l-5-9V3" },
  { href: "/ai", label: "AI", mobile: false, icon: "M12 2l2.4 5.6L20 10l-5.6 2.4L12 18l-2.4-5.6L4 10l5.6-2.4z" },
  { href: "/more", label: "More", mobile: true, icon: "M4 6h16M4 12h16M4 18h16" },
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
  const isActive = (href: string) => (href === "/" ? path === "/" : !!path?.startsWith(href));
  const icon = (d: string) => (
    <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">
      <path d={d} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
  return (
    <div className="app">
      <nav className="rail" aria-label="Sections">
        <div className="rail-brand"><span className="logo sm">JS</span> Jay Society</div>
        {NAV.map((t) => (
          <Link key={t.href} href={t.href} className={isActive(t.href) ? "rail-item active" : "rail-item"} aria-current={isActive(t.href) ? "page" : undefined}>
            {icon(t.icon)}
            <span>{t.label}</span>
          </Link>
        ))}
      </nav>
      {title && (
        <header className="top">
          <h1>{title}</h1>
        </header>
      )}
      <main className="content">{ready ? children : <div className="skeleton" />}</main>
      <nav className="tabs" aria-label="Main">
        {NAV.filter((t) => t.mobile).map((t) => {
          const active = isActive(t.href) || (t.href === "/research" && isActive("/watchlist")) || (t.href === "/stats" && isActive("/lab")) || (t.href === "/more" && isActive("/ai"));
          return (
            <Link key={t.href} href={t.href} className={active ? "tab active" : "tab"} aria-current={active ? "page" : undefined}>
              {icon(t.icon)}
              <span>{t.label}</span>
            </Link>
          );
        })}
      </nav>
    </div>
  );
}
