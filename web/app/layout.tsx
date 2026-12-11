import type { Metadata, Viewport } from "next";
import "./globals.css";
import SW from "@/components/SW";

export const metadata: Metadata = {
  title: "Jay Society Intelligence",
  description: "Private content intelligence for @thejaysociety",
  manifest: "/manifest.webmanifest",
  appleWebApp: { capable: true, title: "JSI", statusBarStyle: "black-translucent" },
  icons: { icon: "/icon-192.png", apple: "/apple-touch-icon.png" },
  robots: { index: false, follow: false },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: "#0e0e10",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        {children}
        <SW />
      </body>
    </html>
  );
}
