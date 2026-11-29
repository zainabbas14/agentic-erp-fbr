"use client";

import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, errorText, Field, RoleBadge, Select } from "@/components/ui";
import { api, del, Invite, Member, patch, post, Role } from "@/lib/api";
import { can, useAuth } from "@/lib/auth";

const ROLES: Role[] = ["owner", "accountant", "sales", "viewer"];

export default function TeamPage() {
  const { me } = useAuth();
  const isOwner = can.manageTeam(me);
  const [members, setMembers] = useState<Member[]>([]);
  const [invites, setInvites] = useState<Invite[]>([]);
  const [created, setCreated] = useState<Invite | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setMembers(await api<Member[]>("/members"));
      if (isOwner) setInvites(await api<Invite[]>("/members/invites"));
    } catch (e) {
      setError(errorText(e));
    }
  }, [isOwner]);

  useEffect(() => {
    load();
  }, [load]);

  async function run(fn: () => Promise<unknown>) {
    setError(null);
    try {
      await fn();
      await load();
    } catch (e) {
      setError(errorText(e));
    }
  }

  async function onInvite(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const f = new FormData(form);
    await run(async () => {
      const inv = await post<Invite>("/members/invites", { email: f.get("email"), role: f.get("role") });
      setCreated(inv);
      form.reset();
    });
  }

  const pending = invites.filter((i) => !i.accepted_at && !i.revoked_at && new Date(i.expires_at) > new Date());

  return (
    <div className="max-w-4xl space-y-6">
      <h1 className="text-2xl font-semibold">Team</h1>
      {error && <Alert>{error}</Alert>}

      <Card title={`Members (${members.length})`}>
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-slate-500 uppercase">
            <tr>
              <th className="pb-2">Name</th>
              <th className="pb-2">Email</th>
              <th className="pb-2">Role</th>
              <th className="pb-2">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {members.map((m) => (
              <tr key={m.id}>
                <td className="py-2 font-medium">{m.user.full_name}</td>
                <td className="py-2 text-slate-600">{m.user.email}</td>
                <td className="py-2">
                  {isOwner && m.user.id !== me?.user.id ? (
                    <select
                      aria-label={`Role for ${m.user.email}`}
                      className="rounded border border-slate-300 px-1 py-0.5 text-sm"
                      value={m.role}
                      onChange={(e) => run(() => patch(`/members/${m.id}`, { role: e.target.value }))}
                    >
                      {ROLES.map((r) => (
                        <option key={r}>{r}</option>
                      ))}
                    </select>
                  ) : (
                    <RoleBadge role={m.role} />
                  )}
                </td>
                <td className="py-2">
                  {isOwner && m.user.id !== me?.user.id ? (
                    <Button
                      variant={m.is_active ? "danger" : "ghost"}
                      className="px-2 py-1 text-xs"
                      onClick={() => run(() => patch(`/members/${m.id}`, { is_active: !m.is_active }))}
                    >
                      {m.is_active ? "Deactivate" : "Reactivate"}
                    </Button>
                  ) : (
                    <span className="text-slate-500">{m.is_active ? "Active" : "Inactive"}</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      {isOwner && (
        <Card title="Invite someone">
          <form onSubmit={onInvite} className="grid grid-cols-[1fr_12rem_auto] items-end gap-3">
            <Field label="Email" name="email" type="email" required />
            <Select label="Role" name="role" defaultValue="sales">
              {ROLES.map((r) => (
                <option key={r}>{r}</option>
              ))}
            </Select>
            <Button type="submit">Create invite</Button>
          </form>
          {created?.invite_url && (
            <div className="mt-4 space-y-2">
              <Alert tone="ok">
                Invite created for {created.email}. Email delivery arrives in M5; for now, send them this link:
              </Alert>
              <div className="flex gap-2">
                <input readOnly value={created.invite_url} className="flex-1 rounded border px-2 py-1 font-mono text-xs" />
                <Button variant="ghost" onClick={() => navigator.clipboard.writeText(created.invite_url!)}>
                  Copy
                </Button>
              </div>
            </div>
          )}
          {pending.length > 0 && (
            <ul className="mt-5 divide-y divide-slate-100 text-sm">
              {pending.map((i) => (
                <li key={i.id} className="flex items-center justify-between py-2">
                  <span>
                    {i.email} <RoleBadge role={i.role} />
                  </span>
                  <Button variant="danger" className="px-2 py-1 text-xs" onClick={() => run(() => del(`/members/invites/${i.id}`))}>
                    Revoke
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}
    </div>
  );
}
