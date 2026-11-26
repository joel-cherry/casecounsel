import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = {
  title: "CaseCounsel",
  description: "Legal guidance grounded in Indian court judgments, with citations to the paragraph.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen antialiased">
        <header className="sticky top-0 z-30 border-b border-line bg-surface/95 backdrop-blur">
          <nav className="mx-auto flex h-14 max-w-7xl items-center gap-6 px-4">
            <Link href="/" className="font-semibold tracking-tight">
              Case<span className="text-accent">Counsel</span>
            </Link>
            <Link href="/" className="text-sm text-muted hover:text-ink">
              Ask
            </Link>
            <Link href="/admin" className="text-sm text-muted hover:text-ink">
              Admin
            </Link>
            <span className="ml-auto hidden text-xs text-muted sm:block">General information, not legal advice</span>
          </nav>
        </header>
        {children}
      </body>
    </html>
  );
}
