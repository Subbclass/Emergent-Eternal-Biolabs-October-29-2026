import { useState, useEffect } from "react";
import { toast } from "sonner";
import { Search, ShieldCheck, Crown, Users, Trash2 } from "lucide-react";
import api from "../../lib/api";
import { useAuth } from "../../context/AuthContext";
import { SortableHead, toggleSort, sortRows } from "../../components/SortableHead";
import { Input } from "../../components/ui/input";
import { Switch } from "../../components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../../components/ui/table";

export const AdminUsers = () => {
  const { user: me } = useAuth();
  const [users, setUsers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [savingId, setSavingId] = useState(null);
  const [sort, setSort] = useState({ field: null, dir: "asc" });

  const load = () => {
    api.get("/admin/users")
      .then(({ data }) => setUsers(data))
      .catch(() => toast.error("Failed to load users"))
      .finally(() => setLoading(false));
  };

  useEffect(load, []);

  const toggleAdmin = async (u, checked) => {
    setSavingId(u.user_id);
    try {
      await api.put(`/admin/users/${u.user_id}/admin`, { is_admin: checked });
      setUsers((prev) => prev.map((x) => (x.user_id === u.user_id ? { ...x, is_admin: checked } : x)));
      toast.success(`${u.email} is ${checked ? "now an admin" : "no longer an admin"}`);
    } catch (e) {
      toast.error(e.response?.data?.detail || "Failed to update permissions");
    } finally {
      setSavingId(null);
    }
  };

  const deleteUser = async (u) => {
    if (!window.confirm(`Delete ${u.email}? Their account, sessions and stock alerts are removed. Order history is kept for records.`)) return;
    setSavingId(u.user_id);
    try {
      await api.delete(`/admin/users/${u.user_id}`);
      setUsers((prev) => prev.filter((x) => x.user_id !== u.user_id));
      toast.success(`${u.email} deleted`);
    } catch (e) {
      toast.error(e.response?.data?.detail || "Failed to delete user");
    } finally {
      setSavingId(null);
    }
  };

  const q = query.trim().toLowerCase();
  const filtered = q
    ? users.filter((u) => u.email.toLowerCase().includes(q) || (u.name || "").toLowerCase().includes(q))
    : users;
  const visible = sortRows(filtered, sort, {
    user: (u) => u.name || u.email,
    joined: (u) => u.created_at || "",
    orders: (u) => u.orders_count,
    spent: (u) => u.total_spent,
    points: (u) => u.points,
    role: (u) => (u.is_super_admin ? 2 : 0) + (u.is_admin ? 1 : 0),
  });

  if (loading) {
    return (
      <div className="flex justify-center py-20">
        <div className="w-8 h-8 border-2 border-[#8C7B6B] border-t-transparent rounded-full animate-spin" />
      </div>
    );
  }

  return (
    <div data-testid="admin-users-section">
      <div className="flex flex-col sm:flex-row sm:items-center gap-4 mb-6">
        <div className="relative flex-1 max-w-sm">
          <Search className="w-4 h-4 text-[#8C7B6B] absolute left-3 top-1/2 -translate-y-1/2" />
          <Input
            data-testid="admin-user-search-input"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search by name or email…"
            className="pl-9"
          />
        </div>
        <p className="text-sm text-[#6E675F] flex items-center gap-2" data-testid="admin-users-count">
          <Users className="w-4 h-4" /> {filtered.length} user{filtered.length === 1 ? "" : "s"}
        </p>
      </div>

      {!me?.is_super_admin && (
        <p className="text-xs text-[#6E675F] mb-4" data-testid="admin-users-readonly-note">
          Only a super admin can change user permissions.
        </p>
      )}

      <div className="border border-[#DDD7CF] rounded-lg bg-white overflow-x-auto">
        <Table data-testid="admin-users-table">
          <TableHeader>
            <TableRow>
              <SortableHead label="User" active={sort.field === "user"} dir={sort.dir} onClick={() => setSort((s) => toggleSort(s, "user"))} testid="users-sort-user" />
              <SortableHead label="Joined" active={sort.field === "joined"} dir={sort.dir} onClick={() => setSort((s) => toggleSort(s, "joined"))} testid="users-sort-joined" />
              <SortableHead label="Orders" className="text-right" active={sort.field === "orders"} dir={sort.dir} onClick={() => setSort((s) => toggleSort(s, "orders"))} testid="users-sort-orders" />
              <SortableHead label="Spent" className="text-right" active={sort.field === "spent"} dir={sort.dir} onClick={() => setSort((s) => toggleSort(s, "spent"))} testid="users-sort-spent" />
              <SortableHead label="Points" className="text-right" active={sort.field === "points"} dir={sort.dir} onClick={() => setSort((s) => toggleSort(s, "points"))} testid="users-sort-points" />
              <SortableHead label="Role" active={sort.field === "role"} dir={sort.dir} onClick={() => setSort((s) => toggleSort(s, "role"))} testid="users-sort-role" />
              <TableHead className="text-right">Admin Access</TableHead>
              {me?.is_super_admin && <TableHead className="text-right">Delete</TableHead>}
            </TableRow>
          </TableHeader>
          <TableBody>
            {visible.map((u) => (
              <TableRow key={u.user_id} data-testid={`admin-user-row-${u.email}`}>
                <TableCell>
                  <p className="font-medium text-[#1A1A1A]">{u.name || "—"}</p>
                  <p className="text-xs text-[#6E675F]">{u.email}</p>
                </TableCell>
                <TableCell className="text-[#6E675F] text-sm">
                  {u.created_at ? new Date(u.created_at).toLocaleDateString() : "—"}
                </TableCell>
                <TableCell className="text-right">{u.orders_count}</TableCell>
                <TableCell className="text-right">${u.total_spent.toFixed(2)}</TableCell>
                <TableCell className="text-right" data-testid={`admin-user-points-${u.email}`}>{u.points}</TableCell>
                <TableCell>
                  {u.is_super_admin ? (
                    <span className="inline-flex items-center gap-1 text-[11px] font-bold uppercase tracking-wide text-[#8A6D2F] bg-[#D4B36A]/15 border border-[#D4B36A]/40 rounded-full px-2.5 py-1">
                      <Crown className="w-3 h-3" /> Super Admin
                    </span>
                  ) : u.is_admin ? (
                    <span className="inline-flex items-center gap-1 text-[11px] font-bold uppercase tracking-wide text-[#2D6A4F] bg-[#EAF2EC] border border-[#2D6A4F]/20 rounded-full px-2.5 py-1">
                      <ShieldCheck className="w-3 h-3" /> Admin
                    </span>
                  ) : (
                    <span className="text-xs text-[#6E675F]">Customer</span>
                  )}
                </TableCell>
                <TableCell className="text-right">
                  <Switch
                    checked={u.is_admin}
                    disabled={!me?.is_super_admin || u.is_super_admin || u.user_id === me?.user_id || savingId === u.user_id}
                    onCheckedChange={(checked) => toggleAdmin(u, checked)}
                    data-testid={`admin-toggle-${u.email}`}
                    aria-label={`Toggle admin access for ${u.email}`}
                  />
                </TableCell>
                {me?.is_super_admin && (
                  <TableCell className="text-right">
                    <button
                      data-testid={`admin-delete-user-${u.email}`}
                      onClick={() => deleteUser(u)}
                      disabled={u.is_super_admin || u.user_id === me?.user_id || savingId === u.user_id}
                      className="text-[#B42318] hover:bg-[#FBEAEA] rounded-md p-2 transition-colors disabled:opacity-30 disabled:hover:bg-transparent"
                      title={u.is_super_admin ? "Super admins cannot be deleted" : u.user_id === me?.user_id ? "You cannot delete your own account" : `Delete ${u.email}`}
                      aria-label={`Delete user ${u.email}`}
                    >
                      <Trash2 className="w-4 h-4" />
                    </button>
                  </TableCell>
                )}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  );
};
