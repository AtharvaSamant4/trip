import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Trip Memories — Find your way back",
  description: "A private place for eight friends and one unforgettable trip.",
  robots: { index: false, follow: false },
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
