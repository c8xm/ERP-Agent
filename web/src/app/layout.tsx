import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "ERP-Agent v3 运营中枢看板",
  description: "全渠道 AI 客服 + 多 ERP 审批工作台、打包照发货与知识库审核控制台",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="zh-CN">
      <body className="antialiased min-h-screen">{children}</body>
    </html>
  );
}
