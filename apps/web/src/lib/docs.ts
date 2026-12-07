export type DocType =
  | "quotation"
  | "sales_order"
  | "sales_invoice"
  | "credit_note"
  | "purchase_order"
  | "goods_receipt"
  | "purchase_bill";
export type FbrStatus = "pending" | "accepted" | "rejected" | "failed";

export const FBR_TONE: Record<FbrStatus, string> = {
  pending: "bg-sky-100 text-sky-900",
  accepted: "bg-emerald-100 text-emerald-900",
  rejected: "bg-red-100 text-red-900",
  failed: "bg-amber-100 text-amber-900",
};

export const FBR_LABEL: Record<FbrStatus, string> = {
  pending: "FBR: sending",
  accepted: "FBR: accepted",
  rejected: "FBR: rejected",
  failed: "FBR: failed",
};

export type DocStatus = "draft" | "open" | "partial" | "closed" | "posted" | "cancelled";

export interface DocLine {
  id: string;
  line_no: number;
  product_id: string;
  source_line_id: string | null;
  description: string;
  hs_code: string | null;
  uom: string;
  sale_type: string;
  retail_price: string | null;
  qty: string;
  unit_price: string;
  discount: string;
  tax_rate: string;
  value_excl_tax: string;
  sales_tax: string;
  further_tax: string;
  line_total: string;
  fulfilled_qty: string;
}
export interface DocLink {
  id: string;
  doc_type: DocType;
  number: string | null;
  status: DocStatus;
  total: string;
}
export interface DocSummary {
  id: string;
  doc_type: DocType;
  number: string | null;
  status: DocStatus;
  party_id: string;
  party_name: string | null;
  doc_date: string;
  due_date: string | null;
  reference: string | null;
  total: string;
  amount_settled: string;
  outstanding: string;
  fbr_status: FbrStatus | null;
  fbr_invoice_number: string | null;
}
export interface Doc extends DocSummary {
  warehouse_id: string | null;
  source_id: string | null;
  notes: string | null;
  party_registration_type: string | null;
  party_ntn: string | null;
  party_cnic: string | null;
  party_strn: string | null;
  party_province: string | null;
  party_address: string | null;
  subtotal: string;
  discount_total: string;
  sales_tax_total: string;
  further_tax_total: string;
  posted_at: string | null;
  fbr_dated: string | null;
  fbr_attempts: number;
  fbr_next_attempt_at: string | null;
  fbr_errors: { item: string; code: string; message: string }[] | null;
  lines: DocLine[];
  source: DocLink | null;
  children: DocLink[];
  allowed_actions: string[];
}

export const DOC: Record<DocType, { label: string; plural: string; side: "sales" | "purchases"; stock: boolean }> = {
  quotation: { label: "Quotation", plural: "Quotations", side: "sales", stock: false },
  sales_order: { label: "Sales order", plural: "Orders", side: "sales", stock: false },
  sales_invoice: { label: "Sales invoice", plural: "Invoices", side: "sales", stock: true },
  credit_note: { label: "Credit note", plural: "Credit notes", side: "sales", stock: true },
  purchase_order: { label: "Purchase order", plural: "Purchase orders", side: "purchases", stock: false },
  goods_receipt: { label: "Goods receipt", plural: "Goods receipts", side: "purchases", stock: true },
  purchase_bill: { label: "Purchase bill", plural: "Bills", side: "purchases", stock: true },
};

export const SALES_TABS: DocType[] = ["quotation", "sales_order", "sales_invoice", "credit_note"];
export const PURCHASE_TABS: DocType[] = ["purchase_order", "goods_receipt", "purchase_bill"];

export const STATUS_TONE: Record<DocStatus, string> = {
  draft: "bg-slate-100 text-slate-700",
  open: "bg-sky-100 text-sky-900",
  partial: "bg-amber-100 text-amber-900",
  closed: "bg-emerald-100 text-emerald-900",
  posted: "bg-emerald-100 text-emerald-900",
  cancelled: "bg-red-50 text-red-800",
};

export function payState(d: DocSummary): "paid" | "part-paid" | "unpaid" | null {
  if (d.status !== "posted" || !["sales_invoice", "purchase_bill"].includes(d.doc_type)) return null;
  if (Number(d.outstanding) <= 0) return "paid";
  return Number(d.amount_settled) > 0 ? "part-paid" : "unpaid";
}
