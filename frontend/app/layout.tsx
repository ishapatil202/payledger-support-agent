import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "PayLedger Support",
  description: "AI support agent for PayLedger, a fictional payroll platform",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
