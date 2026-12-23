"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  BookOpenCheck,
  Camera,
  CheckCircle2,
  Database,
  LayoutDashboard,
  MessageSquare,
  PackageCheck,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Trash2,
  Upload,
  XCircle,
} from "lucide-react";
import {
  ConnectionConfig,
  DashboardOverview,
  KnowledgeDoc,
  KnowledgeSearchHit,
  LearningBatchReport,
  OpsApprovalItem,
  OrderDetail,
  ReconciliationReport,
  erpApi,
} from "@/lib/api";

type TabKey = "overview" | "approvals" | "shipments" | "knowledge" | "simulator";

const DEFAULT_CFG: ConnectionConfig = {
  baseUrl: process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000",
  tenantId: "default",
  internalApiKey: "",
};

export function OpsConsole() {
  const [tab, setTab] = useState<TabKey>("overview");
  const [cfg, setCfg] = useState<ConnectionConfig>(DEFAULT_CFG);
  const [loading, setLoading] = useState(false);
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  // Domain state
  const [overview, setOverview] = useState<DashboardOverview | null>(null);
  const [reconcileReport, setReconcileReport] = useState<ReconciliationReport | null>(null);
  const [approvals, setApprovals] = useState<OpsApprovalItem[]>([]);
  const [orders, setOrders] = useState<OrderDetail[]>([]);
  const [docs, setDocs] = useState<KnowledgeDoc[]>([]);

  // Approval decision notes per thread
  const [notesByThread, setNotesByThread] = useState<Record<string, string>>({});
  const [decider, setDecider] = useState("ops_admin");

  // Shipment + Packing photo form state
  const [selectedOrderId, setSelectedOrderId] = useState("");
  const [carrier, setCarrier] = useState("SF-Express");
  const [trackingNo, setTrackingNo] = useState("");
  const [packageNo, setPackageNo] = useState(1);
  const [shipQty, setShipQty] = useState(1);
  const [snInput, setSnInput] = useState("");
  const [uploadedPhotos, setUploadedPhotos] = useState<string[]>([]);

  // Knowledge review state
  const [newDocTitle, setNewDocTitle] = useState("");
  const [newDocCategory, setNewDocCategory] = useState("faq");
  const [newDocContent, setNewDocContent] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [searchHits, setSearchHits] = useState<KnowledgeSearchHit[]>([]);
  const [learningReport, setLearningReport] = useState<LearningBatchReport | null>(null);

  // CSAgent simulator state
  const [simPlatform, setSimPlatform] = useState("qq");
  const [simUserId, setSimUserId] = useState("10001234");
  const [simText, setSimText] = useState("请问现货还有多少台？保修政策是什么？");
  const [simReply, setSimReply] = useState<{
    reply_text: string;
    customer_id: string | null;
    tools_called: string[];
  } | null>(null);

  const notify = (kind: "ok" | "err", text: string) => setBanner({ kind, text });

  const refreshAll = useCallback(async () => {
    setLoading(true);
    setBanner(null);
    try {
      const [ov, ap, ord, kd] = await Promise.all([
        erpApi.getOverview(cfg),
        erpApi.listApprovals(cfg),
        erpApi.listOrders(cfg),
        erpApi.listKnowledgeDocs(cfg),
      ]);
      setOverview(ov);
      setApprovals(ap);
      setOrders(ord);
      setDocs(kd);
      if (!selectedOrderId && ord.length > 0) {
        setSelectedOrderId(ord[0].id);
      }
    } catch (err) {
      notify("err", err instanceof Error ? err.message : "连接后端 API 失败");
    } finally {
      setLoading(false);
    }
  }, [cfg, selectedOrderId]);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  const handleReconcile = async () => {
    try {
      const rep = await erpApi.reconcileInventory(cfg);
      setReconcileReport(rep);
      notify(
        rep.is_consistent ? "ok" : "err",
        rep.is_consistent
          ? `双表对账一致：已核验 ${rep.checked_pairs} 组仓/SKU 余额与不可变流水`
          : `发现 ${rep.discrepancies.length} 处库存偏差，请立即核查`
      );
    } catch (err) {
      notify("err", err instanceof Error ? err.message : "对账失败");
    }
  };

  const handleApprovalDecision = async (threadId: string, approved: boolean) => {
    try {
      const res = await erpApi.resumeApproval(cfg, threadId, {
        approved,
        decided_by: decider || "ops_admin",
        note: notesByThread[threadId] || undefined,
      });
      notify("ok", `审批单 ${threadId} 已${res.status === "executed" ? "批准并执行" : "驳回"}`);
      await refreshAll();
    } catch (err) {
      notify("err", err instanceof Error ? err.message : "审批操作失败");
    }
  };

  const handlePhotoUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const res = await erpApi.uploadPackingPhoto(cfg, file, selectedOrderId.slice(0, 8));
      setUploadedPhotos((prev) => [...prev, res.url]);
      notify("ok", `打包照已上传：${res.filename} (${Math.round(res.size_bytes / 1024)} KB)`);
    } catch (err) {
      notify("err", err instanceof Error ? err.message : "图片上传失败");
    }
  };

  const handleCreateShipment = async (e: React.FormEvent) => {
    e.preventDefault();
    const order = orders.find((o) => o.id === selectedOrderId);
    if (!order || order.items.length === 0) {
      notify("err", "请选择包含商品明细的已付款订单");
      return;
    }
    const targetItem = order.items.find((i) => i.remaining_qty > 0) || order.items[0];
    const serials = snInput
      .split(/[\n,，\s]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    try {
      const shp = await erpApi.createShipment(cfg, order.id, {
        carrier,
        tracking_number: trackingNo,
        package_no: packageNo,
        packing_photo_urls: uploadedPhotos,
        items: [{ order_item_id: targetItem.id, quantity: shipQty, serial_numbers: serials }],
      });
      notify("ok", `拆包发货成功：${shp.shipment_no} (${shp.carrier} ${shp.tracking_number})`);
      setTrackingNo("");
      setSnInput("");
      setUploadedPhotos([]);
      setPackageNo((n) => n + 1);
      await refreshAll();
    } catch (err) {
      notify("err", err instanceof Error ? err.message : "发货失败");
    }
  };

  const handleCreateDoc = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newDocTitle.trim() || !newDocContent.trim()) return;
    try {
      await erpApi.createKnowledgeDoc(cfg, {
        title: newDocTitle.trim(),
        content: newDocContent.trim(),
        category: newDocCategory,
      });
      setNewDocTitle("");
      setNewDocContent("");
      notify("ok", "静态知识已脱敏并写入 RAG 向量库");
      await refreshAll();
    } catch (err) {
      notify("err", err instanceof Error ? err.message : "新增知识失败");
    }
  };

  const handleToggleDoc = async (doc: KnowledgeDoc) => {
    try {
      await erpApi.updateKnowledgeDoc(cfg, doc.id, { is_active: !doc.is_active });
      notify("ok", `知识条目「${doc.title}」已${doc.is_active ? "下线停用" : "审核启用"}`);
      await refreshAll();
    } catch (err) {
      notify("err", err instanceof Error ? err.message : "状态更新失败");
    }
  };

  const handleDeleteDoc = async (docId: string) => {
    try {
      await erpApi.deleteKnowledgeDoc(cfg, docId);
      notify("ok", "知识条目已删除");
      await refreshAll();
    } catch (err) {
      notify("err", err instanceof Error ? err.message : "删除失败");
    }
  };

  const handleRunLearning = async () => {
    try {
      const rep = await erpApi.runLearningBatch(cfg);
      setLearningReport(rep);
      notify(
        "ok",
        `自学习完成：扫描 ${rep.scanned_turns} 条对话，沉淀 ${rep.learned_docs} 条静态 FAQ，拦截 ${rep.skipped_dynamic} 条动态数据，脱敏 ${rep.redactions_applied} 处 PII`
      );
      await refreshAll();
    } catch (err) {
      notify("err", err instanceof Error ? err.message : "离线学习执行失败");
    }
  };

  const handleSearchKnowledge = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!searchQuery.trim()) return;
    try {
      const hits = await erpApi.searchKnowledge(cfg, searchQuery.trim());
      setSearchHits(hits);
    } catch (err) {
      notify("err", err instanceof Error ? err.message : "检索失败");
    }
  };

  const handleSimulateCS = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const res = await erpApi.csChat(cfg, {
        platform: simPlatform,
        external_user_id: simUserId,
        text: simText,
      });
      setSimReply(res);
    } catch (err) {
      notify("err", err instanceof Error ? err.message : "CSAgent 调用失败");
    }
  };

  const navItems: Array<{ key: TabKey; label: string; icon: React.ReactNode; badge?: number }> = [
    { key: "overview", label: "运营总览", icon: <LayoutDashboard className="w-4 h-4" /> },
    {
      key: "approvals",
      label: "L2 审批工作台",
      icon: <ShieldAlert className="w-4 h-4" />,
      badge: overview?.pending_approvals_count || 0,
    },
    { key: "shipments", label: "拆包发货与打包照", icon: <Camera className="w-4 h-4" /> },
    { key: "knowledge", label: "知识库审核与自学习", icon: <BookOpenCheck className="w-4 h-4" /> },
    { key: "simulator", label: "全渠道客服沙盒", icon: <MessageSquare className="w-4 h-4" /> },
  ];

  return (
    <div className="min-h-screen flex flex-col bg-slate-50 text-slate-900">
      {/* Top Bar */}
      <header className="bg-white border-b border-slate-200 px-6 py-3 flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="h-9 w-9 rounded-lg bg-slate-900 text-white flex items-center justify-center font-mono text-sm font-semibold">
            v3
          </div>
          <div>
            <h1 className="text-base font-semibold tracking-tight text-slate-900">
              ERP-Agent 商业中枢控制台
            </h1>
            <p className="text-xs text-slate-500">
              双端可插拔六边形架构 · 多租户实时库存 · LangGraph 人工审批 · 动静分离 RAG
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <input
            aria-label="API Base URL"
            value={cfg.baseUrl}
            onChange={(e) => setCfg({ ...cfg, baseUrl: e.target.value })}
            className="px-2.5 py-1.5 border border-slate-300 rounded-md bg-slate-50 font-mono w-48"
            placeholder="http://localhost:8000"
          />
          <input
            aria-label="Tenant ID"
            value={cfg.tenantId}
            onChange={(e) => setCfg({ ...cfg, tenantId: e.target.value })}
            className="px-2.5 py-1.5 border border-slate-300 rounded-md bg-slate-50 font-mono w-28"
            placeholder="tenant_id"
          />
          <input
            aria-label="Internal API Key"
            type="password"
            value={cfg.internalApiKey}
            onChange={(e) => setCfg({ ...cfg, internalApiKey: e.target.value })}
            className="px-2.5 py-1.5 border border-slate-300 rounded-md bg-slate-50 font-mono w-40"
            placeholder="X-Internal-API-Key"
          />
          <button
            onClick={() => void refreshAll()}
            disabled={loading}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-slate-900 text-white font-medium hover:bg-slate-800 disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
            刷新
          </button>
        </div>
      </header>

      {/* Main Shell */}
      <div className="flex-1 flex flex-col md:flex-row max-w-7xl w-full mx-auto px-4 py-6 gap-6">
        {/* Sidebar Navigation */}
        <aside className="md:w-60 shrink-0">
          <nav className="bg-white border border-slate-200 rounded-xl p-2 space-y-1">
            <a href="/customer-service" className="block px-3 py-3 font-semibold text-sm text-teal-800 hover:bg-teal-50 rounded-lg">KTR 客服工作台 ↗</a>
            {navItems.map((item) => {
              const active = tab === item.key;
              return (
                <button
                  key={item.key}
                  onClick={() => setTab(item.key)}
                  className={`w-full flex items-center justify-between px-3 py-2.5 rounded-lg text-sm font-medium transition-colors ${
                    active
                      ? "bg-slate-900 text-white"
                      : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                  }`}
                >
                  <span className="flex items-center gap-2.5">
                    {item.icon}
                    {item.label}
                  </span>
                  {item.badge ? (
                    <span
                      className={`px-1.5 py-0.5 text-xs rounded-full font-mono ${
                        active ? "bg-amber-400 text-slate-950" : "bg-amber-100 text-amber-800"
                      }`}
                    >
                      {item.badge}
                    </span>
                  ) : null}
                </button>
              );
            })}
          </nav>
        </aside>

        {/* Content Pane */}
        <main className="flex-1 space-y-5 min-w-0">
          {banner && (
            <div
              className={`px-4 py-3 rounded-lg border text-sm flex items-center justify-between ${
                banner.kind === "ok"
                  ? "bg-emerald-50 border-emerald-200 text-emerald-900"
                  : "bg-rose-50 border-rose-200 text-rose-900"
              }`}
            >
              <span>{banner.text}</span>
              <button
                onClick={() => setBanner(null)}
                className="text-xs underline opacity-75 hover:opacity-100"
              >
                关闭
              </button>
            </div>
          )}

          {/* TAB 1: OVERVIEW */}
          {tab === "overview" && (
            <section className="space-y-5">
              <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
                <MetricCard
                  label="可用现货总量"
                  value={overview?.total_available_qty ?? 0}
                  sub={`在库 ${overview?.total_on_hand_qty ?? 0} · 预占 ${overview?.total_reserved_qty ?? 0}`}
                />
                <MetricCard
                  label="待审批 L2 操作"
                  value={overview?.pending_approvals_count ?? 0}
                  sub="LangGraph interrupt 暂停中"
                  accent={(overview?.pending_approvals_count ?? 0) > 0}
                />
                <MetricCard
                  label="有效 SKU / 客户"
                  value={`${overview?.active_skus_count ?? 0} / ${overview?.customers_count ?? 0}`}
                  sub={`仓库数 ${overview?.warehouses_count ?? 0}`}
                />
                <MetricCard
                  label="静态知识库 / 待学习对话"
                  value={`${overview?.active_knowledge_docs_count ?? 0} / ${overview?.unlearned_turns_count ?? 0}`}
                  sub="已自动脱敏且动静分离"
                />
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                <div className="bg-white border border-slate-200 rounded-xl p-5 space-y-3">
                  <div className="flex items-center justify-between">
                    <h2 className="text-sm font-semibold flex items-center gap-2">
                      <Database className="w-4 h-4 text-slate-500" />
                      可插拔 ERP 连接器 & 全渠道通道
                    </h2>
                    <button
                      onClick={() => void handleReconcile()}
                      className="text-xs px-3 py-1.5 rounded-md border border-slate-300 hover:bg-slate-50 font-medium"
                    >
                      立即执行双表库存对账
                    </button>
                  </div>
                  <div className="space-y-2 text-xs">
                    <p className="text-slate-500 font-medium">已注册 ERP 适配器</p>
                    <div className="flex flex-wrap gap-2">
                      {(overview?.erp_providers || []).map((p) => (
                        <span
                          key={p.provider_key}
                          className="px-2.5 py-1 rounded-md bg-slate-100 border border-slate-200 font-mono"
                        >
                          {p.provider_key} · {p.display_name}
                        </span>
                      ))}
                    </div>
                    <p className="text-slate-500 font-medium pt-2">已注册 IM 通道适配器</p>
                    <div className="flex flex-wrap gap-2">
                      {(overview?.channel_adapters || []).map((ch) => (
                        <span
                          key={ch}
                          className="px-2.5 py-1 rounded-md bg-emerald-50 border border-emerald-200 text-emerald-800 font-mono"
                        >
                          {ch}
                        </span>
                      ))}
                    </div>
                  </div>
                  {reconcileReport && (
                    <div className="mt-3 p-3 rounded-lg bg-slate-50 border border-slate-200 text-xs font-mono">
                      对账状态：{reconcileReport.is_consistent ? "CONSISTENT (100%)" : "DRIFT DETECTED"} ·
                      核验对数：{reconcileReport.checked_pairs}
                    </div>
                  )}
                </div>

                <div className="bg-white border border-slate-200 rounded-xl p-5 space-y-3">
                  <h2 className="text-sm font-semibold flex items-center gap-2">
                    <PackageCheck className="w-4 h-4 text-slate-500" />
                    订单状态机分布
                  </h2>
                  <div className="grid grid-cols-2 gap-2 text-xs">
                    {Object.entries(overview?.orders_by_status || {}).length === 0 ? (
                      <p className="text-slate-400 col-span-2">当前租户暂无订单记录。</p>
                    ) : (
                      Object.entries(overview?.orders_by_status || {}).map(([st, cnt]) => (
                        <div
                          key={st}
                          className="flex items-center justify-between px-3 py-2 rounded-lg bg-slate-50 border border-slate-200"
                        >
                          <span className="font-mono text-slate-600">{st}</span>
                          <span className="font-mono font-semibold text-slate-900">{cnt}</span>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              </div>
            </section>
          )}

          {/* TAB 2: OPS APPROVAL WORKBENCH */}
          {tab === "approvals" && (
            <section className="space-y-4">
              <div className="bg-white border border-slate-200 rounded-xl p-5 flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-sm font-semibold">OpsAgent L2 人工审批工作台</h2>
                  <p className="text-xs text-slate-500">
                    所有高危写操作（入库 / 拆包发货）均通过 LangGraph interrupt() 暂停等待人工决策
                  </p>
                </div>
                <div className="flex items-center gap-2 text-xs">
                  <span className="text-slate-500">审批人标识：</span>
                  <input
                    value={decider}
                    onChange={(e) => setDecider(e.target.value)}
                    className="px-2.5 py-1.5 border border-slate-300 rounded-md font-mono w-32"
                  />
                </div>
              </div>

              {approvals.length === 0 ? (
                <div className="bg-white border border-slate-200 rounded-xl p-8 text-center text-sm text-slate-500">
                  暂无 L2 审批单。通过 <code className="font-mono">POST /api/v1/agents/ops/actions</code>{" "}
                  提交入库或发货操作后将自动出现在此队列。
                </div>
              ) : (
                <div className="space-y-3">
                  {approvals.map((ap) => (
                    <div
                      key={ap.id}
                      className="bg-white border border-slate-200 rounded-xl p-4 space-y-3"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-xs px-2 py-0.5 rounded bg-slate-100 border border-slate-200">
                            {ap.thread_id}
                          </span>
                          <span className="font-mono text-xs font-semibold text-slate-800">
                            {ap.tool_name}
                          </span>
                        </div>
                        <StatusPill status={ap.status} />
                      </div>
                      <p className="text-xs text-slate-600 font-mono break-all bg-slate-50 p-2.5 rounded border border-slate-100">
                        {ap.summary}
                      </p>
                      {ap.status === "pending" ? (
                        <div className="flex flex-wrap items-center gap-2">
                          <input
                            value={notesByThread[ap.thread_id] || ""}
                            onChange={(e) =>
                              setNotesByThread({ ...notesByThread, [ap.thread_id]: e.target.value })
                            }
                            placeholder="填写审批备注（如 PO 单号核验通过）"
                            className="flex-1 min-w-[200px] px-3 py-1.5 text-xs border border-slate-300 rounded-md"
                          />
                          <button
                            onClick={() => void handleApprovalDecision(ap.thread_id, true)}
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-emerald-600 text-white text-xs font-medium hover:bg-emerald-700"
                          >
                            <CheckCircle2 className="w-3.5 h-3.5" />
                            批准并恢复执行
                          </button>
                          <button
                            onClick={() => void handleApprovalDecision(ap.thread_id, false)}
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-rose-600 text-white text-xs font-medium hover:bg-rose-700"
                          >
                            <XCircle className="w-3.5 h-3.5" />
                            驳回
                          </button>
                        </div>
                      ) : (
                        <div className="text-xs text-slate-500">
                          决策人：<span className="font-mono">{ap.decided_by || "-"}</span> · 备注：
                          {ap.decision_note || "无"}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </section>
          )}

          {/* TAB 3: SPLIT SHIPMENTS & PACKING PHOTO UPLOAD */}
          {tab === "shipments" && (
            <section className="grid grid-cols-1 lg:grid-cols-2 gap-5">
              <form
                onSubmit={(e) => void handleCreateShipment(e)}
                className="bg-white border border-slate-200 rounded-xl p-5 space-y-4"
              >
                <h2 className="text-sm font-semibold">拆包级细致发货 + 打包照上传</h2>

                <div className="space-y-1">
                  <label className="text-xs font-medium text-slate-600">选择订单</label>
                  <select
                    value={selectedOrderId}
                    onChange={(e) => setSelectedOrderId(e.target.value)}
                    className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md bg-white font-mono"
                  >
                    <option value="">-- 请选择订单 --</option>
                    {orders.map((o) => (
                      <option key={o.id} value={o.id}>
                        {o.order_no} [{o.status}] · ¥{o.total_amount}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1">
                    <label className="text-xs font-medium text-slate-600">承运商</label>
                    <input
                      value={carrier}
                      onChange={(e) => setCarrier(e.target.value)}
                      required
                      className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-xs font-medium text-slate-600">运单号</label>
                    <input
                      value={trackingNo}
                      onChange={(e) => setTrackingNo(e.target.value)}
                      required
                      placeholder="SF1000888999"
                      className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md font-mono"
                    />
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1">
                    <label className="text-xs font-medium text-slate-600">包裹序号</label>
                    <input
                      type="number"
                      min={1}
                      value={packageNo}
                      onChange={(e) => setPackageNo(Number(e.target.value))}
                      className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md font-mono"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-xs font-medium text-slate-600">本包发货数量</label>
                    <input
                      type="number"
                      min={1}
                      value={shipQty}
                      onChange={(e) => setShipQty(Number(e.target.value))}
                      className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md font-mono"
                    />
                  </div>
                </div>

                <div className="space-y-1">
                  <label className="text-xs font-medium text-slate-600">
                    机身 SN 序列号（可选，多个用逗号或换行分隔，填写时需与发货数量一致）
                  </label>
                  <textarea
                    rows={2}
                    value={snInput}
                    onChange={(e) => setSnInput(e.target.value)}
                    placeholder="SN-R2-001, SN-R2-002"
                    className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md font-mono"
                  />
                </div>

                <div className="space-y-2">
                  <label className="text-xs font-medium text-slate-600 block">
                    仓库打包照片（JPEG / PNG / WebP，最大 10MB）
                  </label>
                  <label className="flex items-center justify-center gap-2 px-4 py-3 border border-dashed border-slate-300 rounded-lg text-xs text-slate-600 cursor-pointer hover:bg-slate-50">
                    <Upload className="w-4 h-4" />
                    点击选择打包照片上传
                    <input
                      type="file"
                      accept="image/jpeg,image/png,image/webp"
                      onChange={(e) => void handlePhotoUpload(e)}
                      className="hidden"
                    />
                  </label>
                  {uploadedPhotos.length > 0 && (
                    <div className="flex flex-wrap gap-2 pt-1">
                      {uploadedPhotos.map((u) => (
                        <span
                          key={u}
                          className="text-[11px] font-mono px-2 py-1 rounded bg-slate-100 border border-slate-200"
                        >
                          {u}
                        </span>
                      ))}
                    </div>
                  )}
                </div>

                <button
                  type="submit"
                  className="w-full py-2 rounded-md bg-slate-900 text-white text-xs font-medium hover:bg-slate-800"
                >
                  确认拆包发货并扣减预占库存
                </button>
              </form>

              <div className="bg-white border border-slate-200 rounded-xl p-5 space-y-3">
                <h2 className="text-sm font-semibold">最近订单与已发包裹</h2>
                {orders.length === 0 ? (
                  <p className="text-xs text-slate-400">暂无订单。</p>
                ) : (
                  <div className="space-y-3 max-h-[520px] overflow-y-auto pr-1">
                    {orders.map((o) => (
                      <div
                        key={o.id}
                        className="p-3 rounded-lg border border-slate-200 bg-slate-50 space-y-2 text-xs"
                      >
                        <div className="flex items-center justify-between">
                          <span className="font-mono font-semibold">{o.order_no}</span>
                          <StatusPill status={o.status} />
                        </div>
                        <div className="text-slate-600">
                          渠道：{o.channel_platform} · 总金额：¥{o.total_amount}
                        </div>
                        {o.shipments.map((s) => (
                          <div
                            key={s.id}
                            className="pl-2.5 border-l-2 border-slate-300 text-[11px] font-mono text-slate-700"
                          >
                            包裹#{s.package_no} {s.carrier} {s.tracking_number} · 打包照{" "}
                            {s.packing_photo_urls.length} 张
                          </div>
                        ))}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>
          )}

          {/* TAB 4: KNOWLEDGE REVIEW & SELF-LEARNING */}
          {tab === "knowledge" && (
            <section className="space-y-5">
              <div className="bg-white border border-slate-200 rounded-xl p-5 flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-sm font-semibold">静态知识库审核 & 离线自学习流水线</h2>
                  <p className="text-xs text-slate-500">
                    自动脱敏手机号/地址/单号，严格剔除动态库存报价，仅沉淀可复用静态 FAQ
                  </p>
                </div>
                <button
                  onClick={() => void handleRunLearning()}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-md bg-slate-900 text-white text-xs font-medium hover:bg-slate-800"
                >
                  <Sparkles className="w-3.5 h-3.5" />
                  立即运行离线自学习批次
                </button>
              </div>

              {learningReport && (
                <div className="bg-emerald-50 border border-emerald-200 rounded-xl p-4 text-xs font-mono text-emerald-900">
                  扫描对话：{learningReport.scanned_turns} · 新增静态知识：
                  {learningReport.learned_docs} · 拦截动态数据：{learningReport.skipped_dynamic} ·
                  脱敏 PII：{learningReport.redactions_applied} 处
                </div>
              )}

              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                <form
                  onSubmit={(e) => void handleCreateDoc(e)}
                  className="bg-white border border-slate-200 rounded-xl p-4 space-y-3"
                >
                  <h3 className="text-xs font-semibold text-slate-700">手动录入静态知识</h3>
                  <div className="flex gap-2">
                    <input
                      value={newDocTitle}
                      onChange={(e) => setNewDocTitle(e.target.value)}
                      placeholder="知识标题（如 质保政策 / 固件刷机指南）"
                      className="flex-1 px-3 py-1.5 text-xs border border-slate-300 rounded-md"
                    />
                    <select
                      value={newDocCategory}
                      onChange={(e) => setNewDocCategory(e.target.value)}
                      className="px-2.5 py-1.5 text-xs border border-slate-300 rounded-md bg-white"
                    >
                      <option value="faq">faq</option>
                      <option value="policy">policy</option>
                      <option value="product_spec">product_spec</option>
                      <option value="troubleshooting">troubleshooting</option>
                    </select>
                  </div>
                  <textarea
                    rows={3}
                    value={newDocContent}
                    onChange={(e) => setNewDocContent(e.target.value)}
                    placeholder="输入正文（入库前会自动执行 PII 脱敏与向量化）"
                    className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md"
                  />
                  <button
                    type="submit"
                    className="px-3 py-1.5 rounded-md bg-slate-900 text-white text-xs font-medium hover:bg-slate-800"
                  >
                    脱敏并写入知识库
                  </button>
                </form>

                <form
                  onSubmit={(e) => void handleSearchKnowledge(e)}
                  className="bg-white border border-slate-200 rounded-xl p-4 space-y-3"
                >
                  <h3 className="text-xs font-semibold text-slate-700">RAG 语义召回测试</h3>
                  <div className="flex gap-2">
                    <input
                      value={searchQuery}
                      onChange={(e) => setSearchQuery(e.target.value)}
                      placeholder="输入客户常见问题测试召回效果..."
                      className="flex-1 px-3 py-1.5 text-xs border border-slate-300 rounded-md"
                    />
                    <button
                      type="submit"
                      className="px-3 py-1.5 rounded-md border border-slate-300 text-xs font-medium hover:bg-slate-50"
                    >
                      检索
                    </button>
                  </div>
                  <div className="space-y-2 max-h-36 overflow-y-auto">
                    {searchHits.map((h) => (
                      <div
                        key={h.id}
                        className="p-2 rounded bg-slate-50 border border-slate-200 text-xs"
                      >
                        <div className="flex justify-between font-medium">
                          <span>{h.title}</span>
                          <span className="font-mono text-slate-500">score {h.score}</span>
                        </div>
                        <p className="text-slate-600 mt-1 line-clamp-2">{h.content}</p>
                      </div>
                    ))}
                  </div>
                </form>
              </div>

              <div className="bg-white border border-slate-200 rounded-xl divide-y divide-slate-200">
                {docs.length === 0 ? (
                  <p className="p-6 text-center text-xs text-slate-400">暂无知识条目。</p>
                ) : (
                  docs.map((d) => (
                    <div key={d.id} className="p-4 flex flex-wrap items-start justify-between gap-3">
                      <div className="space-y-1 flex-1 min-w-[240px]">
                        <div className="flex items-center gap-2">
                          <span className="text-sm font-medium text-slate-900">{d.title}</span>
                          <span className="text-[11px] font-mono px-1.5 py-0.5 rounded bg-slate-100 text-slate-600">
                            {d.category}
                          </span>
                          <span className="text-[11px] font-mono px-1.5 py-0.5 rounded bg-indigo-50 text-indigo-700">
                            {d.source_type}
                          </span>
                        </div>
                        <p className="text-xs text-slate-600 whitespace-pre-wrap">{d.content}</p>
                      </div>
                      <div className="flex items-center gap-2">
                        <button
                          onClick={() => void handleToggleDoc(d)}
                          className={`px-2.5 py-1 rounded text-xs font-medium border ${
                            d.is_active
                              ? "bg-emerald-50 border-emerald-200 text-emerald-800"
                              : "bg-slate-100 border-slate-300 text-slate-600"
                          }`}
                        >
                          {d.is_active ? "已启用" : "已停用"}
                        </button>
                        <button
                          onClick={() => void handleDeleteDoc(d.id)}
                          aria-label="删除知识条目"
                          className="p-1.5 rounded border border-slate-200 text-slate-500 hover:text-rose-600 hover:border-rose-200"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </div>
                  ))
                )}
              </div>
            </section>
          )}

          {/* TAB 5: CSAGENT SIMULATOR */}
          {tab === "simulator" && (
            <section className="bg-white border border-slate-200 rounded-xl p-5 space-y-4">
              <div>
                <h2 className="text-sm font-semibold">全渠道 CSAgent 对话沙盒（L0/L1 安全隔离）</h2>
                <p className="text-xs text-slate-500">
                  验证 QQ / 企微客户跨平台身份识别、实时库存与协议价报价、及结构性零成本价泄露
                </p>
              </div>
              <form onSubmit={(e) => void handleSimulateCS(e)} className="space-y-3">
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                  <select
                    value={simPlatform}
                    onChange={(e) => setSimPlatform(e.target.value)}
                    className="px-3 py-2 text-xs border border-slate-300 rounded-md bg-white"
                  >
                    <option value="qq">QQ (LangBot/NapCat)</option>
                    <option value="wecom">企业微信 (WeCom)</option>
                    <option value="feishu">飞书 (Feishu)</option>
                  </select>
                  <input
                    value={simUserId}
                    onChange={(e) => setSimUserId(e.target.value)}
                    placeholder="外部用户 ID（如 QQ 号）"
                    className="sm:col-span-2 px-3 py-2 text-xs border border-slate-300 rounded-md font-mono"
                  />
                </div>
                <textarea
                  rows={3}
                  value={simText}
                  onChange={(e) => setSimText(e.target.value)}
                  className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md"
                />
                <button
                  type="submit"
                  className="px-4 py-2 rounded-md bg-slate-900 text-white text-xs font-medium hover:bg-slate-800"
                >
                  发送测试消息
                </button>
              </form>

              {simReply && (
                <div className="p-4 rounded-lg bg-slate-50 border border-slate-200 space-y-2 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-slate-700">AI 客服回复：</span>
                    {simReply.customer_id && (
                      <span className="font-mono px-2 py-0.5 rounded bg-emerald-50 text-emerald-800 border border-emerald-200">
                        已识别客户 {simReply.customer_id.slice(0, 8)}
                      </span>
                    )}
                  </div>
                  <p className="whitespace-pre-wrap text-slate-900 leading-relaxed">
                    {simReply.reply_text}
                  </p>
                  <div className="pt-2 border-t border-slate-200 flex flex-wrap gap-1.5">
                    <span className="text-slate-500">MCP 调用链：</span>
                    {simReply.tools_called.map((t, i) => (
                      <span
                        key={`${t}-${i}`}
                        className="font-mono px-1.5 py-0.5 rounded bg-white border border-slate-200 text-slate-600"
                      >
                        {t}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </section>
          )}
        </main>
      </div>
    </div>
  );
}

function MetricCard({
  label,
  value,
  sub,
  accent = false,
}: {
  label: string;
  value: string | number;
  sub: string;
  accent?: boolean;
}) {
  return (
    <div
      className={`rounded-xl border p-4 ${
        accent ? "bg-amber-50 border-amber-200" : "bg-white border-slate-200"
      }`}
    >
      <p className="text-xs text-slate-500 font-medium">{label}</p>
      <p className="text-2xl font-semibold font-mono tracking-tight text-slate-900 mt-1">{value}</p>
      <p className="text-[11px] text-slate-500 mt-1">{sub}</p>
    </div>
  );
}

function StatusPill({ status }: { status: string }) {
  const styles: Record<string, string> = {
    pending: "bg-amber-50 text-amber-800 border-amber-200",
    executed: "bg-emerald-50 text-emerald-800 border-emerald-200",
    rejected: "bg-rose-50 text-rose-800 border-rose-200",
    paid: "bg-blue-50 text-blue-800 border-blue-200",
    partially_shipped: "bg-indigo-50 text-indigo-800 border-indigo-200",
    shipped: "bg-emerald-50 text-emerald-800 border-emerald-200",
    cancelled: "bg-slate-100 text-slate-600 border-slate-200",
  };
  return (
    <span
      className={`text-[11px] font-mono px-2 py-0.5 rounded-full border ${
        styles[status] || "bg-slate-100 text-slate-700 border-slate-200"
      }`}
    >
      {status}
    </span>
  );
}
