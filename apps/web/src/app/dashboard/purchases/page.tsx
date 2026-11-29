"use client";

import { DocList } from "@/components/DocList";
import { can, useAuth } from "@/lib/auth";
import { PURCHASE_TABS } from "@/lib/docs";

export default function PurchasesPage() {
  const { me } = useAuth();
  return <DocList title="Purchases" tabs={PURCHASE_TABS} canCreate={() => can.writePurchases(me)} />;
}
