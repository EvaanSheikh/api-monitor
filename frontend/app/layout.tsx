import type { Metadata } from "next";
import "./styles.css";

export const metadata: Metadata = {
  title: "API Monitor",
  description: "Reliable API monitoring and incident response"
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
