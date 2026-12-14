export interface ConnectionConfig {
  baseUrl: string;
  tenantId: string;
  internalApiKey: string;
}

export interface ERPProviderInfo {
  provider_key: string;
  display_name: string;
  supports_write: boolean;
  supports_split_shipments: boolean;
  supports_reconciliation: boolean;
}

export interface DashboardOverview {
  tenant_id: string;
  warehouses_count: number;
  active_skus_count: number;
  customers_count: number;
  total_on_hand_qty: number;
  total_reserved_qty: number;
  total_available_qty: number;
  pending_approvals_count: number;
  orders_by_status: Record<string, number>;
  unlearned_turns_count: number;
  active_knowledge_docs_count: number;
  erp_providers: ERPProviderInfo[];
  channel_adapters: string[];
}

export interface OpsApprovalItem {
  id: string;
  thread_id: string;
  tool_name: string;
  summary: string;
  status: string;
  requested_by: string;
  decided_by: string | null;
  decision_note: string | null;
  result_json: Record<string, unknown> | null;
}

export interface OrderItem {
  id: string;
  sku_id: string;
  sku_code: string;
  sku_name: string;
  warehouse_id: string;
  ordered_qty: number;
  shipped_qty: number;
  remaining_qty: number;
  unit_price: string;
  price_source: string;
  line_total: string;
}

export interface ShipmentDetail {
  id: string;
  shipment_no: string;
  carrier: string;
  tracking_number: string;
  package_no: number;
  packing_photo_urls: string[];
  shipped_at: string;
}

export interface OrderDetail {
  id: string;
  order_no: string;
  customer_id: string;
  status: string;
  channel_platform: string;
  currency: string;
  total_amount: string;
  items: OrderItem[];
  shipments: ShipmentDetail[];
  created_at: string;
}

export interface KnowledgeDoc {
  id: string;
  tenant_id: string;
  title: string;
  content: string;
  category: string;
  source_type: string;
  source_ref: string | null;
  is_active: boolean;
  updated_at: string;
}

export interface KnowledgeSearchHit {
  id: string;
  title: string;
  content: string;
  category: string;
  source_type: string;
  score: number;
}

export interface LearningBatchReport {
  tenant_id: string;
  scanned_turns: number;
  learned_docs: number;
  skipped_dynamic: number;
  skipped_empty: number;
  redactions_applied: number;
}

export interface PackingPhotoResponse {
  tenant_id: string;
  object_key: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  sha256: string;
  url: string;
}

export interface ReconciliationReport {
  tenant_id: string;
  checked_pairs: number;
  is_consistent: boolean;
  discrepancies: Array<Record<string, unknown>>;
  checked_at: string;
}

async function apiFetch<T>(
  cfg: ConnectionConfig,
  path: string,
  options: RequestInit = {},
  includeInternalKey = true
): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set("X-Tenant-ID", cfg.tenantId);
  if (includeInternalKey && cfg.internalApiKey) {
    headers.set("X-Internal-API-Key", cfg.internalApiKey);
  }
  if (!(options.body instanceof FormData) && options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const base = cfg.baseUrl.replace(/\/+$/, "");
  const res = await fetch(`${base}${path}`, { ...options, headers });
  if (!res.ok) {
    let message = `HTTP ${res.status}`;
    try {
      const errBody = await res.json();
      message = errBody.message || errBody.detail || message;
    } catch {
      // ignore parse failure
    }
    throw new Error(message);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

export const erpApi = {
  getOverview: (cfg: ConnectionConfig) =>
    apiFetch<DashboardOverview>(cfg, "/api/v1/dashboard/overview"),

  reconcileInventory: (cfg: ConnectionConfig) =>
    apiFetch<ReconciliationReport>(cfg, "/api/v1/inventory/reconcile"),

  listApprovals: (cfg: ConnectionConfig) =>
    apiFetch<OpsApprovalItem[]>(cfg, "/api/v1/agents/ops/approvals"),

  submitOpsAction: (
    cfg: ConnectionConfig,
    payload: { tool_name: string; arguments: Record<string, unknown>; requested_by: string }
  ) =>
    apiFetch<{ thread_id: string; status: string; summary: string }>(
      cfg,
      "/api/v1/agents/ops/actions",
      { method: "POST", body: JSON.stringify(payload) }
    ),

  resumeApproval: (
    cfg: ConnectionConfig,
    threadId: string,
    payload: { approved: boolean; decided_by: string; note?: string }
  ) =>
    apiFetch<{ thread_id: string; status: string; result: unknown }>(
      cfg,
      `/api/v1/agents/ops/approvals/${encodeURIComponent(threadId)}/resume`,
      { method: "POST", body: JSON.stringify(payload) }
    ),

  listOrders: (cfg: ConnectionConfig) =>
    apiFetch<OrderDetail[]>(cfg, "/api/v1/orders", {}, false),

  uploadPackingPhoto: (cfg: ConnectionConfig, file: File, orderRef?: string) => {
    const form = new FormData();
    form.append("file", file);
    if (orderRef) {
      form.append("order_ref", orderRef);
    }
    return apiFetch<PackingPhotoResponse>(cfg, "/api/v1/media/packing-photos", {
      method: "POST",
      body: form,
    });
  },

  createShipment: (
    cfg: ConnectionConfig,
    orderId: string,
    payload: {
      carrier: string;
      tracking_number: string;
      package_no: number;
      packing_photo_urls: string[];
      items: Array<{ order_item_id: string; quantity: number; serial_numbers: string[] }>;
    }
  ) =>
    apiFetch<ShipmentDetail>(cfg, `/api/v1/orders/${encodeURIComponent(orderId)}/shipments`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listKnowledgeDocs: (cfg: ConnectionConfig) =>
    apiFetch<KnowledgeDoc[]>(cfg, "/api/v1/knowledge/documents"),

  createKnowledgeDoc: (
    cfg: ConnectionConfig,
    payload: { title: string; content: string; category: string }
  ) =>
    apiFetch<KnowledgeDoc>(cfg, "/api/v1/knowledge/documents", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateKnowledgeDoc: (
    cfg: ConnectionConfig,
    docId: string,
    payload: Partial<{ title: string; content: string; category: string; is_active: boolean }>
  ) =>
    apiFetch<KnowledgeDoc>(cfg, `/api/v1/knowledge/documents/${encodeURIComponent(docId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  deleteKnowledgeDoc: (cfg: ConnectionConfig, docId: string) =>
    apiFetch<void>(cfg, `/api/v1/knowledge/documents/${encodeURIComponent(docId)}`, {
      method: "DELETE",
    }),

  searchKnowledge: (cfg: ConnectionConfig, query: string) =>
    apiFetch<KnowledgeSearchHit[]>(
      cfg,
      `/api/v1/knowledge/search?query=${encodeURIComponent(query)}`,
      {},
      false
    ),

  runLearningBatch: (cfg: ConnectionConfig) =>
    apiFetch<LearningBatchReport>(cfg, "/api/v1/learning/run", { method: "POST" }),

  csChat: (
    cfg: ConnectionConfig,
    payload: { platform: string; external_user_id: string; text: string }
  ) =>
    apiFetch<{ reply_text: string; customer_id: string | null; tools_called: string[] }>(
      cfg,
      "/api/v1/agents/cs/chat",
      { method: "POST", body: JSON.stringify(payload) },
      false
    ),
};
