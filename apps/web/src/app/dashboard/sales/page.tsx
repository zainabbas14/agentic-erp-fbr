"use client";

import { DocList } from "@/components/DocList";
import { can, useAuth } from "@/lib/auth";
import { SALES_TABS } from "@/lib/docs";

export default function SalesPage() {
  const { me } = useAuth();
  return <DocList title="Sales" tabs={SALES_TABS} canCreate={() => can.writeSales(me)} />;
}
